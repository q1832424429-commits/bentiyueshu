"""Validate identifiers, references and evidence before compilation."""

from collections import Counter
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

import networkx as nx

from document.evidence_index import EvidenceIndex
from identification.evidence_validator import walk_models
from schemas.candidate import EvidenceQuote
from schemas.common import KnowledgeReference, SevenElement
from schemas.ontology_ir import OntologyIR, ReferenceConstraint
from schemas.validation import ReferenceRepair, RepairPatch, RepairRecord, ValidationIssue


def issue(code, target, message, field="", evidence=(), *, severity="error", status="open"):
    identifier = uuid5(NAMESPACE_URL, f"{code}\0{target}\0{field}\0{message}").hex
    return ValidationIssue(issue_id=identifier, error_type=code, severity=severity, target_ref=target,
                           field_path=field, message=message, evidence_refs=list(evidence), status=status)


def validate_ir(ir: OntologyIR, evidence: EvidenceIndex | None = None) -> list[ValidationIssue]:
    registry = ir.registry()
    concepts = registry.concepts
    reviewed_properties = {item.concept_id: item.element_type for item in ir.all_concepts()
                           if item.review_status == "confirmed" and item.element_type in
                           {SevenElement.ATTRIBUTE, SevenElement.RELATION}}
    types = {item.type_id: item for item in ir.hyperedge_types}
    unpublished = {item.concept_id for item in ir.all_concepts() if item.deferred_by_catalog}
    issues = []
    ids = [item.concept_id for item in ir.all_concepts()] + [item.type_id for item in ir.hyperedge_types]
    ids += [item.constraint_id for item in ir.constraints] + [item.axiom_id for item in ir.axioms]
    ids += [item.rule_id for item in ir.business_rules]
    for identifier, count in Counter(ids).items():
        if count > 1:
            issues.append(issue("duplicate_id", identifier, "IR 标识重复"))
    if urlsplit(ir.namespace).scheme not in {"https", "http", "urn"} or not ir.namespace.endswith(("#", "/", ":")):
        issues.append(issue("namespace", ir.ontology_id, "命名空间须为绝对 IRI 且以 #、/ 或 : 结尾"))
    for kind, group in ir.by_element().items():
        for concept in group:
            if concept.element_type != kind:
                issues.append(issue("element_group", concept.concept_id, "定义与七要素分组不匹配"))
    for edge in types.values():
        try:
            edge.check_concept_references(registry)
        except ValueError as error:
            issues.append(issue("hyperedge_reference", edge.type_id, str(error)))
        for role in edge.role_definitions:
            if (edge.verification_status == role.verification_status == "confirmed" and
                    isinstance(role.allowed_concept_types, list) and unpublished & set(role.allowed_concept_types)):
                issues.append(issue("unmapped_entity", edge.type_id, "已确认超边角色引用未归类类型", field=role.role_id))
            if edge.verification_status == role.verification_status == "confirmed" and isinstance(role.allowed_concept_types, list):
                if reviewed_properties.keys() & set(role.allowed_concept_types):
                    issues.append(issue("property_used_as_class", edge.type_id, "超边角色的允许类型不能是 OWL 属性",
                                        field=role.role_id))
    hierarchy = nx.DiGraph()
    hierarchy.add_nodes_from(concepts)
    for item in ir.all_concepts():
        for parent in item.parent_concepts:
            if parent not in concepts or concepts[parent] != item.element_type or item.concept_id == parent:
                issues.append(issue("invalid_parent", item.concept_id, f"不合法的上位概念 {parent}"))
            else:
                hierarchy.add_edge(item.concept_id, parent)
    for axiom in ir.axioms:
        if axiom.review_status == "confirmed" and unpublished & {axiom.subject, axiom.object}:
            issues.append(issue("unmapped_entity", axiom.axiom_id, "已确认公理引用未归类类型，请先审核目录"))
        binary = axiom.kind not in {"symmetric", "transitive"}
        if axiom.subject not in concepts or binary and axiom.object not in concepts or not binary and axiom.object is not None:
            issues.append(issue("axiom_reference", axiom.axiom_id, "公理端点与表达形式不匹配"))
            continue
        if axiom.kind in {"inverse", "symmetric", "transitive", "domain", "range"}:
            allowed = {SevenElement.RELATION, SevenElement.ATTRIBUTE} if axiom.kind == "domain" else {SevenElement.RELATION}
            if concepts[axiom.subject] not in allowed or axiom.kind == "inverse" and concepts[axiom.object] != "Relation":
                issues.append(issue("axiom_type", axiom.axiom_id, "属性公理须绑定相应专业关系"))
        if axiom.review_status == "confirmed":
            if axiom.kind in {"domain", "range"} and axiom.object in reviewed_properties:
                issues.append(issue("property_used_as_class", axiom.axiom_id, "定义域或关系值域不能引用 OWL 属性"))
            if axiom.kind in {"subclass", "equivalent", "disjoint"}:
                left, right = reviewed_properties.get(axiom.subject), reviewed_properties.get(axiom.object)
                if left != right:
                    issues.append(issue("incompatible_property_axiom", axiom.axiom_id,
                                        "属性层级、等价或互斥公理的两端须为审核通过的同类属性"))
            if axiom.kind == "subclass":
                hierarchy.add_edge(axiom.subject, axiom.object)
    for group in nx.strongly_connected_components(hierarchy):
        if len(group) > 1 or any(hierarchy.has_edge(node, node) for node in group):
            issues.append(issue("inheritance_cycle", sorted(group)[0], "发现继承循环"))
    for constraint in ir.constraints:
        detail = constraint.detail
        if constraint.enforceable and (constraint.target_ref in unpublished or
                isinstance(detail, ReferenceConstraint) and detail.concept_ref in unpublished):
            issues.append(issue("unmapped_entity", constraint.constraint_id, "强制约束引用未归类类型，请先审核目录"))
        if constraint.target_ref not in concepts and constraint.target_ref not in types:
            issues.append(issue("constraint_target", constraint.constraint_id, "约束目标不存在"))
        if isinstance(detail, ReferenceConstraint) and detail.concept_ref not in concepts:
            issues.append(issue("constraint_reference", constraint.constraint_id, "约束类型引用不存在"))
        if constraint.enforceable and (constraint.target_ref in reviewed_properties or
                                        isinstance(detail, ReferenceConstraint) and detail.concept_ref in reviewed_properties):
            issues.append(issue("property_used_as_class", constraint.constraint_id,
                                "SHACL 的目标类或类型参数不能引用 OWL 属性；请把属性用作约束路径"))
        if detail.kind.startswith("role_"):
            edge = types.get(constraint.target_ref)
            if edge is None or constraint.target_path not in {role.role_id for role in edge.role_definitions}:
                issues.append(issue("constraint_role", constraint.constraint_id, "约束角色不存在"))
        if detail.kind == "conditional" and constraint.enforceable and detail.required_path is None:
            issues.append(issue("conditional_pending", constraint.constraint_id, "条件约束待形式化",
                                severity="warning", status="unverified"))
    for rule in ir.business_rules:
        if concepts.get(rule.concept_ref) != "Rule" or rule.conclusion.target_ref and rule.conclusion.target_ref not in concepts:
            issues.append(issue("rule_reference", rule.rule_id, "业务规则的引用不合法"))
    for draft, official in ir.candidate_mappings.items():
        if official not in concepts:
            issues.append(issue("candidate_mapping", draft, "候选映射目标未注册"))
    for mapping in ir.terminology_mappings:
        if mapping.concept_id not in concepts:
            issues.append(issue("terminology_mapping", mapping.concept_id, "术语映射目标未注册"))
    for ordinal, link in enumerate(ir.concept_links):
        try:
            link.validate_endpoints(concepts)
        except ValueError as error:
            issues.append(issue("concept_link_endpoint", link.source_ref.root, str(error),
                                field=f"concept_links[{ordinal}]"))
    seen_evidence = set()
    for model in walk_models(ir):
        if isinstance(model, KnowledgeReference) and model.root not in concepts:
            issues.append(issue("missing_concept", model.root, "IR 引用未注册概念"))
        if not isinstance(model, EvidenceQuote) or evidence is None:
            continue
        signature = (model.evidence_id, model.quote, model.document_id, model.block_id)
        if signature in seen_evidence:
            continue
        seen_evidence.add(signature)
        try:
            entry = evidence.lookup(model.evidence_id)
        except KeyError:
            entry = None
        if entry is None or entry.block_id != model.block_id or model.document_id != evidence.document_id or model.quote not in entry.original_text:
            issues.append(issue("evidence_mismatch", model.evidence_id, "证据无法回查", evidence=[model.evidence_id]))
    return issues


def apply_local_repairs(ir: OntologyIR, patches: list[RepairPatch], *, max_repairs=3):
    if not 0 <= max_repairs <= 3 or len(patches) > max_repairs:
        raise ValueError("修正次数超出预算")
    updated = ir.model_copy(deep=True)
    registries = {
        "concept": {item.concept_id: item for item in updated.all_concepts()},
        "constraint": {item.constraint_id: item for item in updated.constraints},
        "axiom": {item.axiom_id: item for item in updated.axioms},
        "rule": {item.rule_id: item for item in updated.business_rules},
    }
    history = []
    for patch in patches:
        target = registries[patch.target_kind][patch.target_ref]
        history.append(RepairRecord(target_ref=patch.target_ref, before=target.review_status,
                                    after=patch.review_status, reason=patch.reason))
        target.review_status = patch.review_status
    return updated, history


def repair_candidate_references(ir: OntologyIR, *, max_repairs: int = 3):
    """Replace stale candidate IDs only when a persisted mapping proves the target."""
    if not 0 <= max_repairs <= 3:
        raise ValueError("修正次数超出预算")
    updated = ir.model_copy(deep=True)
    known = updated.registry().concepts
    changes = []

    def resolve(value, path):
        target = updated.candidate_mappings.get(value)
        if len(changes) < max_repairs and value not in known and target in known:
            changes.append(ReferenceRepair(field_path=path, before=value, after=target))
            return target
        return value

    for model in walk_models(updated):
        if isinstance(model, KnowledgeReference):
            model.root = resolve(model.root, "KnowledgeReference.root")
    for model in updated.all_concepts():
        model.parent_concepts = [resolve(parent, f"{model.concept_id}.parent_concepts") for parent in model.parent_concepts]
    for axiom in updated.axioms:
        axiom.subject = resolve(axiom.subject, f"{axiom.axiom_id}.subject")
        if axiom.object is not None:
            axiom.object = resolve(axiom.object, f"{axiom.axiom_id}.object")
    for constraint in updated.constraints:
        constraint.target_ref = resolve(constraint.target_ref, f"{constraint.constraint_id}.target_ref")
        if isinstance(constraint.detail, ReferenceConstraint):
            constraint.detail.concept_ref = resolve(constraint.detail.concept_ref, f"{constraint.constraint_id}.detail.concept_ref")
    for rule in updated.business_rules:
        rule.concept_ref = resolve(rule.concept_ref, f"{rule.rule_id}.concept_ref")
        if rule.conclusion.target_ref is not None:
            rule.conclusion.target_ref = resolve(rule.conclusion.target_ref, f"{rule.rule_id}.conclusion.target_ref")
    return updated, changes
