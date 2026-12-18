import json

from rdflib import Graph, Literal, RDF, RDFS
from rdflib.namespace import OWL

from compiler.pipeline import VOCAB, compile_ontology, iri, write_compilation
from construction.pipeline import build_ir
from document.pipeline import process_document
from identification.pipeline import identify_document
from organization.pipeline import organize_document
from schemas.common import Value
from schemas.hyperedge import Hyperedge
from schemas.ontology_ir import BusinessRule, OntologyConstraint
from services.llm_client import MockLLMClient
from test_document_analyzer import mock_profile
from test_hyperedge_identification import SCENARIOS, make_case
from validation.hyperedge import find_hyperedges, read_hyperedge, record_hyperedge
from validation.ir_validator import validate_ir
from validation.pipeline import ValidationCase, validate_ontology
from validation.rules import evaluate_rule


def _draft(tmp_path):
    case = SCENARIOS[0]
    path = tmp_path / "thermal.txt"
    path.write_text(case[1], encoding="utf-8")
    processed = process_document(path, client=MockLLMClient(mock_profile), output_root=tmp_path / "outputs")
    identified = identify_document(processed, MockLLMClient(lambda _, user: json.dumps(make_case(json.loads(user), case))))
    organized = organize_document(processed, identified)
    return processed, organized, build_ir(organized, processed)


def test_type_export_separates_observed_values_from_reusable_definition(tmp_path):
    _, _, ir = _draft(tmp_path)
    attribute = ir.attributes[0]
    attribute.definition = "装配间隙是装配检测中的长度属性，采用毫米计量；本次记录值为 0.20 mm。"
    first, second = ir.entities
    first.definition = "测量装配间隙的量具类型；给定证据中的记录值为 0.20 mm。"
    second.definition = "检验规程规定间隙大于 0.30 mm 时应复检。"
    evidence = attribute.evidence

    compiled = compile_ontology(ir)
    assert compiled.ontology.value(iri(ir, attribute.concept_id), VOCAB.reviewStatus) == Literal("pending")
    assert compiled.ontology.value(iri(ir, attribute.concept_id), RDFS.comment) == Literal(
        "装配间隙是装配检测中的长度属性，采用毫米计量"
    )
    assert compiled.ontology.value(iri(ir, first.concept_id), RDFS.comment) == Literal("测量装配间隙的量具类型")
    assert "0.30 mm" in compiled.ontology.value(iri(ir, second.concept_id), RDFS.comment)
    write_compilation(ir, compiled, tmp_path / "schema")
    exported = json.loads((tmp_path / "schema" / "ontology_ir.json").read_text(encoding="utf-8"))
    assert exported["attributes"][0]["definition"] == "装配间隙是装配检测中的长度属性，采用毫米计量"
    assert exported["attributes"][0]["evidence"] == [item.model_dump(mode="json") for item in evidence]
    assert "本次记录值" in attribute.definition


def test_ir_owl_shacl_hyperedge_retrieval_positive_and_negative(tmp_path):
    processed, organized, draft = _draft(tmp_path)
    assert validate_ir(draft, processed.evidence_index) == []
    edge_type = draft.hyperedge_types[0]
    assert edge_type.verification_status == "pending"
    assert all(item.min_participants is None for item in edge_type.role_definitions)
    edge_type.verification_status = "confirmed"
    for role in edge_type.role_definitions:
        role.verification_status = "confirmed"
        role.min_participants = 1
        role.max_participants = 1
    candidate = organized.hyperedges[0].candidate
    roles = {item.role_name: item.concept_ref.root for item in candidate.participant_candidates}
    participants = [{"role": role, "node_ref": f"test-{i}"} for i, role in enumerate(roles)]
    sample = Hyperedge.model_validate({
        "hyperedge_id": "fixture-edge", "hyperedge_type": edge_type.type_id, "definition": edge_type.definition,
        "participants": participants, "source": edge_type.source, "assertion_kind": "hypothesis",
        "verification_status": "pending", "time": {"kind": "有效", "instant": "2026-12-07"},
        "parameters": [{"owner_role": participants[0]["role"], "owner_node_ref": participants[0]["node_ref"],
                        "datatype": "integer", "value": 1200, "unit": "r/min"}],
        "conditions": "TRUE",
    })
    valid = Graph()
    edge_node = record_hyperedge(valid, draft, sample)
    for part in participants:
        valid.add((iri(draft, part["node_ref"]), RDF.type, iri(draft, roles[part["role"]])))
    record = read_hyperedge(valid, edge_node)
    assert len(record["participants"]) == 3
    assert record["parameters"][0]["unit"] == "r/min"
    assert record["conditions"] == "TRUE" and record["time"]["kind"] == "有效"
    assert find_hyperedges(valid, iri(draft, participants[1]["node_ref"])) == [edge_node]
    invalid = Graph()
    for triple in valid:
        invalid.add(triple)
    parameter = next(invalid.objects(edge_node, VOCAB.parameter))
    invalid.set((parameter, VOCAB.ownerRole, Literal("未记录角色")))
    missing = Graph()
    for triple in valid:
        missing.add(triple)
    last = list(missing.objects(edge_node, VOCAB.participant))[-1]
    missing.remove((edge_node, VOCAB.participant, last))

    compiled = compile_ontology(draft)
    assert (iri(draft, edge_type.type_id), RDF.type, OWL.Class) in compiled.ontology
    Graph().parse(data=compiled.ontology.serialize(format="turtle"), format="turtle")
    report = validate_ontology(draft, compiled, evidence=processed.evidence_index,
                               cases=(ValidationCase("合法整边", valid, True),
                                      ValidationCase("错误归属", invalid, False),
                                      ValidationCase("缺失必要角色", missing, False)))
    assert report.status == "partial"
    assert report.shapes_targeted == 3
    assert report.positive_instances == 1 and report.negative_instances == 2
    assert all(check.status == "passed" for check in report.checks if check.name in {"合法整边", "错误归属", "缺失必要角色"})
    empty = validate_ontology(draft, compiled, cases=(ValidationCase("空图", Graph(), True),))
    assert empty.status == "failed" and empty.shapes_targeted == 0


def test_constraints_review_gate_and_three_valued_rules(tmp_path):
    _, _, ir = _draft(tmp_path)
    concept = ir.entities[0]
    common = {"target_ref": concept.concept_id, "target_path": "speed", "applicable_scope": "台架",
              "scope_is_target_class": True,
              "severity": "violation", "origin": "document", "source": concept.evidence}
    ir.constraints = [
        OntologyConstraint(constraint_id="confirmed", detail={"kind": "numeric_range", "maximum": 30},
                           review_status="confirmed", **common),
        OntologyConstraint(constraint_id="draft", detail={"kind": "required"}, review_status="pending", **common),
    ]
    compiled = compile_ontology(ir)
    assert compiled.report["compiled_constraints"] == ["confirmed"]
    assert compiled.report["deferred_constraints"] == ["draft"]
    obj = concept.concept_id
    rule = BusinessRule.model_validate({
        "rule_id": "rule", "concept_ref": "test-rule-concept", "scope": "台架",
        "condition": {"object": obj, "property": "speed", "operator": "GE",
                      "value": {"value": 10, "datatype": "integer", "unit": "r/min"}},
        "exceptions": [{"object": obj, "property": "service", "operator": "EQ",
                        "value": {"value": True, "datatype": "boolean"}}],
        "conclusion": {"kind": "action_required", "description": "登记检查"},
        "source": concept.evidence, "review_status": "confirmed",
    })
    value = Value(value=10, datatype="integer", unit="r/min")
    assert evaluate_rule(rule, {obj: {"speed": value, "service": False}}, scope="台架") == "true"
    assert evaluate_rule(rule, {obj: {"speed": value, "service": True}}, scope="台架") == "false"
    assert evaluate_rule(rule, {obj: {"speed": value}}, scope="台架") == "unknown"
    assert evaluate_rule(rule, {}, scope="台架") == "unknown"
    assert evaluate_rule(rule, {obj: {"speed": value, "service": False}}, scope="量产") == "false"
    assert evaluate_rule(rule, {obj: {"speed": value, "service": False}}) == "unknown"
    assert evaluate_rule(rule, {obj: {"speed": Value(value=10, datatype="integer", unit="Hz"), "service": False}}, scope="台架") == "unknown"


def test_real_owl_dl_and_unsatisfiable_class_when_robot_configured(tmp_path):
    import os
    import pytest

    robot = os.getenv("ONTOLOGY_ROBOT")
    if not robot:
        pytest.skip("需要 ONTOLOGY_ROBOT 指向真实 ROBOT 可执行文件")
    processed, _, ir = _draft(tmp_path)
    compiled = compile_ontology(ir)
    satisfied = validate_ontology(ir, compiled, evidence=processed.evidence_index, robot_executable=robot)
    assert [item.status for item in satisfied.checks if item.name.startswith("OWL 2 DL")] == ["passed", "passed"]
    first, second = [iri(ir, item.concept_id) for item in ir.entities]
    compiled.ontology.add((first, OWL.equivalentClass, second))
    compiled.ontology.add((first, OWL.disjointWith, second))
    invalid = validate_ontology(ir, compiled, robot_executable=robot)
    reasoner = next(item for item in invalid.checks if item.name == "OWL 2 DL 推理")
    assert reasoner.status == "failed" and invalid.status == "failed", reasoner.details


def test_only_registered_stale_references_are_repaired(tmp_path):
    from validation.ir_validator import repair_candidate_references

    processed, _, ir = _draft(tmp_path)
    child, parent = ir.entities
    user_alias = next(key for key, value in ir.candidate_mappings.items() if value == parent.concept_id)
    child.parent_concepts = [user_alias, "not-in-mapping"]
    assert any(item.error_type == "invalid_parent" for item in validate_ir(ir, processed.evidence_index))
    updated, audit = repair_candidate_references(ir)
    assert [(item.before, item.after) for item in audit] == [(user_alias, parent.concept_id)]
    assert updated.entities[0].parent_concepts == [parent.concept_id, "not-in-mapping"]
    assert ir.entities[0].parent_concepts == [user_alias, "not-in-mapping"]


def test_conditional_shape_handles_false_and_unknown_without_enforcing(tmp_path):
    processed, _, ir = _draft(tmp_path)
    target = ir.entities[0]
    ir.constraints = [OntologyConstraint.model_validate({
        "constraint_id": "condition-rule", "target_ref": target.concept_id, "target_path": "note",
        "detail": {"kind": "conditional", "required_path": "note", "requirement": "非停止时须有备注",
                   "condition": {"operator": "NOT", "conditions": [
                       {"object": target.concept_id, "property": "stop", "operator": "EQ",
                        "value": {"value": True, "datatype": "boolean"}}
                   ]}},
        "applicable_scope": target.domain_scope, "scope_is_target_class": True, "severity": "violation",
        "origin": "human", "source": [item.model_dump(mode="json") for item in target.evidence],
        "review_status": "confirmed",
    })]
    compiled = compile_ontology(ir)
    assert compiled.report["compiled_constraints"] == ["condition-rule"]
    results = []
    for label, stop, expected in [("unknown", None, True), ("false", True, True), ("true", False, False)]:
        graph = Graph()
        obj = iri(ir, "test")
        graph.add((obj, RDF.type, iri(ir, target.concept_id)))
        if stop is not None:
            graph.add((obj, iri(ir, "stop"), Literal(stop)))
        results.append(ValidationCase(label, graph, expected))
    checked = validate_ontology(ir, compiled, evidence=processed.evidence_index, cases=tuple(results))
    assert all(item.status == "passed" for item in checked.checks if item.name in {"unknown", "false", "true"}), checked


def test_construction_model_drafts_use_only_supplied_evidence(tmp_path):
    processed, organization, _ = _draft(tmp_path)

    def review(_, user):
        payload = json.loads(user)
        first, second = payload["concepts"][:2]
        return json.dumps({"proposals": [
            {"concept_id": first["concept_id"], "definition": "待审核专业定义", "basis": "归纳",
             "evidence_ids": [first["evidence"][0]["id"]]},
            {"concept_id": second["concept_id"], "definition": "不应接受", "basis": "归纳",
             "evidence_ids": ["not-supplied"]},
        ]})

    ir = build_ir(organization, processed, client=MockLLMClient(review))
    assert sum(item.definition == "待审核专业定义" and item.review_status == "pending" for item in ir.all_concepts()) == 1
    assert all(item.definition != "不应接受" for item in ir.all_concepts())
    assert ir.construction_notes
