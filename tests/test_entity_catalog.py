import json

import pytest

from document.pipeline import process_document
from identification.entity_catalog import build_entity_catalog, sample_blocks
from identification.staged import _proposal
from organization.entity_catalog import resolve_entities
from organization.disambiguation import AssessmentMetrics
from schemas.entity_catalog import CatalogType, EntityCatalog
from schemas.extraction import EntityResponse
from services.llm_client import MockLLMClient
from test_document_analyzer import mock_profile


def test_catalog_evidence_and_chunk_mapping(tmp_path):
    path = tmp_path / "sample.txt"
    path.write_text("加工设备使用刀具。检测设备检查工件。", encoding="utf-8")
    processed = process_document(path, client=MockLLMClient(mock_profile), output_root=tmp_path / "out")

    def respond(system, user):
        data = json.loads(user)
        ref = next(iter(data["sample"]))
        return json.dumps({"entity_classes": [
            {"object_class": "设备", "definition": "执行工业作业的设备类型",
             "evidence": [{"ref": ref, "quote": "加工设备"}]},
            {"object_class": "设备", "definition": "执行工业作业的设备类型",
             "evidence": [{"ref": ref, "quote": "检测设备"}]},
            {"object_class": "加工与检测用设备", "definition": "把两个用途拼进类名",
             "evidence": [{"ref": ref, "quote": "加工设备"}]},
            {"object_class": "虚构", "definition": "无证据", "evidence": [{"ref": ref, "quote": "不存在"}]},
        ], "categories": []}, ensure_ascii=False)

    catalog = build_entity_catalog(processed, MockLLMClient(respond))
    assert [x.name for x in catalog.categories] == ["设备"]
    entry = catalog.categories[0]
    assert {proof.quote for proof in entry.evidence} == {"加工设备", "检测设备"}
    proof = {"ref": "E1", "quote": "加工设备使用刀具"}
    response = EntityResponse.model_validate({"entities": [{
        "candidate_id": "x", "name": "加工设备", "definition": "加工用设备",
        "catalog_id": entry.catalog_id, "evidence": [proof],
        "source_terms": [{"term": "加工设备", "evidence": [proof]}],
    }]})
    proposed = _proposal(response, None, catalog)["ontology_candidates"][0]
    assert proposed["name"] == "设备"
    assert proposed["entity_catalog_id"] == entry.catalog_id
    assert proposed["source_terms"][0]["term"] == "加工设备"
    response.entities[0].catalog_id = "invalid"
    with pytest.raises(ValueError, match="未知实体目录"):
        _proposal(response, None, catalog)


def test_unmapped_review_is_batched_and_validated(tmp_path):
    from schemas.candidate import OntologyCandidate

    catalog = EntityCatalog(categories=[CatalogType(catalog_id="cat", name="设备", definition="作业设备",
                                                     evidence=[])], sample={})
    candidates = [OntologyCandidate.model_validate({
        "candidate_id": f"c{i}", "element_type": "Entity", "name": f"设备术语{i}",
        "definition": "执行作业", "semantic_details": {"kind": "Entity"},
        "identification_basis": "测试", "derivation_type": "inferred", "evidence": [{"document_id": "d", "block_id": "b",
                                                       "evidence_id": "e", "quote": "设备"}],
    }) for i in range(35)]
    calls = []
    def respond(system, user):
        data = json.loads(user)
        calls.append(len(data["candidates"]))
        return json.dumps({"decisions": [{"candidate_id": c["id"], "catalog_id": "cat"}
                                          for c in data["candidates"]]})
    metrics, issues = AssessmentMetrics(), []
    resolve_entities(candidates, catalog, MockLLMClient(respond), issues, metrics, tmp_path)
    assert calls == [16, 16, 3]
    assert all(c.entity_catalog_id == "cat" for c in candidates)
    assert not issues


def test_unmapped_entity_is_not_compiled_as_owl_class(tmp_path):
    from rdflib import RDF
    from rdflib.namespace import OWL
    from compiler.pipeline import compile_ontology, iri
    from schemas.ontology_ir import OntologyAxiom
    from validation.ir_validator import validate_ir
    from workflow.pipeline import build_ontology
    from test_build_workflow import _model

    path = tmp_path / "source.txt"
    path.write_text("产线液压泵出现异常。", encoding="utf-8")
    result = build_ontology(path, client=MockLLMClient(_model), output_root=tmp_path / "out")
    ir = result.ir
    entity = ir.entities[0]
    entity.entity_catalog_status = "unmapped"
    compiled = compile_ontology(ir)
    assert (iri(ir, entity.concept_id), RDF.type, OWL.Class) not in compiled.ontology
    ir.axioms.append(OntologyAxiom(axiom_id="test-axiom", subject=entity.concept_id, kind="subclass",
                                  object=entity.concept_id, source=entity.evidence, review_status="confirmed"))
    assert any(issue.error_type == "unmapped_entity" for issue in validate_ir(ir))


def test_fast_draft_reuses_seven_type_catalog_and_defers_fine_labels(tmp_path):
    from rdflib import RDFS
    from compiler.modeling import VOCAB
    from compiler.pipeline import compile_ontology, iri
    from identification.pipeline import identify_document
    from workflow.pipeline import finish_build
    from test_staged_extraction import provider

    path = tmp_path / "source.md"
    sentence = "设备使用油泥，检测其温度，过热会触发报警，环境温度应小于30℃。"
    path.write_text(f"# 制作\n\n{sentence}\n\n## 检测\n\n{sentence}", encoding="utf-8")
    processed = process_document(path, client=MockLLMClient(mock_profile), output_root=tmp_path / "out")
    labels = {"Entity": "设备", "Attribute": "温度", "Relation": "使用", "State": "热状态",
              "Event": "报警", "Action": "检查", "Rule": "环境控制要求"}

    def plan(context):
        ref = next(ref for ref, text in context["sample"].items() if "设备使用油泥" in text)
        proof = [{"ref": ref, "quote": "设备使用油泥"}]
        return {"entity_classes": [{"object_class": "设备", "definition": "可复用的设备大类", "evidence": proof}],
                "categories": [
                    {"element_type": kind, "name": name, "definition": f"{name}的可复用语义", "evidence": proof}
                    for kind, name in labels.items() if kind != "Entity"
                ]}

    def stage(system, context):
        entry = next(item for item in context["evidence_catalog"] if any(
            sentence in context["current_chunk"][start:end] for start, end in item.get("ranges", [])
        ))
        proof = [{"ref": entry["evidence_id"], "quote": sentence}]
        if "EntityResponse" in system:
            catalog_entry, = context["entity_catalog"]
            return {"entities": [{"candidate_id": "e", "name": "设备", "definition": "设备",
                                  "evidence": proof, "catalog_id": catalog_entry["catalog_id"]}]}
        if "PropertyRelationResponse" in system:
            assert {x["name"] for x in context["type_catalog"]} == {"温度", "使用"}
            return {
                "attributes": [{"candidate_id": "a", "name": "温度", "definition": "温度",
                                "evidence": proof, "owners": [{"value": "e", "evidence": proof}]}],
                "relations": [{"candidate_id": "r", "name": "使用", "definition": "使用", "evidence": proof}],
            }
        assert {x["element_type"] for x in context["type_catalog"]} == {"State", "Event", "Action", "Rule"}
        return {"ontology_candidates": [
            {"element_type": kind, "name": name, "definition": name, "evidence": proof}
            for kind, name in labels.items() if kind in {"State", "Event", "Action", "Rule"}
        ] + [{"element_type": "Rule", "name": "油泥加工区温度小于30℃", "definition": "一条详细要求",
              "evidence": proof}]}

    identified = identify_document(processed, provider(stage, catalog_handler=plan))
    assert identified.report.status == "completed"

    def no_model(*_):
        raise AssertionError("草稿构建不得调用语义模型")

    built = finish_build(processed, identified, MockLLMClient(no_model), embedding=no_model)
    report = json.loads((built.directory / "organization" / "organization_report.json").read_text())
    assert report["semantic_model_calls"] == report["semantic_assessments"] == 0
    assert report["embedding_modes"] == []
    assert {item.name for item in built.ir.all_concepts() if not item.deferred_by_catalog} == set(labels.values())
    assert len([x for x in built.ir.all_concepts() if not x.deferred_by_catalog]) == 7
    deferred, = [item for item in built.ir.rules if item.deferred_by_catalog]
    assert deferred.evidence[0].quote == sentence
    assert built.ir.concept_links[0].link_type == "attribute_owner"
    compiled = compile_ontology(built.ir)
    entity, = built.ir.entities
    declared_classes = compiled.ontology
    assert (iri(built.ir, entity.concept_id), RDFS.subClassOf, VOCAB.Entity) in declared_classes
    assert (iri(built.ir, built.ir.attributes[0].concept_id), RDFS.subClassOf, VOCAB.Entity) not in declared_classes
    assert deferred.concept_id in compiled.report["deferred_concepts"]
    assert deferred.name not in {str(label) for label in compiled.ontology.objects(None, RDFS.label)}
    assert (built.directory / "ontology" / "ontology.ttl").is_file()


def test_catalog_preserves_medium_level_and_rejects_invalid_parent(tmp_path):
    from pydantic import ValidationError
    from schemas.entity_catalog import CatalogResponse, EntityCatalog
    from identification.entity_catalog import _catalog_entries
    from document.parser import parse_document

    source = tmp_path / "source.txt"
    source.write_text("使用三坐标测量仪完成检测。", encoding="utf-8")
    document = parse_document(source)
    ref = document.blocks[0].source.evidence_id
    proof = [{"ref": ref, "quote": "三坐标测量仪"}]
    response = CatalogResponse.model_validate({"entity_classes": [{
        "object_class": "设备", "definition": "设备类别", "evidence": proof,
        "subtypes": [{"name": "测量设备", "definition": "执行测量的设备", "evidence": proof}]
    }], "categories": []})
    rows = _catalog_entries(response, {ref: document.blocks[0].content}, document)
    catalog = EntityCatalog(categories=rows, sample={ref: document.blocks[0].content})
    root, child = catalog.categories
    assert child.parent_id == root.catalog_id
    with pytest.raises(ValidationError):
        EntityCatalog(categories=[child], sample={})
