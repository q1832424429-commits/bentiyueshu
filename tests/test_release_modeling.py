import os

import pytest
from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef
from rdflib.namespace import OWL, SH, XSD

from compiler.pipeline import VOCAB, compile_ontology, iri
from schemas.ontology_ir import ConceptDefinition, OntologyAxiom, OntologyConstraint
from schemas.validation import RepairPatch
from test_compilation_validation import _draft
from validation.ir_validator import apply_local_repairs, validate_ir
from validation.pipeline import ValidationCase, validate_ontology
from workflow.release import prepare_turtle_release


def test_reviewed_turtle_rewrites_all_seven_types_and_legacy_predicates(tmp_path):
    source, output = tmp_path / "candidate.ttl", tmp_path / "release.ttl"
    ex = Namespace("https://example.org/industrial#")
    draft = Graph()
    draft.add((URIRef("https://example.org/industrial"), RDF.type, OWL.Ontology))
    for annotation in (VOCAB.elementType, VOCAB.reviewStatus, VOCAB.source):
        draft.add((annotation, RDF.type, OWL.AnnotationProperty))
    types = {"Entity": OWL.Class, "Action": OWL.Class, "State": OWL.Class, "Event": OWL.Class, "Rule": OWL.Class,
             "Attribute": OWL.DatatypeProperty, "Relation": OWL.ObjectProperty}
    for name in types:
        draft.add((ex[name], RDF.type, OWL.Class))
        draft.add((ex[name], VOCAB.elementType, Literal(name)))
        draft.add((ex[name], VOCAB.reviewStatus, Literal("pending" if name == "Attribute" else "confirmed")))
    draft.add((ex.Attribute, RDFS.label, Literal("模型间温度")))
    draft.add((ex.Attribute, VOCAB.source, Literal("doc-1:b00049:source")))
    for name in ("Attribute", "Relation"):
        legacy = ex[f"property/{name}"]
        draft.add((legacy, RDF.type, types[name]))
        draft.add((legacy, RDFS.domain, ex.Entity))
        draft.add((ex.device, RDF.type, ex.Entity))
        draft.add((ex.peer, RDF.type, ex.Entity))
    draft.add((ex["property/Relation"], RDFS.range, ex.Entity))
    draft.add((ex.device, ex["property/Relation"], ex.peer))
    draft.add((ex.device, ex["property/Attribute"], Literal(25, datatype=XSD.integer)))
    draft.serialize(destination=source, format="turtle")
    with pytest.raises(ValueError, match="未明确审核通过"):
        prepare_turtle_release(source, output)
    assert not output.exists()

    draft.set((ex.Attribute, VOCAB.reviewStatus, Literal("confirmed", datatype=XSD.string)))
    draft.serialize(destination=source, format="turtle")
    original = source.read_bytes()
    robot = os.getenv("ONTOLOGY_ROBOT")
    report = prepare_turtle_release(source, output, robot_executable=robot)
    if robot:
        assert [item["status"] for item in report["owl_checks"]] == ["passed", "passed"]
    assert report["reviewed_concepts"] == 7
    assert original == source.read_bytes()
    modeled = Graph().parse(output, format="turtle")
    for name, kind in types.items():
        assert set(modeled.objects(ex[name], RDF.type)) == {kind}
    assert modeled.value(ex.Attribute, VOCAB.source) == Literal("doc-1:b00049:source")
    assert modeled.value(ex.Attribute, RDFS.label) == Literal("模型间温度")
    assert modeled.value(ex.Relation, RDFS.range) == ex.Entity
    assert not any(term in {ex["property/Relation"], ex["property/Attribute"]} for triple in modeled for term in triple)
    query = "SELECT ?temperature ?peer WHERE { ?device a ex:Entity ; ex:Attribute ?temperature ; ex:Relation ?peer . }"
    assert [tuple(row) for row in modeled.query(query, initNs={"ex": ex})] == [(Literal(25), ex.peer)]


def test_ir_recompile_uses_canonical_iri_for_owl_axioms_and_shacl(tmp_path):
    processed, _, ir = _draft(tmp_path)
    entity = ir.entities[0]
    attribute = ir.attributes[0]
    reference = {**attribute.model_dump(mode="json"), "element_type": "Relation", "details": [],
                 "concept_id": "transport", "name": "输送至", "review_status": "confirmed"}
    relation = ConceptDefinition.model_validate(reference)
    ir.relations.append(relation)
    assert (iri(ir, attribute.concept_id), RDF.type, OWL.Class) in compile_ontology(ir).ontology
    ir, decision = apply_local_repairs(ir, [RepairPatch(target_kind="concept", target_ref=attribute.concept_id,
                                                      review_status="confirmed", reason="合成样例审核")])
    assert decision[0].after == "confirmed"
    higher = ir.attributes[0].model_copy(update={"concept_id": "general-measurement"})
    ir.attributes.append(higher)
    ir.axioms = [
        OntologyAxiom(axiom_id="attr-parent", kind="subclass", subject=attribute.concept_id, object=higher.concept_id,
                      source=attribute.evidence, review_status="confirmed"),
        OntologyAxiom(axiom_id="rel-domain", kind="domain", subject=relation.concept_id, object=entity.concept_id,
                      source=entity.evidence, review_status="confirmed"),
    ]
    path = iri(ir, attribute.concept_id)
    legacy_path = ir.namespace + "property/" + attribute.concept_id
    common = {
        "target_ref": entity.concept_id, "target_path": legacy_path,
        "applicable_scope": entity.domain_scope, "scope_is_target_class": True,
        "severity": "violation", "origin": "human", "source": attribute.evidence, "review_status": "confirmed",
    }
    ir.constraints = [
        OntologyConstraint.model_validate({**common, "constraint_id": "measure-shape", "detail": {"kind": "required"}}),
        OntologyConstraint.model_validate({**common, "constraint_id": "condition-shape", "detail": {
            "kind": "conditional", "required_path": "property/general-measurement", "requirement": "超限时需记录上位量测",
            "condition": {"object": entity.concept_id, "property": legacy_path, "operator": ">",
                          "value": {"value": 30, "datatype": "integer"}},
        }}),
    ]
    built = compile_ontology(ir)
    assert built.report["legacy_property_iris"][legacy_path] == str(path)
    assert (path, RDFS.subPropertyOf, iri(ir, higher.concept_id)) in built.ontology
    assert (path, RDF.type, OWL.Class) not in built.ontology
    assert (iri(ir, relation.concept_id), RDFS.domain, iri(ir, entity.concept_id)) in built.ontology
    assert path in set(built.shapes.objects(None, SH.path))
    sparql = "\n".join(map(str, built.shapes.objects(None, SH.select)))
    assert legacy_path not in sparql
    assert f"<{path}>" in sparql and f"<{iri(ir, higher.concept_id)}>" in sparql
    entity_instance = iri(ir, "device-1")
    negative = Graph().add((entity_instance, RDF.type, iri(ir, entity.concept_id)))
    positive = Graph() + negative
    positive.add((entity_instance, path, Literal(25)))
    over_limit = Graph() + negative
    over_limit.add((entity_instance, path, Literal(35)))
    with_required = Graph() + over_limit
    with_required.add((entity_instance, iri(ir, higher.concept_id), Literal(35)))
    report = validate_ontology(ir, built, evidence=processed.evidence_index, robot_executable=os.getenv("ONTOLOGY_ROBOT"),
                               cases=(ValidationCase("新 IRI 有数值", positive, True),
                                      ValidationCase("新 IRI 无数值", negative, False),
                                      ValidationCase("新 IRI 条件触发", over_limit, False),
                                      ValidationCase("新 IRI 条件满足", with_required, True)))
    assert all(check.status == "passed" for check in report.checks if check.name.startswith(("新 IRI", "OWL 2 DL")))

    ir.axioms[0].object = entity.concept_id
    ir.constraints[0].target_ref = attribute.concept_id
    assert {item.error_type for item in validate_ir(ir)} >= {"incompatible_property_axiom", "property_used_as_class"}
