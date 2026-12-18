"""Chunk results and persisted identification report."""

from typing import Literal

from pydantic import Field

from schemas.candidate import CandidateEvidence, CandidateSemanticLink, OntologyCandidate
from schemas.common import DataModel, Identifier, KnowledgeReference
from schemas.document import TokenUsage
from schemas.hyperedge_candidate import HyperedgeCandidate, ReuseCandidate


class UnresolvedReference(DataModel):
    original_name: Identifier
    expected_role: Identifier
    source_ref: KnowledgeReference | None = None
    reason: Identifier
    evidence: CandidateEvidence


class IdentificationResult(DataModel):
    chunk_id: Identifier
    ontology_candidates: list[OntologyCandidate]
    semantic_links: list[CandidateSemanticLink]
    hyperedge_candidates: list[HyperedgeCandidate]
    unresolved_references: list[UnresolvedReference]
    uncertainties: list[Identifier]
    reuse_candidates: list[ReuseCandidate] = Field(default_factory=list)


RESULT_ITEM_SECTIONS = ("ontology_candidates", "semantic_links", "hyperedge_candidates",
                        "unresolved_references", "reuse_candidates", "uncertainties")


class ModelAttempt(DataModel):
    raw_output: str | None = None
    usage: TokenUsage | None = None
    error: str | None = None
    phase: Literal["entities", "properties_and_relations", "other_elements"] | None = None


class ChunkOutcome(DataModel):
    chunk_id: Identifier
    status: Literal["completed", "failed", "skipped_oversize", "partial"]
    result: IdentificationResult | None = None
    id_mapping: dict[str, str] = Field(default_factory=dict)
    attempts: list[ModelAttempt] = Field(default_factory=list)
    error: str | None = None


class IdentificationReport(DataModel):
    document_id: Identifier
    status: Literal["completed", "partial", "no_chunks"]
    total_chunks: int
    completed_chunk_ids: list[str]
    partial_chunk_ids: list[str] = Field(default_factory=list)
    failures: dict[str, str]
    skipped_chunk_ids: list[str]
    upstream_parse_status: Literal["parsed", "partial", "unparsed"]
    upstream_unavailable_blocks: dict[str, str]
    upstream_uncovered_block_ids: list[str]
    model: Identifier
    mode: Literal["mock", "api"]
    usage: TokenUsage | None
    entity_catalog_model_calls: int = 0
    entity_catalog_usage: TokenUsage | None = None
    model_attempt_count: int
    attempts_with_token_usage: int
    ontology_candidate_count: int
    semantic_link_count: int
    hyperedge_candidate_count: int
    unresolved_reference_count: int
