"""Typed contracts for the fourth stage and its downstream consumers."""

from typing import Literal

from pydantic import Field

from schemas.candidate import CandidateSemanticLink, EvidenceQuote, OntologyCandidate
from schemas.common import DataModel, Identifier, KnowledgeReference, SevenElement
from schemas.concept_links import ConceptLink
from schemas.document import TokenUsage
from schemas.hyperedge_candidate import HyperedgeCandidate, ReuseCandidate
from schemas.identification_result import UnresolvedReference

Judgment = Literal["equivalent", "subclass_of", "superclass_of", "related", "different", "uncertain"]


class PairDecision(DataModel):
    judgment: Judgment
    reason: Identifier


class PairRecord(PairDecision):
    left_id: Identifier
    right_id: Identifier
    evidence: list[EvidenceQuote]


class CanonicalConcept(DataModel):
    canonical_concept_id: Identifier
    element_type: SevenElement
    name: Identifier
    normalized_name: Identifier
    aliases: list[Identifier]
    original_candidate_ids: list[Identifier]
    members: list[OntologyCandidate]
    evidence: list[EvidenceQuote]
    review_status: Literal["pending"] = "pending"


class ParentProposal(DataModel):
    child_refs: list[KnowledgeReference] = Field(min_length=2)
    name: Identifier
    definition: Identifier
    reason: Identifier


class ParentProposals(DataModel):
    proposals: list[ParentProposal]


class HierarchyEdge(DataModel):
    child: Identifier
    parent: Identifier
    evidence: list[EvidenceQuote]
    basis: Identifier
    review_status: Literal["pending"] = "pending"


class OrganizedHyperedge(DataModel):
    draft_type_id: Identifier
    candidate: HyperedgeCandidate
    # The candidate's observation and original candidate_id survive type grouping.


class ReferenceReview(DataModel):
    unresolved: UnresolvedReference
    possible_targets: list[Identifier]
    status: Literal["candidate", "ambiguous", "unresolved"]


class OrganizationIssue(DataModel):
    code: Identifier
    target_refs: list[Identifier]
    message: Identifier


class OrganizationReport(DataModel):
    document_id: Identifier
    source_status: Literal["completed", "partial", "no_chunks"]
    review_status: Literal["pending"] = "pending"
    recall_mode: Literal["lexical", "lexical_and_embedding"]
    embedding_modes: list[Literal["dense", "sparse"]] = Field(default_factory=list)
    model_mode: Literal["mock", "api", "unconfigured"]
    concepts: int
    hierarchy_edges: int
    hyperedges: int
    unresolved: int
    semantic_assessments: int
    entity_catalog_enabled: bool = False
    catalog_elements: list[SevenElement] = Field(default_factory=list)
    semantic_review_enabled: bool | None = None
    concept_links: int = 0
    semantic_model_calls: int = 0
    semantic_cache_hits: int = 0
    semantic_failed_pairs: int = 0
    semantic_usage: TokenUsage | None = None
    upstream_failures: dict[str, str]
    upstream_skipped: list[str]
    issues: list[OrganizationIssue]


class OrganizedOntology(DataModel):
    concepts: list[CanonicalConcept]
    candidate_mapping: dict[Identifier, Identifier]
    hierarchy: list[HierarchyEdge]
    semantic_links: list[CandidateSemanticLink]
    concept_links: list[ConceptLink] | None = None
    hyperedges: list[OrganizedHyperedge]
    references: list[ReferenceReview]
    reuse_candidates: list[ReuseCandidate]
    decisions: list[PairRecord]
    report: OrganizationReport
