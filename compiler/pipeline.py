"""Deterministic OWL, SHACL, and business-rule compilation from one IR."""

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from rdflib import BNode, Graph, Literal, Namespace, RDF, RDFS, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, SH, SKOS, XSD

from compiler.modeling import VOCAB, rewrite_reviewed_types
from schemas.common import Condition, ConditionGroup, Value
from schemas.ontology_ir import OntologyIR
from services.specification_loader import SpecificationLoader
from validation.ir_validator import validate_ir

RECORD = Namespace("urn:industrial-ontology:record:")
XSD_TYPES = {"string", "integer", "decimal", "float", "double", "boolean", "date", "dateTime", "nonNegativeInteger"}
OPERATORS = {"EQ": "=", "NE": "!=", "GT": ">", "GE": ">=", "LT": "<", "LE": "<=",
             "=": "=", "!=": "!=", ">": ">", ">=": ">=", "<": "<", "<=": "<="}


@dataclass(frozen=True)
class CompiledOntology:
    ontology: Graph
    shapes: Graph
    rules: list[dict]
    report: dict


def iri(ir, identifier):
    return URIRef(ir.namespace + quote(identifier, safe=""))


def _property(ir, identifier):
    return URIRef(ir.namespace + "property/" + quote(identifier, safe=""))


def _path(ir, value, property_iris=None):
    node = URIRef(value) if urlsplit(value).scheme in {"https", "http", "urn"} else iri(ir, value)
    if not property_iris:
        return node
    if value.startswith("property/"):
        return property_iris.get(URIRef(ir.namespace + value), node)
    return property_iris.get(node, node)


def _node_shape(graph, target):
    existing = graph.value(predicate=SH.targetClass, object=target)
    if existing is not None:
        return existing
    node = BNode()
    graph.add((node, RDF.type, SH.NodeShape))
    graph.add((node, SH.targetClass, target))
    return node


def _property_shape(graph, node, path):
    prop = BNode()
    graph.add((node, SH.property, prop))
    graph.add((prop, RDF.type, SH.PropertyShape))
    graph.add((prop, SH.path, path))
    return prop


def _qualified_role(graph, node, role, *, min_count=None, max_count=None, allowed=None, severity=SH.Violation):
    if min_count is not None or max_count is not None:
        prop = _property_shape(graph, node, VOCAB.participant)
        graph.add((prop, SH.severity, severity))
        qualification = BNode()
        graph.add((prop, SH.qualifiedValueShape, qualification))
        role_shape = _property_shape(graph, qualification, VOCAB.role)
        graph.add((role_shape, SH.hasValue, Literal(role)))
        if min_count is not None:
            graph.add((prop, SH.qualifiedMinCount, Literal(min_count)))
        if max_count is not None:
            graph.add((prop, SH.qualifiedMaxCount, Literal(max_count)))
    if allowed:
        participant = _property_shape(graph, node, VOCAB.participant)
        graph.add((participant, SH.severity, severity))
        has_other_role, correct_type = BNode(), BNode()
        matches_role = BNode()
        graph.add((has_other_role, SH["not"], matches_role))
        graph.add((_property_shape(graph, matches_role, VOCAB.role), SH.hasValue, Literal(role)))
        node_ref = _property_shape(graph, correct_type, VOCAB.node)
        if len(allowed) == 1:
            graph.add((node_ref, SH["class"], allowed[0]))
        else:
            alternatives = [BNode() for _ in allowed]
            for alternative, type_ in zip(alternatives, allowed):
                graph.add((alternative, SH["class"], type_))
            members = BNode()
            Collection(graph, members, alternatives)
            graph.add((node_ref, SH["or"], members))
        members = BNode()
        Collection(graph, members, [has_other_role, correct_type])
        graph.add((participant, SH["or"], members))


def _hyperedge_shapes(graph, ir, edge):
    node = _node_shape(graph, iri(ir, edge.type_id))
    for property_, minimum in ((VOCAB.participant, 1), (VOCAB.definition, 1), (VOCAB.source, 1)):
        graph.add((_property_shape(graph, node, property_), SH.minCount, Literal(minimum)))
    participant = BNode()
    graph.add((_property_shape(graph, node, VOCAB.participant), SH.node, participant))
    for property_ in (VOCAB.role, VOCAB.node):
        shape = _property_shape(graph, participant, property_)
        graph.add((shape, SH.minCount, Literal(1)))
        graph.add((shape, SH.maxCount, Literal(1)))
    values = BNode()
    Collection(graph, values, [Literal(role.role_id) for role in edge.role_definitions])
    graph.add((_property_shape(graph, participant, VOCAB.role), SH["in"], values))
    graph.add((_property_shape(graph, participant, VOCAB.node), SH.nodeKind, SH.IRI))
    for role in edge.role_definitions:
        if edge.verification_status == role.verification_status == "confirmed":
            _qualified_role(graph, node, role.role_id,
                            min_count=role.min_participants if isinstance(role.min_participants, int) else None,
                            max_count=role.max_participants if isinstance(role.max_participants, int) else None,
                            allowed=[iri(ir, ref) for ref in role.allowed_concept_types] if isinstance(role.allowed_concept_types, list) else None)
    constraint = BNode()
    graph.add((node, SH.sparql, constraint))
    graph.add((constraint, SH.message, Literal("超边参数的角色或具体参与节点归属不成立")))
    graph.add((constraint, SH.select, Literal("""
        PREFIX v: <urn:industrial-ontology:vocab:>
        SELECT $this WHERE {
          $this v:parameter ?parameter .
          { ?parameter v:ownerNode ?node .
            FILTER NOT EXISTS {
              ?parameter v:ownerRole ?role . $this v:participant ?part .
              ?part v:role ?role ; v:node ?node .
            }
          } UNION {
            ?parameter v:ownerRole ?role .
            FILTER NOT EXISTS { $this v:participant ?part . ?part v:role ?role . }
          } UNION {
            ?parameter v:ownerRole ?role .
            FILTER NOT EXISTS { ?parameter v:ownerNode ?node . }
            $this v:participant ?a, ?b .
            ?a v:role ?role . ?b v:role ?role . FILTER (?a != ?b)
          }
        }
    """)))


def _owl(ir):
    graph = Graph()
    graph.bind("owl", OWL)
    graph.bind("industrial", VOCAB)
    ontology = URIRef(ir.namespace.rstrip("#/:"))
    graph.add((ontology, RDF.type, OWL.Ontology))
    graph.add((ontology, OWL.versionInfo, Literal(ir.version)))
    graph.add((ontology, RDFS.label, Literal(ir.ontology_name, lang="zh")))
    for predicate in (VOCAB.source, VOCAB.elementType, VOCAB.reviewStatus, SKOS.altLabel):
        graph.add((predicate, RDF.type, OWL.AnnotationProperty))
    graph.add((ontology, VOCAB.reviewStatus, Literal(ir.review_status.value)))
    entity_ids = {item.concept_id for item in ir.entities if not item.deferred_by_catalog}
    entity_children = {axiom.subject for axiom in ir.axioms
                       if axiom.kind == "subclass" and axiom.review_status == "confirmed"
                       and axiom.subject in entity_ids and axiom.object in entity_ids}
    if entity_ids:
        graph.add((VOCAB.Entity, RDF.type, OWL.Class))
        graph.add((VOCAB.Entity, RDFS.label, Literal("实体", lang="zh")))
        for ref in entity_ids - entity_children:
            graph.add((iri(ir, ref), RDFS.subClassOf, VOCAB.Entity))
    for item in ir.all_concepts():
        # Keep unmapped proposals in IR for review.
        if item.deferred_by_catalog:
            continue
        node = iri(ir, item.concept_id)
        graph.add((node, RDF.type, OWL.Class))
        graph.add((node, RDFS.label, Literal(item.name)))
        graph.add((node, VOCAB.elementType, Literal(item.element_type.value)))
        graph.add((node, VOCAB.reviewStatus, Literal(item.review_status.value)))
        if definition := item.type_definition():
            graph.add((node, RDFS.comment, Literal(definition)))
        for alias in item.aliases:
            graph.add((node, SKOS.altLabel, Literal(alias)))
        for source in item.evidence:
            graph.add((node, VOCAB.source, Literal(source.evidence_id)))
        if item.element_type in {"Relation", "Attribute"}:
            prop = _property(ir, item.concept_id)
            graph.add((prop, RDF.type, OWL.ObjectProperty if item.element_type == "Relation" else OWL.DatatypeProperty))
            graph.add((prop, RDFS.label, Literal(item.name)))
    for item in ir.hyperedge_types:
        node = iri(ir, item.type_id)
        graph.add((node, RDF.type, OWL.Class))
        graph.add((node, RDFS.subClassOf, VOCAB.Hyperedge))
        graph.add((node, RDFS.label, Literal(item.name)))
        graph.add((node, RDFS.comment, Literal(item.definition)))
    graph.add((VOCAB.Hyperedge, RDF.type, OWL.Class))
    predicates = {"subclass": RDFS.subClassOf, "equivalent": OWL.equivalentClass, "disjoint": OWL.disjointWith,
                  "inverse": OWL.inverseOf, "domain": RDFS.domain, "range": RDFS.range}
    for axiom in ir.axioms:
        if axiom.review_status != "confirmed":
            continue
        property_axiom = axiom.kind in {"inverse", "domain", "range", "symmetric", "transitive"}
        subject = _property(ir, axiom.subject) if property_axiom else iri(ir, axiom.subject)
        if axiom.kind in {"symmetric", "transitive"}:
            graph.add((subject, RDF.type, OWL.SymmetricProperty if axiom.kind == "symmetric" else OWL.TransitiveProperty))
        else:
            target = _property(ir, axiom.object) if axiom.kind == "inverse" else iri(ir, axiom.object)
            graph.add((subject, predicates[axiom.kind], target))
    return graph


def _shape_for_constraint(graph, ir, constraint, property_iris):
    detail = constraint.detail
    node = _node_shape(graph, iri(ir, constraint.target_ref))
    severity = {"violation": SH.Violation, "warning": SH.Warning, "info": SH.Info}[constraint.severity]
    if detail.kind.startswith("role_"):
        _qualified_role(graph, node, constraint.target_path,
                        min_count=detail.count if detail.kind == "role_min_count" else None,
                        max_count=detail.count if detail.kind == "role_max_count" else None,
                        allowed=[iri(ir, detail.concept_ref)] if detail.kind == "role_allowed_type" else None,
                        severity=severity)
        return
    if detail.kind == "domain":
        no_values, has_type, qualified, members = BNode(), BNode(), BNode(), BNode()
        graph.add((_property_shape(graph, no_values, _path(ir, constraint.target_path, property_iris)), SH.maxCount, Literal(0)))
        graph.add((has_type, SH["class"], iri(ir, detail.concept_ref)))
        Collection(graph, members, [no_values, has_type])
        graph.add((qualified, SH["or"], members))
        graph.add((qualified, SH.severity, severity))
        graph.add((node, SH.node, qualified))
        return
    prop = _property_shape(graph, node, _path(ir, constraint.target_path, property_iris))
    graph.add((prop, SH.severity, severity))
    if detail.kind == "required":
        graph.add((prop, SH.minCount, Literal(1)))
    elif detail.kind in {"min_count", "max_count"}:
        graph.add((prop, SH.minCount if detail.kind == "min_count" else SH.maxCount, Literal(detail.count)))
    elif detail.kind == "datatype":
        datatype = XSD[detail.value] if detail.value in XSD_TYPES else _path(ir, detail.value)
        graph.add((prop, SH.datatype, datatype))
    elif detail.kind == "unit":
        values = BNode()
        Collection(graph, values, [Literal(detail.value)])
        graph.add((prop, SH["in"], values))
    elif detail.kind in {"class", "range_class"}:
        graph.add((prop, SH["class"], iri(ir, detail.concept_ref)))
    elif detail.kind == "enum":
        values = BNode()
        Collection(graph, values, [Literal(value) for value in detail.values])
        graph.add((prop, SH["in"], values))
    elif detail.kind == "numeric_range":
        if detail.minimum is not None:
            graph.add((prop, SH.minInclusive, Literal(detail.minimum)))
        if detail.maximum is not None:
            graph.add((prop, SH.maxInclusive, Literal(detail.maximum)))


def _record_shapes(shapes, ontology):
    spec = SpecificationLoader().load_seven_elements()
    for kind, entry in spec.elements.items():
        # These are explicit information records, separate from professional domain classes.
        record = RECORD[kind.value]
        ontology.add((record, RDF.type, OWL.Class))
        node = _node_shape(shapes, record)
        for field, definition in entry.fields.items():
            if definition.level == "M" and field != "definition":
                prop = _property_shape(shapes, node, VOCAB[field])
                shapes.add((prop, SH.minCount, Literal(1)))


def conditional_expression(ir, target, condition, property_iris=None):
    """Compile a supported expression to pairs of true/false SPARQL tests.

    A missing value satisfies neither side, preserving unknown under NOT.
    """
    if condition == "TRUE":
        return "true", "false"
    if isinstance(condition, ConditionGroup):
        children = [conditional_expression(ir, target, item, property_iris) for item in condition.conditions]
        if any(item is None for item in children):
            return None
        if condition.operator == "NOT":
            true, false = children[0]
            return false, true
        conjunction = condition.operator == "AND"
        return tuple("(" + separator.join(item[i] for item in children) + ")" for i, separator in
                     enumerate((" && ", " || ") if conjunction else (" || ", " && ")))
    if (not isinstance(condition, Condition) or condition.object.root != target
            or not isinstance(condition.value, Value) or condition.value.unit is not None):
        return None
    value = condition.value.value
    operator = OPERATORS.get(condition.operator.upper())
    if operator is None or not isinstance(value, (str, int, float, bool)):
        return None
    literal = Literal(value).n3()
    try:
        predicate = _path(ir, condition.property, property_iris).n3()
    except ValueError:
        return None
    return tuple(f"EXISTS {{ $this {predicate} ?observed . FILTER ({prefix}(?observed {operator} {literal})) }}"
                 for prefix in ("", "!"))


def _conditional_shape(graph, ir, item, property_iris):
    detail = item.detail
    condition = conditional_expression(ir, item.target_ref, detail.condition, property_iris)
    if detail.required_path is None or condition is None:
        return False
    try:
        required = _path(ir, detail.required_path, property_iris).n3()
    except ValueError:
        return False
    node, test = BNode(), BNode()
    graph.add((node, RDF.type, SH.NodeShape))
    graph.add((node, SH.targetClass, iri(ir, item.target_ref)))
    graph.add((node, SH.severity, {"violation": SH.Violation, "warning": SH.Warning, "info": SH.Info}[item.severity]))
    graph.add((node, SH.sparql, test))
    graph.add((test, SH.message, Literal(detail.requirement)))
    graph.add((test, SH.select, Literal(
        f"SELECT $this WHERE {{ FILTER ({condition[0]}) FILTER NOT EXISTS {{ $this {required} ?present }} }}"
    )))
    return True


def compile_ontology(ir: OntologyIR) -> CompiledOntology:
    issues = validate_ir(ir)
    if any(item.severity == "error" for item in issues):
        raise ValueError("IR 校验失败: " + "；".join(item.message for item in issues if item.severity == "error"))
    modeled = rewrite_reviewed_types(_owl(ir), require_all_reviewed=False)
    ontology = modeled.graph
    shapes = Graph()
    shapes.bind("sh", SH)
    _record_shapes(shapes, ontology)
    for edge in ir.hyperedge_types:
        _hyperedge_shapes(shapes, ir, edge)
    omitted = []
    compiled = []
    for constraint in ir.constraints:
        if not constraint.enforceable:
            omitted.append(constraint.constraint_id)
            continue
        if constraint.detail.kind == "conditional":
            if not _conditional_shape(shapes, ir, constraint, modeled.legacy_property_iris):
                omitted.append(constraint.constraint_id)
                continue
        else:
            _shape_for_constraint(shapes, ir, constraint, modeled.legacy_property_iris)
        compiled.append(constraint.constraint_id)
    rule_rows = [item.model_dump(mode="json") for item in ir.business_rules]
    return CompiledOntology(ontology=ontology, shapes=shapes, rules=rule_rows,
                            report={"ontology_triples": len(ontology), "shape_triples": len(shapes),
                                    "compiled_constraints": compiled, "deferred_constraints": omitted,
                                    "deferred_concepts": [item.concept_id for item in ir.all_concepts()
                                                          if item.deferred_by_catalog],
                                    "legacy_property_iris": {str(old): str(new) for old, new in
                                                             sorted(modeled.legacy_property_iris.items())},
                                    "deferred_axioms": [item.axiom_id for item in ir.axioms if item.review_status != "confirmed"],
                                    "business_rules": len(rule_rows)})


def write_compilation(ir, result, path):
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    result.ontology.serialize(destination=directory / "ontology.ttl", format="turtle")
    result.shapes.serialize(destination=directory / "shapes.ttl", format="turtle")
    export_ir = ir.model_copy(deep=True)
    for concept in export_ir.all_concepts():
        concept.definition = concept.type_definition()
    json_values = {
        "ontology_ir.json": export_ir.model_dump(mode="json"), "rules.json": result.rules,
        "terminology_mappings.json": [item.model_dump(mode="json") for item in ir.terminology_mappings],
        "concept_links.json": [item.model_dump(mode="json") for item in ir.concept_links],
        "concepts.json": [item.model_dump(mode="json") for item in export_ir.all_concepts()],
        "hyperedge_types.json": [item.model_dump(mode="json") for item in ir.hyperedge_types],
        "evidence.json": [item.model_dump(mode="json") for item in ir.evidence], "compile_report.json": result.report,
    }
    for name, value in json_values.items():
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
