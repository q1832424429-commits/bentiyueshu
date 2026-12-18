import json
from collections import Counter
from pathlib import Path
from threading import Barrier, Lock

import httpx
import pytest

from document.pipeline import process_document
from compiler.pipeline import compile_ontology, write_compilation
from construction.pipeline import build_ir
from identification.identifier import IdentificationConfig
from identification.pipeline import identify_document
from organization.pipeline import organize_document
from schemas.extraction import OtherElementsResponse
from services.llm_client import MockLLMClient, OpenAICompatibleClient
from test_document_analyzer import mock_profile


def provider(handler, catalog_handler=None):
    def send(request):
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"}
        context = json.loads(body["messages"][1]["content"])
        # Existing stage tests exercise the fallback protocol.
        if "sample" in context and "ontology_scope" in context:
            message = catalog_handler(context) if catalog_handler else {"entity_classes": [], "categories": []}
        else:
            message = handler(body["messages"][0]["content"], context)
        return httpx.Response(200, json={
            "id": "mock", "object": "chat.completion", "created": 0, "model": "deepseek-v4-flash",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": json.dumps(message)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130},
        })

    return OpenAICompatibleClient("deepseek-v4-flash", "https://offline.invalid/v1", "test",
                                  retries=0, transport=httpx.MockTransport(send))


def concept(identifier, name, definition, evidence):
    return {"candidate_id": identifier, "name": name, "definition": definition, "evidence": [evidence]}


def test_other_elements_schema_exposes_only_four_type_candidate_fields():
    item = OtherElementsResponse.model_json_schema()["properties"]["ontology_candidates"]["items"]
    assert set(item["properties"]) == {"element_type", "name", "definition", "evidence"}
    assert set(item["required"]) == set(item["properties"])


def test_broad_ontology_types_keep_specific_terms_out_of_classes(tmp_path):
    document = tmp_path / "input.txt"
    document.write_text("模型制作区使用油泥制作模型。油泥需要在烤箱中软化。模型间的温度应保持在15～20℃。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")

    def handler(system, context):
        ref = context["evidence_catalog"][0]["evidence_id"]
        first = {"ref": ref, "quote": "模型制作区使用油泥制作模型"}
        second = {"ref": ref, "quote": "油泥需要在烤箱中软化"}
        third = {"ref": ref, "quote": "模型间的温度应保持在15～20℃"}
        if "EntityResponse" in system:
            return {"entities": [
                {**concept("place", "场所", "模型制作活动所在的场所类型", first),
                 "source_terms": [{"term": "模型制作区", "evidence": [first]}]},
                {**concept("material", "材料", "模型制作所使用的物料类型", first),
                 "source_terms": [{"term": "油泥", "evidence": [first]}]},
                {**concept("equipment", "设备", "辅助材料处理的设备类型", second),
                 "source_terms": [{"term": "烤箱", "evidence": [second]}]},
            ]}
        if "PropertyRelationResponse" in system:
            return {"attributes": [
                {**concept("temperature", "温度", "场所的环境温度性质", third),
                 "owners": [{"value": "place", "evidence": [third]}],
                 "source_terms": [{"term": "模型间的温度", "evidence": [third]}]},
            ], "relations": [
                {**concept("use", "使用", "场所对材料的使用关系", first),
                 "sources": [{"value": "place", "evidence": [first]}],
                 "targets": [{"value": "material", "evidence": [first]}],
                 "source_terms": [{"term": "使用", "evidence": [first]}]},
            ]}
        return {"ontology_candidates": [
            {"element_type": "Action", "name": "软化", "definition": "使材料适于塑形的操作类型", "evidence": [second]},
            {"element_type": "Rule", "name": "温控要求", "definition": "场所温度保持规定范围的要求类型", "evidence": [third]},
        ]}

    identified = identify_document(processed, provider(handler))
    assert identified.report.status == "completed"

    def connect(_, user):
        data = json.loads(user)
        if data["task"] == "parent_generalization":
            return '{"proposals":[]}'
        assert data["task"] == "concept_link_supplement"
        context, = data["contexts"]
        ids = {concept["name"]: ref for ref, concept in context["concepts"].items()}

        def link(source, kind, target, quote):
            return {"context_id": context["context_id"], "source_ref": ids[source], "link_type": kind,
                    "target_ref": ids[target], "evidence": [{"ref": "E1", "quote": quote}]}

        softening = "油泥需要在烤箱中软化"
        requirement = "模型间的温度应保持在15～20℃"
        return json.dumps({"links": [
            link("软化", "action_tool", "设备", softening),
            link("软化", "action_target", "材料", softening),
            link("温控要求", "rule_applies_to", "场所", requirement),
            link("温控要求", "rule_constrains_attribute", "温度", requirement),
            link("温控要求", "rule_constrains_attribute", "设备", requirement),
            link("软化", "action_executor", "设备", "原文不存在的引文"),
        ]})

    organized = organize_document(processed, identified, MockLLMClient(connect), semantic_review=True)
    ir = build_ir(organized, processed)
    assert {item.name for item in ir.entities} == {"场所", "材料", "设备"}
    assert [item.name for item in ir.relations] == ["使用"]
    assert [item.name for item in ir.attributes] == ["温度"]
    material = next(item for item in ir.entities if item.name == "材料")
    assert "油泥" not in material.aliases
    assert any(item.term == "油泥" and item.concept_id == material.concept_id for item in ir.terminology_mappings)
    output = tmp_path / "ontology"
    write_compilation(ir, compile_ontology(ir), output)
    terms = json.loads((output / "terminology_mappings.json").read_text(encoding="utf-8"))
    assert any(row["term"] == "油泥" and row["review_status"] == "pending" for row in terms)
    assert 'rdfs:label "油泥"' not in (output / "ontology.ttl").read_text(encoding="utf-8")

    links = json.loads((output / "concept_links.json").read_text(encoding="utf-8"))
    names = {item.concept_id: item.name for item in ir.all_concepts()}
    assert {(names[row["source_ref"]], row["link_type"], names[row["target_ref"]]) for row in links} == {
        ("温度", "attribute_owner", "场所"),
        ("使用", "relation_source", "场所"),
        ("使用", "relation_target", "材料"),
        ("软化", "action_tool", "设备"),
        ("软化", "action_target", "材料"),
        ("温控要求", "rule_applies_to", "场所"),
        ("温控要求", "rule_constrains_attribute", "温度"),
    }
    assert ir.model_dump(mode="json")["concept_links"] == links
    assert all(row["review_status"] == "pending" and row["evidence"] for row in links)
    assert not ir.constraints and not ir.business_rules
    issues = [issue for issue in organized.report.issues if issue.code == "invalid_concept_link"]
    assert any("类别不匹配" in issue.message for issue in issues)
    assert any("片段不匹配" in issue.message for issue in issues)

    # Old organization artifacts still carry enough information to recover the original links.
    old = organized.model_copy(update={"concept_links": None})
    assert {row.link_type for row in build_ir(old, processed).concept_links} == {
        "attribute_owner", "relation_source", "relation_target",
    }


def test_relation_statement_is_repaired_to_predicate_label(tmp_path):
    document = tmp_path / "input.txt"
    document.write_text("模型制作区使用油泥。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")
    calls = 0

    def handler(system, context):
        nonlocal calls
        proof = {"ref": context["evidence_catalog"][0]["evidence_id"], "quote": "模型制作区使用油泥"}
        if "EntityResponse" in system:
            return {"entities": [concept("place", "场所", "活动场所类型", proof),
                                 concept("material", "材料", "制作所需物料类型", proof)]}
        if "PropertyRelationResponse" in system:
            calls += 1
            name = "场所使用材料" if calls == 1 else "使用"
            return {"attributes": [], "relations": [
                {**concept("use", name, "场所对材料的使用关系", proof),
                 "sources": [{"value": "place", "evidence": [proof]}],
                 "targets": [{"value": "material", "evidence": [proof]}]},
            ]}
        return {"ontology_candidates": []}

    result = identify_document(processed, provider(handler))
    assert calls == 2 and result.report.status == "completed"
    assert [item.name for item in result.outcomes[0].result.ontology_candidates if item.element_type == "Relation"] == ["使用"]


def test_instructor_stages_keep_evidence_and_merge_entities_across_concurrent_chunks(tmp_path, capsys):
    document = tmp_path / "input.md"
    document.write_text("# 甲\n\n泵向罐输液。\n\n# 乙\n\n泵向罐输液。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")
    assert len(processed.chunks) == 2
    gate, lock, calls = Barrier(2), Lock(), Counter()

    def handler(system, context):
        section = context["section_path"][-1]
        proof = {"ref": context["evidence_catalog"][-1]["evidence_id"], "quote": "泵向罐输液"}
        if "EntityResponse" in system:
            with lock:
                calls[section] += 1
                first = calls[section] == 1
            if first:
                gate.wait(timeout=5)
            pump = concept("e1", "泵", "输送液体的设备", proof)
            if section == "甲" and first:
                pump.pop("evidence")
            return {"entities": [pump, concept("e2", "罐", "容纳液体的设备", proof)]}
        if "PropertyRelationResponse" in system:
            assert [item["candidate_id"] for item in context["accepted_concepts"]] == ["e1", "e2"]
            source = {"value": "e1", "evidence": [proof]}
            target = {"value": "e2", "evidence": [proof]}
            return {"attributes": [{**concept("a1", "输液能力", "设备输送液体的能力", proof), "owners": [source]}],
                    "relations": [{**concept("r1", "输送", "向其他设备输送液体", proof),
                                   "sources": [source], "targets": [target]}]}
        assert "OtherElementsResponse" in system
        return {
            "ontology_candidates": [{"element_type": "Action", "name": "输液操作",
                                     "definition": "执行液体输送", "evidence": [proof]}],
            "hyperedge_candidates": [{**concept("h1", "输液场景", "输液操作与两端对象的组合", proof),
                "participant_candidates": [
                    {"participant_id": key, "role_name": role, "role_semantics": role, "concept_ref": key, "evidence": [proof]}
                    for key, role in (("e1", "来源设备"), ("e2", "接收设备"), ("other-0001", "操作"))
                ],
                "condition_candidates": [{"value": "泵向罐输液", "evidence": [proof]}],
                "construction_basis": {"joint_business_semantics": "操作与设备角色共享语境",
                    "binary_decomposition_loses_meaning": True, "lost_meaning": "共同场景",
                    "existing_node_sufficient": False, "existing_node_assessment": "测试分阶段关联"}}],
        }

    identified = identify_document(processed, provider(handler), config=IdentificationConfig(workers=2))
    traces = [json.loads(line) for line in capsys.readouterr().err.splitlines()
              if line.startswith('{"stage":')]
    staged_traces = [item for item in traces if item["stage"].startswith("candidate_extraction.")]
    assert staged_traces and all(item["chunk_id"] and item["prompt_chars"] > 0 for item in staged_traces)
    assert all(item["prompt_files"][0] == "staged_common.md" for item in staged_traces)
    assert all(item["config_files"] == [
        "seven_elements.yaml", "semantic_boundaries.yaml", "hyperedge_spec.yaml"
    ] for item in staged_traces)
    assert identified.report.status == "completed"
    assert identified.report.model_attempt_count == 7
    assert identified.report.usage.input_tokens == 700
    assert [attempt.phase for attempt in identified.outcomes[0].attempts] == [
        "entities", "entities", "properties_and_relations", "other_elements",
    ]
    edge = identified.outcomes[0].result.hyperedge_candidates[0]
    assert edge.condition_candidates[0].value.status == "pending_formalization"
    assert not any(link.link_type == "action_executor" for link in identified.outcomes[0].result.semantic_links)
    result = organize_document(processed, identified)
    pumps = [item for item in result.concepts if item.name == "泵"]
    assert len(pumps) == 1 and len(pumps[0].evidence) == 2
    assert set(link.source_ref.root for link in result.semantic_links if link.link_type == "relation_source") <= {
        item.canonical_concept_id for item in result.concepts if item.element_type == "Relation"
    }
    assert all(link.target_ref.root == pumps[0].canonical_concept_id for link in result.semantic_links
               if link.link_type == "relation_source")


def test_instructor_rejects_fabricated_quote_without_losing_valid_stage(tmp_path):
    document = tmp_path / "input.txt"
    document.write_text("工业泵输液。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")

    def handler(system, context):
        ref = context["evidence_catalog"][0]["evidence_id"]
        if "EntityResponse" in system:
            return {"entities": [concept("e1", "工业泵", "输液设备", {"ref": ref, "quote": "工业泵"})]}
        if "PropertyRelationResponse" in system:
            return {"attributes": [concept("a1", "容量", "设备的容量", {"ref": ref, "quote": "虚构引文"})],
                    "relations": []}
        return {"ontology_candidates": []}

    identified = identify_document(processed, provider(handler))
    outcome = identified.outcomes[0]
    assert outcome.status == "partial"
    assert [item.name for item in outcome.result.ontology_candidates] == ["工业泵"]
    assert len(outcome.attempts) == 4
    assert all("引用文字" in attempt.error for attempt in outcome.attempts if attempt.phase == "properties_and_relations")


def test_other_elements_repair_only_failed_rows_and_keep_valid_types(tmp_path):
    document = tmp_path / "input.txt"
    document.write_text("油泥需要在烤箱中软化，模型间的温度应保持在恒温15~20℃。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")
    requests = []

    def handler(system, context):
        requests.append(context)
        ref = context["evidence_catalog"][0]["evidence_id"]
        proof = {"ref": ref, "quote": "油泥需要在烤箱中软化"}
        if "EntityResponse" in system:
            return {"entities": []}
        if "PropertyRelationResponse" in system:
            return {"attributes": [], "relations": []}
        if "OtherElementsRepairResponse" in system:
            assert [(item["section"], item["index"]) for item in context["repair_items"]] == [
                ("ontology_candidates", 1), ("ontology_candidates", 2),
            ]
            assert context["accepted_concepts"][0]["name"] == "油泥软化状态"
            return {"repairs": [
                {"section": "ontology_candidates", "index": 1,
                 "item": {"element_type": "Action", "name": "油泥软化",
                          "definition": "使油泥适合塑形的操作类型", "evidence": [proof]}},
                {"section": "ontology_candidates", "index": 2, "item": None,
                 "reason": "原文没有支持该名称的规则类型"},
            ]}
        assert "OtherElementsResponse" in system
        return {"ontology_candidates": [
            {"element_type": "State", "name": "油泥软化状态",
             "definition": "油泥经过软化后的状态类型", "evidence": [proof]},
            {"element_type": "Action", "name": "油泥软化",
             "definition": "使油泥适合塑形的操作类型",
             "evidence": [{"ref": ref, "quote": "虚构引文"}]},
            {"element_type": "Rule", "definition": "缺少名称", "evidence": [proof]},
        ]}

    outcome = identify_document(processed, provider(handler)).outcomes[0]
    assert outcome.status == "completed"
    assert [item.name for item in outcome.result.ontology_candidates] == ["油泥软化状态", "油泥软化"]
    assert set(outcome.id_mapping) == {"other-0001", "other-0002"}
    assert [item.candidate_id for item in outcome.result.ontology_candidates] == [
        outcome.id_mapping["other-0001"], outcome.id_mapping["other-0002"],
    ]
    assert any("移除无支持条目" in item for item in outcome.result.uncertainties)
    assert len(requests) == 4


def test_other_elements_unrepaired_row_is_partial_but_valid_row_survives(tmp_path):
    document = tmp_path / "input.txt"
    document.write_text("工业泵输液。", encoding="utf-8")
    processed = process_document(document, client=MockLLMClient(mock_profile), output_root=tmp_path / "runs")

    def handler(system, context):
        ref = context["evidence_catalog"][0]["evidence_id"]
        if "EntityResponse" in system:
            return {"entities": []}
        if "PropertyRelationResponse" in system:
            return {"attributes": [], "relations": []}
        if "OtherElementsRepairResponse" in system:
            return {"repairs": []}
        return {"ontology_candidates": [
            {"element_type": "Action", "name": "输液", "definition": "输送液体的操作类型",
             "evidence": [{"ref": ref, "quote": "工业泵输液"}]},
            {"element_type": "Rule", "name": "虚构规则", "definition": "不存在的要求",
             "evidence": [{"ref": ref, "quote": "不存在的原文"}]},
        ], "hyperedge_candidates": ["invalid hyperedge"]}

    outcome = identify_document(processed, provider(handler)).outcomes[0]
    assert outcome.status == "partial"
    assert [item.name for item in outcome.result.ontology_candidates] == ["输液"]
    assert "ontology_candidates[1]" in outcome.error
    assert "hyperedge_candidates[0]" in outcome.error


def test_uploaded_docx_passes_document_scope_and_keeps_candidate_evidence(tmp_path):
    document = Path(__file__).resolve().parents[1] / "1.docx"
    if not document.is_file():
        pytest.skip("需要项目中的 1.docx 原始文档")

    scope = "汽车造型工作流程、工作环境、设备工具与模型制作"
    requests = []

    def handler(system, context):
        if "DomainProfile" in system:
            assert context["user_scope"] is None
            headings = {
                item["text"]: item["evidence_id"] for item in context["outline"]
            }
            evidence_refs = [headings[heading] for heading in (
                "1.2 造型设计的工作性质和内容",
                "1.3 设计工作的环境、设备和工具",
                "2. 模型制作区",
            )]
            return {
                "industry": ["汽车"], "domain": ["汽车造型设计"], "ontology_scope": scope,
                "document_type": "设计教材", "summary": "介绍汽车造型及模型制作的工作内容。",
                "business_scenarios": ["造型设计", "模型制作"], "core_topics": [],
                "terminology_context": {}, "uncertainties": [], "evidence_refs": evidence_refs,
            }

        assert context["ontology_scope"] == scope
        assert context["user_scope"] is None
        assert context["domain"] == {"industry": ["汽车"], "domain": ["汽车造型设计"]}
        current = context["current_chunk"]
        requests.append(current)
        material_quote = "模型使用的主要材料是油泥"
        temperature_quote = "模型间的温度应保持在恒温15~20℃"
        action_quote = "油泥需要在烤箱中软化"
        if material_quote not in current:
            if "EntityResponse" in system:
                return {"entities": []}
            if "PropertyRelationResponse" in system:
                return {"attributes": [], "relations": []}
            return {"ontology_candidates": []}

        def proof(quote):
            entry = next(item for item in context["evidence_catalog"] if any(
                quote in current[start:end] for start, end in item.get("ranges", [])
            ))
            return {"ref": entry["evidence_id"], "quote": quote}

        def claim(value, quote):
            return {"value": value, "evidence": [proof(quote)]}

        if "EntityResponse" in system:
            return {"entities": [
                concept("space", "模型间", "用于制作造型模型的工作空间", proof(temperature_quote)),
                concept("model", "造型模型", "用于表达汽车造型的模型", proof(material_quote)),
                concept("clay", "油泥", "用于制作造型模型的材料", proof(material_quote)),
            ]}
        if "PropertyRelationResponse" in system:
            return {
                "attributes": [{**concept("temp", "模型间温度", "模型间的温度", proof(temperature_quote)),
                                "owners": [claim("space", temperature_quote)]}],
                "relations": [{**concept("material", "以材料制作", "模型与其制作材料之间的关系",
                                          proof(material_quote)),
                               "sources": [claim("model", material_quote)],
                               "targets": [claim("clay", material_quote)]}],
            }
        assert "OtherElementsResponse" in system
        return {"ontology_candidates": [{"element_type": "Action", "name": "油泥软化",
                                         "definition": "使油泥适合塑形的工艺操作",
                                         "evidence": [proof(action_quote)]}]}

    client = provider(handler)
    processed = process_document(document, client=client, output_root=tmp_path / "runs")
    identified = identify_document(processed, client, config=IdentificationConfig(workers=1))
    assert identified.report.status == "completed"
    assert len(requests) == 3 * len(processed.chunks)
    assert any("捷达" in text for text in requests)
    assert any("LV包" in text for text in requests)
    candidates = [item for outcome in identified.outcomes for item in outcome.result.ontology_candidates]
    assert {(item.element_type, item.name) for item in candidates} == {
        ("Entity", "模型间"), ("Entity", "造型模型"), ("Entity", "油泥"),
        ("Attribute", "模型间温度"), ("Relation", "以材料制作"), ("Action", "油泥软化"),
    }
    assert all(proof.block_id.endswith(":b00049") for item in candidates for proof in item.evidence)
