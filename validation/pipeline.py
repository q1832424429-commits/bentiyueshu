"""Run actual SHACL checks and an optional external OWL DL reasoner."""

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pyshacl import validate
from rdflib import Graph, RDF
from rdflib.namespace import SH

from compiler.pipeline import CompiledOntology
from document.evidence_index import EvidenceIndex
from schemas.ontology_ir import OntologyIR
from schemas.validation import ValidationCheck, ValidationReport
from validation.ir_validator import issue, validate_ir
from validation.rules import Truth, evaluate_rule


@dataclass(frozen=True)
class ValidationCase:
    name: str
    data: Graph
    conforms: bool


@dataclass(frozen=True)
class RuleValidationCase:
    name: str
    rule_id: str
    facts: dict
    scope: str
    expected: Truth


def validate_owl(ontology, executable: str | None, timeout: float = 60):
    if not executable or not shutil.which(executable):
        return [ValidationCheck(name="OWL 2 DL 推理", status="unverified", details="ROBOT/HermiT 未配置或不可执行")]
    with tempfile.TemporaryDirectory() as temp:
        ontology_path = Path(temp) / "input.ttl"
        ontology.serialize(destination=ontology_path, format="turtle")
        profile_report = Path(temp) / "profile.txt"
        try:
            profile = subprocess.run([executable, "validate-profile", "--profile", "DL", "--input", str(ontology_path),
                                      "--output", str(profile_report)], capture_output=True, text=True, timeout=timeout)
        except (subprocess.TimeoutExpired, OSError) as error:
            return [ValidationCheck(name="OWL 2 DL profile", status="unverified", details=type(error).__name__)]
        details = profile_report.read_text(encoding="utf-8")[:2000] if profile_report.exists() else ""
        confirmed = "in profile" in details.casefold() and "not in profile" not in details.casefold()
        profile_status = "passed" if confirmed and profile.returncode == 0 else "failed" if details else "unverified"
        checks = [ValidationCheck(name="OWL 2 DL profile", status=profile_status,
                                  details=details.strip() or (profile.stderr or profile.stdout).strip()[-2000:]
                                  or f"退出码 {profile.returncode}")]
        if profile_status != "passed":
            return [*checks, ValidationCheck(name="OWL 2 DL 推理", status="unverified", details="DL profile 未通过验证")]
        try:
            result = subprocess.run(
                [executable, "reason", "--reasoner", "HermiT", "--input", str(ontology_path),
                 "--output", str(Path(temp) / "reasoned.owl")],
                capture_output=True, text=True, timeout=timeout, check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as error:
            return [*checks, ValidationCheck(name="OWL 2 DL 推理", status="unverified", details=type(error).__name__)]
    details = (result.stderr or result.stdout).strip()[-2000:]
    if result.returncode:
        semantic_error = any(word in details.casefold() for word in
                             ("inconsistent", "unsatisfiable", "incoherent", "use of undeclared"))
        return [*checks, ValidationCheck(name="OWL 2 DL 推理", status="failed" if semantic_error else "unverified",
                                        details=details or f"退出码 {result.returncode}")]
    return [*checks, ValidationCheck(name="OWL 2 DL 推理", status="passed", details="ROBOT 使用 HermiT 完成推理")]


def validate_ontology(ir: OntologyIR, compiled: CompiledOntology, *, evidence: EvidenceIndex | None = None,
                      cases: tuple[ValidationCase, ...] = (), robot_executable: str | None = None,
                      timeout: float = 60, rule_cases: tuple[RuleValidationCase, ...] = ()) -> ValidationReport:
    issues = validate_ir(ir, evidence)
    checks = [ValidationCheck(name="IR 结构、引用与证据",
                              status="failed" if any(item.severity == "error" for item in issues) else "passed",
                              details=f"共 {len(issues)} 条问题；证据索引{'已提供' if evidence is not None else '未提供'}")]
    checks.extend(validate_owl(compiled.ontology, robot_executable, timeout))
    checks.append(ValidationCheck(name="证据索引复核", status="passed" if evidence is not None and
                                  not any(i.error_type == "evidence_mismatch" for i in issues)
                                  else "failed" if evidence is not None else "unverified",
                                  details="核查原文块、单元格和文字" if evidence is not None else "未提供原文证据索引"))
    total_targets = 0
    negative = positive = 0
    if not cases:
        checks.append(ValidationCheck(name="SHACL 正反样例", status="unverified", details="尚无实例样例"))
    for case in cases:
        hits = sum(len(set(case.data.subjects(RDF.type, type_)))
                   for type_ in set(compiled.shapes.objects(None, SH.targetClass)))
        total_targets += hits
        positive += int(case.conforms)
        negative += int(not case.conforms)
        if hits == 0:
            checks.append(ValidationCheck(name=case.name, status="failed", details="Shape 没有命中任何实例"))
            issues.append(issue("empty_shape_validation", case.name, "SHACL 验证未实际命中目标"))
            continue
        conforms, _, details = validate(case.data, shacl_graph=compiled.shapes, inference="none", advanced=True)
        passed = conforms == case.conforms
        if not passed:
            issues.append(issue("unexpected_shacl_result", case.name, str(details)[:2000]))
        checks.append(ValidationCheck(name=case.name, status="passed" if passed else "failed",
                                      details=f"命中 {hits} 个目标，预期 conforms={case.conforms}，实际 {conforms}"))
    if cases and not (positive and negative):
        checks.append(ValidationCheck(name="SHACL 正反样例", status="unverified", details="验证样例缺少正例或反例"))
    if ir.unresolved_items:
        checks.append(ValidationCheck(name="语义组织覆盖", status="unverified", details=f"{len(ir.unresolved_items)} 个引用待确认"))
    checks.append(ValidationCheck(name="专业语义人工审核", status="unverified", details="需要领域审核及真实模型评估"))
    known_rules = {rule.rule_id: rule for rule in ir.business_rules}
    for case in rule_cases:
        rule = known_rules.get(case.rule_id)
        if rule is None or rule.review_status != "confirmed":
            checks.append(ValidationCheck(name=case.name, status="unverified", details="规则不存在或尚未审核确认"))
            continue
        actual = evaluate_rule(rule, case.facts, scope=case.scope)
        checks.append(ValidationCheck(name=case.name, status="passed" if actual == case.expected else "failed",
                                      details=f"预期 {case.expected}，实际 {actual}"))
    confirmed = {item.rule_id for item in ir.business_rules if item.review_status == "confirmed"}
    if not rule_cases or confirmed - {case.rule_id for case in rule_cases}:
        checks.append(ValidationCheck(name="本体级业务规则样例覆盖", status="unverified", details="需要针对当前文档提供经确认的规则与样例"))
    statuses = {check.status for check in checks}
    return ValidationReport(status="failed" if "failed" in statuses else "partial" if "unverified" in statuses else "passed",
                            checks=checks, issues=issues, shapes_targeted=total_targets,
                            positive_instances=positive, negative_instances=negative)
