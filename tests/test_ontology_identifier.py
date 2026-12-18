import json

import pytest

from document.chunker import chunk_document
from document.evidence_index import build_evidence_index
from document.parser import parse_document
from identification.identifier import IdentificationConfig, OntologyIdentifier
from schemas.document import DomainProfile
from services.llm_client import MockLLMClient

PROFILE = DomainProfile(
    industry=[], domain=["工业"], document_type=None, summary=None,
    business_scenarios=[], core_topics=[], terminology_context={}, ontology_scope="全部",
    uncertainties=[], evidence_refs=[],
)


def response(data):
    return {
        "chunk_id": data["chunk_id"], "ontology_candidates": [], "semantic_links": [],
        "hyperedge_candidates": [], "unresolved_references": [], "uncertainties": [],
    }


def proof(data, ref=None, quote=None):
    item = ref or data["evidence_catalog"][0]
    if quote is None:
        if "ranges" in item:
            start, end = item["ranges"][0]
            quote = data["current_chunk"][start:end].strip()
        else:
            quote = item["passages"][0].strip()
    return {"document_id": data["document_id"], "block_id": item["block_id"],
            "evidence_id": item["evidence_id"], "quote": quote}


def candidate(local_id, kind, name, evidence, **details):
    return {
        "candidate_id": local_id, "element_type": kind, "name": name,
        "definition": f"从样本文字归纳的{name}概念",
        "semantic_details": {"kind": kind, **details}, "identification_basis": "文中有直接或间接依据",
        "derivation_type": "inferred", "evidence": [evidence],
    }


def claim(value, evidence, assertion_kind="fact"):
    return {"value": value, "assertion_kind": assertion_kind, "derivation_type": "explicit", "evidence": [evidence]}


def inputs(tmp_path, text, extension="txt"):
    path = tmp_path / f"document.{extension}"
    path.write_text(text, encoding="utf-8")
    doc = parse_document(path)
    chunks = chunk_document(doc)
    return chunks[-1], build_evidence_index(doc, chunks)


def test_binary_relation_and_illustrative_object_value(tmp_path):
    chunk, index = inputs(tmp_path, "M-02 驱动电机驱动 HP-01 液压泵，实测出口压力为 8 MPa。")

    def responder(system, user):
        data = json.loads(user)
        assert "语义组织" in system and "JSON Schema" in system
        assert "preserve_joint_meaning" in data["recognition_context"]["hyperedge"]["principles"]
        source = proof(data)
        encoder = response(data)
        encoder["ontology_candidates"] = [
            candidate("motor", "Entity", "驱动电机", source, representative_objects=[
                {"kind": "individual", "description": "M-02", "assertion_kind": "fact", "evidence": [source]},
            ]),
            candidate("pump", "Entity", "液压泵", source),
            candidate("drives", "Relation", "驱动", source, source_concepts=[claim("motor", source)],
                      target_concepts=[claim("pump", source)]),
            candidate("outlet", "Attribute", "出口压力", source, representative_values=[
                {"kind": "value", "description": "实测压力", "assertion_kind": "fact",
                 "value": {"value": 8, "datatype": "decimal", "unit": "MPa"}, "evidence": [source]},
            ]),
        ]
        encoder["semantic_links"] = [{"source_ref": "outlet", "link_type": "attribute_owner", "target_ref": "pump",
                                      "evidence": [source], "derivation_type": "explicit"}]
        return json.dumps(encoder)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    concepts = result.result.ontology_candidates
    assert {concept.name for concept in concepts} == {"驱动电机", "液压泵", "驱动", "出口压力"}
    assert concepts[0].semantic_details.representative_objects[0].description == "M-02"
    assert concepts[3].semantic_details.representative_values[0].value.value == 8
    assert result.result.hyperedge_candidates == []
    assert result.result.semantic_links[0].target_ref.root == result.id_mapping["pump"]
    assert concepts[2].semantic_details.source_concepts[0].value.root == result.id_mapping["motor"]


@pytest.mark.parametrize("problem, expected", [
    ("quote", "引用文字"),
    ("ref", "候选引用不存在"),
    ("document", "document_id"),
    ("block", "文档块"),
    ("event", "条件性"),
    ("rule", "不能由实例泛化"),
])
def test_invalid_evidence_references_or_semantic_guards(tmp_path, problem, expected):
    chunk, index = inputs(tmp_path, "如果压力超过8 MPa时，控制器可能触发报警。")

    def responder(system, user):
        data = json.loads(user)
        item = proof(data)
        out = response(data)
        concept = candidate("pump", "Entity", "装置", item)
        if problem == "quote":
            item["quote"] = "伪造"
        elif problem == "ref":
            concept["semantic_details"]["parent_concepts"] = [claim("missing", item)]
        elif problem == "document":
            item["document_id"] = "other"
        elif problem == "block":
            item["block_id"] = "other"
        elif problem == "event":
            concept = candidate("alarm", "Event", "压力报警", item, occurrence_semantics=claim("observed", item))
        elif problem == "rule":
            concept = candidate("limit", "Rule", "压力限制规范", item,
                                constraint_nature=claim("mandatory", item, "requirement"),
                                conclusion_or_requirement=claim("压力不得超过8 MPa", item, "requirement"))
        out["ontology_candidates"] = [concept]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder), IdentificationConfig(repair_retries=0)).identify(chunk, PROFILE, index)
    assert result.status == "failed"
    assert expected in result.error


def test_table_cell_quote_and_repair(tmp_path):
    chunk, index = inputs(tmp_path, "# 检测\n\n| 类别 | 数值 |\n| --- | --- |\n| 间隙 | 2 mm |\n", "md")

    def responder(system, user):
        data = json.loads(user)
        cell = next(item for item in data["evidence_catalog"] if item["row"] == 2 and item["column"] == 2)
        item = proof(data, cell, quote="间隙" if "repair_feedback" not in data else "2 mm")
        out = response(data)
        out["ontology_candidates"] = [candidate("clearance", "Attribute", "检测间隙", item)]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    assert len(result.attempts) == 2 and result.attempts[0].error
    selected = result.result.ontology_candidates[0].evidence[0]
    original = index.lookup(selected.evidence_id)
    assert original.source.column == original.source.row == 2
    assert selected.quote == original.original_text


def test_targeted_repair_and_partial_recovery_preserve_valid_candidates(tmp_path):
    chunk, index = inputs(tmp_path, "泵与阀用于输送工艺。")

    def responder(_, user):
        data = json.loads(user)
        good_proof = {"ref": data["evidence_catalog"][0]["evidence_id"], "quote": "泵与阀"}
        good = candidate("pump", "Entity", "泵", good_proof)
        bad = candidate("valve", "Entity", "阀", {**good_proof, "quote": "伪造"})
        if "repair_items" not in data:
            return json.dumps({**response(data), "ontology_candidates": [good, bad]})
        assert data["retained_candidates"] == [{"candidate_id": "pump", "name": "泵", "element_type": "Entity"}]
        [(section, ordinal)] = [(item["section"], item["index"]) for item in data["repair_items"]]
        assert (section, ordinal) == ("ontology_candidates", 1)
        bad["evidence"] = [good_proof]
        return json.dumps({"repairs": [{"section": section, "index": ordinal, "item": bad},
                                       {"section": section, "index": 0, "item": {**good, "name": "不能替换"}}]})

    client = MockLLMClient(responder)
    result = OntologyIdentifier(client).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    assert [item.name for item in result.result.ontology_candidates] == ["泵", "阀"]
    evidence = result.result.ontology_candidates[0].evidence[0]
    assert index.lookup(evidence.evidence_id).source.evidence_id == evidence.evidence_id
    assert evidence.document_id == chunk.document_id and evidence.block_id == chunk.block_refs[0]
    partial = OntologyIdentifier(client, IdentificationConfig(repair_retries=0)).identify(chunk, PROFILE, index)
    assert partial.status == "partial"
    assert [item.name for item in partial.result.ontology_candidates] == ["泵"]


def test_plain_condition_and_unique_local_name_keep_their_meaning(tmp_path):
    chunk, index = inputs(tmp_path, "泵体泄漏时须停泵。")

    def responder(_, user):
        data = json.loads(user)
        source = {"ref": data["evidence_catalog"][0]["evidence_id"], "quote": "泵体泄漏时"}
        out = response(data)
        out["ontology_candidates"] = [candidate("pump", "Entity", "泵体", source),
                                      candidate("stop", "Action", "停泵", source, target_types=[claim("泵体", source)],
                                                preconditions=[claim("泵体泄漏时", source)])]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed" and len(result.attempts) == 1
    action = result.result.ontology_candidates[1].semantic_details
    assert action.target_types[0].value.root == result.id_mapping["pump"]
    assert action.preconditions[0].value.status == "pending_formalization"
    assert action.preconditions[0].value.text == "泵体泄漏时"


def test_flattened_reference_claim_is_normalized_only_for_matching_candidate(tmp_path):
    chunk, index = inputs(tmp_path, "计量水泵用于供液。")

    def responder(_, user):
        data = json.loads(user)
        source = {"ref": data["evidence_catalog"][0]["evidence_id"], "quote": "计量水泵"}
        out = response(data)
        out["ontology_candidates"] = [
            candidate("pump", "Entity", "计量水泵", source),
            candidate("run", "Action", "启动水泵", source,
                      target_types=[{"concept_ref": "pump", "value": "计量水泵",
                                     "derivation_type": "explicit", "assertion_kind": "fact", "evidence": [source]}]),
        ]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed" and len(result.attempts) == 1
    assert result.result.ontology_candidates[1].semantic_details.target_types[0].value.root == result.id_mapping["pump"]


def test_legacy_shaped_repair_subset_keeps_valid_candidates(tmp_path):
    chunk, index = inputs(tmp_path, "泵与阀用于输送工艺。")

    def responder(_, user):
        data = json.loads(user)
        source = {"ref": data["evidence_catalog"][0]["evidence_id"], "quote": "泵与阀"}
        out = response(data)
        valid = candidate("pump", "Entity", "泵", source)
        invalid = candidate("valve", "Entity", "阀", {**source, "quote": "伪造"})
        if "repair_items" not in data:
            out["ontology_candidates"] = [valid, invalid]
        else:
            assert len(data["repair_items"]) == 1
            out["ontology_candidates"] = [candidate("valve", "Entity", "阀", source)]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed" and len(result.attempts) == 2
    assert [item.name for item in result.result.ontology_candidates] == ["泵", "阀"]


def test_untyped_comparison_literal_keeps_original_condition_for_review(tmp_path):
    chunk, index = inputs(tmp_path, "泵体出现泄漏时，应停止水泵运行。")

    def responder(_, user):
        data = json.loads(user)
        source = {"ref": data["evidence_catalog"][0]["evidence_id"], "quote": "泵体出现泄漏时"}
        out = response(data)
        out["ontology_candidates"] = [
            candidate("pump", "Entity", "泵体", source),
            candidate("stop", "Action", "停泵", source,
                      preconditions=[claim({"object": "pump", "property": "泄漏状态",
                                            "operator": "equals", "value": "泄漏"}, source, "requirement")]),
        ]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    condition = result.result.ontology_candidates[1].semantic_details.preconditions[0].value
    assert condition.status == "pending_formalization" and condition.text == "泵体出现泄漏时"


def test_context_is_not_citable_and_unresolved_names_can_be_retained(tmp_path):
    chunk, index = inputs(tmp_path, "# 前章\n\n前章有参考装置。\n\n# 后章\n\n控制器依照前章装置调整流程。", "md")
    first = next(entry for entry in index.by_evidence.values() if entry.original_text == "前章有参考装置。")

    def responder(system, user):
        data = json.loads(user)
        assert "前章有参考装置" in data["supplemental_context"]["previous_excerpt"]
        source = proof(data, data["evidence_catalog"][-1])
        output = response(data)
        if "repair_feedback" not in data:
            source = {"document_id": data["document_id"], "block_id": first.block_id,
                      "evidence_id": first.source.evidence_id, "quote": first.original_text}
        output["unresolved_references"] = [{"original_name": "前章装置", "expected_role": "参考对象",
                                           "reason": "仅跨块出现", "evidence": [source]}]
        return json.dumps(output)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.result.unresolved_references[0].original_name == "前章装置"
    assert len(result.attempts) == 2


def test_normative_number_and_nested_condition_references(tmp_path):
    chunk, index = inputs(tmp_path, "当阀处于关闭状态时，压力不得超过8 MPa。")

    def responder(system, user):
        data = json.loads(user)
        quote = proof(data)
        out = response(data)
        out["ontology_candidates"] = [
            candidate("valve", "Entity", "隔离阀", quote),
            candidate("limit", "Rule", "关闭工况压力限制", quote,
                      constraint_nature=claim("prohibited", quote, "requirement"),
                      conclusion_or_requirement=claim("压力不得超过8 MPa", quote, "requirement"),
                      conditions=[claim({"operator": "NOT", "conditions": [
                          {"object": "valve", "property": "开闭状态", "operator": "=",
                           "value": {"value": "开启", "datatype": "string"}}
                      ]}, quote, "requirement")]),
        ]
        return json.dumps(out)

    result = OntologyIdentifier(MockLLMClient(responder)).identify(chunk, PROFILE, index)
    assert result.status == "completed"
    condition = result.result.ontology_candidates[1].semantic_details.conditions[0].value
    assert condition.conditions[0].object.root == result.id_mapping["valve"]
