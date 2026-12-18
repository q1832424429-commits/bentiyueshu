"""Namespace temporary IDs and project completed results without merging concepts."""

from uuid import NAMESPACE_URL, uuid5

from schemas.common import KnowledgeReference
from schemas.identification_result import ChunkOutcome, IdentificationResult

from identification.evidence_validator import walk_models


def namespace_result(result: IdentificationResult) -> tuple[IdentificationResult, dict[str, str]]:
    result = result.model_copy(deep=True)
    items = [*result.ontology_candidates, *result.hyperedge_candidates]
    mapping = {
        item.candidate_id: "candidate-" + uuid5(NAMESPACE_URL, f"{result.chunk_id}\0{item.candidate_id}").hex
        for item in items
    }
    for item in items:
        item.candidate_id = mapping[item.candidate_id]
    for ref in walk_models(result):
        if isinstance(ref, KnowledgeReference):
            ref.root = mapping[ref.root]
    return result, mapping


def candidate_pool(outcomes: list[ChunkOutcome]) -> dict:
    return {
        name: [
            {"chunk_id": outcome.chunk_id, **item.model_dump(mode="json")}
            for outcome in outcomes if outcome.result is not None
            for item in getattr(outcome.result, name)
        ]
        for name in ("ontology_candidates", "semantic_links", "hyperedge_candidates", "unresolved_references")
    }
