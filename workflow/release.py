"""Prepare an approved Turtle ontology for release without modifying the draft."""

from pathlib import Path

from rdflib import Graph
from rdflib.exceptions import ParserError
from rdflib.namespace import OWL

from compiler.modeling import rewrite_reviewed_types
from validation.pipeline import validate_owl


def prepare_turtle_release(source: str | Path, output: str | Path, *, robot_executable: str | None = None) -> dict:
    path = Path(source)
    with path.open("rb") as stream:
        try:
            graph = Graph().parse(file=stream, publicID=path.resolve().as_uri(), format="turtle")
        except (ParserError, SyntaxError) as error:
            raise ValueError(f"候选 Turtle 解析失败：{error}") from None
    modeled = rewrite_reviewed_types(graph)
    checks = validate_owl(modeled.graph, robot_executable)
    if robot_executable and any(check.status != "passed" for check in checks):
        raise ValueError("OWL 验证未通过：" + "；".join(check.details for check in checks if check.status != "passed"))
    data = modeled.graph.serialize(format="turtle", encoding="utf-8")
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(data)
    return {
        "output": str(target.resolve()), "reviewed_concepts": len(modeled.confirmed_types),
        "datatype_properties": sum(kind == OWL.DatatypeProperty for kind in modeled.confirmed_types.values()),
        "object_properties": sum(kind == OWL.ObjectProperty for kind in modeled.confirmed_types.values()),
        "owl_checks": [check.model_dump(mode="json") for check in checks],
    }
