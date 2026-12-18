"""RDF graph representation and complete retrieval of validation-time hyperedges."""

import json

from rdflib import BNode, Graph, Literal, RDF, URIRef
from rdflib.namespace import XSD

from compiler.pipeline import VOCAB, iri
from schemas.hyperedge import Hyperedge


def record_hyperedge(graph: Graph, ir, edge: Hyperedge, *, reuse: URIRef | None = None) -> URIRef:
    node = reuse if reuse is not None else iri(ir, edge.hyperedge_id)
    graph.add((node, RDF.type, iri(ir, edge.hyperedge_type)))
    graph.add((node, VOCAB.hyperedgeId, Literal(edge.hyperedge_id)))
    graph.add((node, VOCAB.definition, Literal(edge.definition)))
    graph.add((node, VOCAB.assertionKind, Literal(str(edge.assertion_kind))))
    for record in edge.source:
        graph.add((node, VOCAB.source, Literal(record.model_dump_json(), datatype=RDF.JSON)))
    for field, predicate in (("time", VOCAB.time), ("location", VOCAB.location),
                             ("version", VOCAB.version), ("verification_status", VOCAB.verificationStatus)):
        value = edge.model_dump(mode="json")[field]
        if value is not None:
            graph.add((node, predicate, Literal(json.dumps(value, ensure_ascii=False), datatype=RDF.JSON)))
    for position, participant in enumerate(edge.participants):
        part = BNode()
        graph.add((node, VOCAB.participant, part))
        graph.add((part, VOCAB.order, Literal(position)))
        graph.add((part, VOCAB.role, Literal(participant.role)))
        graph.add((part, VOCAB.node, iri(ir, participant.node_ref.root)))
    for position, parameter in enumerate(edge.parameters):
        part = BNode()
        graph.add((node, VOCAB.parameter, part))
        graph.add((part, VOCAB.order, Literal(position)))
        if parameter.owner_role:
            graph.add((part, VOCAB.ownerRole, Literal(parameter.owner_role)))
        if parameter.owner_node_ref:
            graph.add((part, VOCAB.ownerNode, iri(ir, parameter.owner_node_ref.root)))
        if parameter.attribute_ref:
            graph.add((part, VOCAB.attribute, iri(ir, parameter.attribute_ref.root)))
        if parameter.value is not None:
            graph.add((part, VOCAB.value, Literal(json.dumps(parameter.model_dump(mode="json")["value"], ensure_ascii=False),
                                                datatype=RDF.JSON)))
        for name, predicate in (("datatype", VOCAB.datatype), ("unit", VOCAB.unit), ("value_semantics", VOCAB.valueSemantics)):
            metadata = parameter.model_dump(mode="json")[name]
            if metadata is not None:
                graph.add((part, predicate, Literal(json.dumps(metadata, ensure_ascii=False), datatype=RDF.JSON)))
    condition = edge.model_dump(mode="json")["conditions"]
    if condition is not None:
        graph.add((node, VOCAB.condition, Literal(json.dumps(condition, ensure_ascii=False), datatype=RDF.JSON)))
    return node


def find_hyperedges(graph: Graph, participant: URIRef) -> list[URIRef]:
    result = graph.query("""
        PREFIX v: <urn:industrial-ontology:vocab:>
        SELECT DISTINCT ?edge WHERE { ?edge v:participant/v:node ?target }
        ORDER BY ?edge
    """, initBindings={"target": participant})
    return [row.edge for row in result]


def read_hyperedge(graph: Graph, node: URIRef) -> dict:
    if graph.value(node, VOCAB.hyperedgeId) is None:
        raise KeyError(str(node))

    def object_value(subject, predicate):
        value = graph.value(subject, predicate)
        if value is None:
            return None
        return json.loads(str(value)) if isinstance(value, Literal) and value.datatype == RDF.JSON else str(value)

    def ordered(predicate):
        return sorted(graph.objects(node, predicate), key=lambda child: int(graph.value(child, VOCAB.order) or 0))

    return {
        "id": object_value(node, VOCAB.hyperedgeId),
        "rdf_types": sorted(map(str, graph.objects(node, RDF.type))),
        "definition": object_value(node, VOCAB.definition),
        "assertion_kind": object_value(node, VOCAB.assertionKind),
        "participants": [{"role": object_value(item, VOCAB.role), "node_ref": object_value(item, VOCAB.node)}
                         for item in ordered(VOCAB.participant)],
        "parameters": [
            {name: object_value(item, predicate) for name, predicate in (
                ("attribute_ref", VOCAB.attribute), ("owner_role", VOCAB.ownerRole), ("owner_node_ref", VOCAB.ownerNode),
                ("value", VOCAB.value), ("datatype", VOCAB.datatype), ("unit", VOCAB.unit),
                ("value_semantics", VOCAB.valueSemantics),
            )} for item in ordered(VOCAB.parameter)
        ],
        "conditions": object_value(node, VOCAB.condition),
        "rule_refs": sorted(map(str, graph.objects(node, VOCAB.rule))),
        "source": [json.loads(str(item)) for item in graph.objects(node, VOCAB.source)],
        **{name: object_value(node, predicate) for name, predicate in (
            ("time", VOCAB.time), ("location", VOCAB.location), ("version", VOCAB.version),
            ("verification_status", VOCAB.verificationStatus),
        )},
    }
