"""Apply the seven-element OWL mapping to reviewed RDF resources."""

from dataclasses import dataclass

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef
from rdflib.namespace import OWL, XSD

from schemas.common import SevenElement

VOCAB = Namespace("urn:industrial-ontology:vocab:")
PROPERTY_TYPES = {SevenElement.ATTRIBUTE: OWL.DatatypeProperty, SevenElement.RELATION: OWL.ObjectProperty}
DECLARATION_TYPES = {OWL.Class, RDFS.Class, OWL.AnnotationProperty, *PROPERTY_TYPES.values()}
PROPERTY_AXIOMS = {RDFS.subClassOf: RDFS.subPropertyOf, OWL.equivalentClass: OWL.equivalentProperty,
                   OWL.disjointWith: OWL.propertyDisjointWith}
CLASS_POSITIONS = {RDF.type, RDFS.domain, RDFS.range, OWL.onClass, OWL.complementOf,
                   OWL.someValuesFrom, OWL.allValuesFrom}


@dataclass(frozen=True)
class ModelingResult:
    graph: Graph
    confirmed_types: dict[URIRef, URIRef]
    legacy_property_iris: dict[URIRef, URIRef]


def _legacy_property(node: URIRef) -> URIRef:
    value = str(node)
    # Project IDs are escaped local names after one of these namespace separators.
    separator = max(value.rfind("#"), value.rfind("/"), value.rfind(":"))
    return URIRef(value[:separator + 1] + "property/" + value[separator + 1:])


def rewrite_reviewed_types(graph: Graph, *, require_all_reviewed: bool = True) -> ModelingResult:
    """Keep candidate IRIs and migrate the project's old property aliases."""
    elements = {}
    for node in set(graph.subjects(VOCAB.elementType)):
        labels = set(graph.objects(node, VOCAB.elementType))
        if not isinstance(node, URIRef) or len(labels) != 1 or not isinstance(next(iter(labels)), Literal):
            raise ValueError(f"候选必须有唯一的 IRI 和七要素类型：{node}")
        name = str(next(iter(labels)))
        try:
            elements[node] = SevenElement(name)
        except ValueError:
            raise ValueError(f"未知七要素类型 {name!r}：{node}") from None
    if require_all_reviewed and not elements:
        raise ValueError("未找到带 industrial:elementType 的七要素候选")
    confirmed = {}
    for node, kind in elements.items():
        statuses = set(graph.objects(node, VOCAB.reviewStatus))
        if statuses in ({Literal("confirmed")}, {Literal("confirmed", datatype=XSD.string)}):
            confirmed[node] = PROPERTY_TYPES.get(kind, OWL.Class)
    if require_all_reviewed and elements.keys() - confirmed.keys():
        pending = sorted(elements.keys() - confirmed.keys(), key=str)
        raise ValueError(f"还有 {len(pending)} 个候选未明确审核通过：" + "、".join(map(str, pending[:3])))

    promoted = {node: kind for node, kind in confirmed.items() if kind != OWL.Class}
    aliases = {}
    for node, kind in confirmed.items():
        allowed = {kind, OWL.Class, RDFS.Class}
        if set(graph.objects(node, RDF.type)) & (DECLARATION_TYPES - allowed):
            raise ValueError(f"候选已声明为不兼容的 OWL 类型：{node}")
        if node in promoted:
            alias = _legacy_property(node)
            if alias in elements:
                raise ValueError(f"旧属性 IRI 与另一候选的 IRI 冲突：{alias}")
            if set(graph.objects(alias, RDF.type)) & (DECLARATION_TYPES - {kind}):
                raise ValueError(f"旧属性 IRI 的类型与审核结果不符：{alias}")
            aliases[alias] = node

    for predicate in (OWL.intersectionOf, OWL.unionOf, OWL.disjointUnionOf, OWL.members):
        for node, head in graph.subject_objects(predicate):
            if predicate == OWL.members and (node, RDF.type, OWL.AllDisjointClasses) not in graph:
                continue
            if node in promoted or any(value in promoted for value in graph.items(head)):
                raise ValueError(f"已审核属性被用于 OWL 类表达式：{node}")

    result = Graph()
    for prefix, namespace in graph.namespaces():
        result.bind(prefix, namespace)
    for subject, predicate, object_ in graph:
        s, p, o = (aliases.get(term, term) for term in (subject, predicate, object_))
        if p == RDF.type and s in confirmed and o in DECLARATION_TYPES:
            continue  # Re-emit only the declaration dictated by elementType.
        if p in PROPERTY_AXIOMS and (s in promoted or o in promoted):
            left = promoted.get(s)
            if left is None or left != promoted.get(o):
                raise ValueError(f"类公理关联了属性和不兼容或待审的端点：{s} {p} {o}")
            p = PROPERTY_AXIOMS[p]
        if (o in promoted and p in CLASS_POSITIONS) or (s in promoted and p == OWL.complementOf):
            raise ValueError(f"已审核属性被用作类：{s} {p} {o}")
        result.add((s, p, o))
    for node, kind in confirmed.items():
        result.add((node, RDF.type, kind))
    return ModelingResult(result, confirmed, aliases)
