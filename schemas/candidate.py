"""Concept-level candidates and evidence-backed semantic statements."""

from typing import Annotated, Generic, Literal, Self, TypeVar

from pydantic import Field, model_validator

from schemas.common import AssertionKind, ConditionExpression, DataModel, Identifier, KnowledgeReference, SevenElement, Unknown, Value

Derivation = Literal["explicit", "inferred"]
ReviewStatus = Literal["pending", "missing", "conflict"]
T = TypeVar("T")


class EvidenceQuote(DataModel):
    document_id: Identifier
    block_id: Identifier
    evidence_id: Identifier
    quote: Identifier


CandidateEvidence = Annotated[list[EvidenceQuote], Field(min_length=1)]


class SourceTerm(DataModel):
    term: Identifier
    evidence: CandidateEvidence

    @model_validator(mode="after")
    def term_appears_in_quote(self) -> Self:
        if not any(self.term in proof.quote for proof in self.evidence):
            raise ValueError("source term must occur verbatim in its evidence quote")
        return self


class Claim(DataModel, Generic[T]):
    value: T | Unknown
    derivation_type: Derivation | None = None
    assertion_kind: AssertionKind | Unknown
    evidence: list[EvidenceQuote] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_support(self) -> Self:
        if not isinstance(self.value, Unknown) and (not self.evidence or self.derivation_type is None):
            raise ValueError("known claims require derivation_type and evidence")
        return self


class ObservedExample(DataModel):
    kind: Literal["individual", "value", "illustration"]
    description: Identifier
    evidence: CandidateEvidence
    value: Value | None = None
    assertion_kind: AssertionKind


class EntityCandidateDetails(DataModel):
    kind: Literal["Entity"]
    parent_concepts: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    object_type: Claim[Identifier] | None = None
    business_scope: Claim[Identifier] | None = None
    representative_objects: list[ObservedExample] = Field(default_factory=list)


class AttributeCandidateDetails(DataModel):
    kind: Literal["Attribute"]
    owner_types: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    datatype: Claim[Identifier] | None = None
    units: list[Claim[Identifier]] = Field(default_factory=list)
    value_semantics: list[Claim[Identifier]] = Field(default_factory=list)
    conditions: list[Claim[ConditionExpression]] = Field(default_factory=list)
    representative_values: list[ObservedExample] = Field(default_factory=list)


class RelationCandidateDetails(DataModel):
    kind: Literal["Relation"]
    relation_semantics: Claim[Identifier] | None = None
    source_concepts: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    target_concepts: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    direction: Claim[Identifier] | None = None
    conditions: list[Claim[ConditionExpression]] = Field(default_factory=list)


class StateTransition(DataModel):
    from_state: Identifier | Unknown
    to_state: Identifier | Unknown
    triggers: list[Claim[ConditionExpression]] = Field(default_factory=list)


class StateCandidateDetails(DataModel):
    kind: Literal["State"]
    dimension: Claim[Identifier] | None = None
    owner_types: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    state_values: list[Claim[Identifier]] = Field(default_factory=list)
    transitions: list[Claim[StateTransition]] = Field(default_factory=list)


class CandidateParticipation(DataModel):
    role: Identifier
    concept_ref: KnowledgeReference


class EventCandidateDetails(DataModel):
    kind: Literal["Event"]
    event_type: Claim[Identifier] | None = None
    participants: list[Claim[CandidateParticipation]] = Field(default_factory=list)
    triggers: list[Claim[ConditionExpression]] = Field(default_factory=list)
    possible_impacts: list[Claim[Identifier]] = Field(default_factory=list)
    occurrence_semantics: Claim[Literal["observed", "hypothetical", "predicted", "type_definition", "planned"]] | None = None


class CandidateParameterDescription(DataModel):
    name: Identifier
    attribute_ref: KnowledgeReference | None = None
    observed_value: Value | None = None


class ActionCandidateDetails(DataModel):
    kind: Literal["Action"]
    action_type: Claim[Identifier] | None = None
    executor_types: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    target_types: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    operation: Claim[Identifier] | None = None
    methods: list[Claim[Identifier]] = Field(default_factory=list)
    parameters: list[Claim[CandidateParameterDescription]] = Field(default_factory=list)
    preconditions: list[Claim[ConditionExpression]] = Field(default_factory=list)
    expected_results: list[Claim[Identifier]] = Field(default_factory=list)


class RuleCandidateDetails(DataModel):
    kind: Literal["Rule"]
    rule_type: Claim[Identifier] | None = None
    applies_to: list[Claim[KnowledgeReference]] = Field(default_factory=list)
    business_scope: Claim[Identifier] | None = None
    conditions: list[Claim[ConditionExpression]] = Field(default_factory=list)
    conclusion_or_requirement: Claim[Identifier] | None = None
    constraint_nature: Claim[Literal["mandatory", "recommended", "permitted", "prohibited", "inference"]] | None = None
    exceptions: list[Claim[ConditionExpression]] = Field(default_factory=list)


CandidateDetails = Annotated[
    EntityCandidateDetails | AttributeCandidateDetails | RelationCandidateDetails | StateCandidateDetails
    | EventCandidateDetails | ActionCandidateDetails | RuleCandidateDetails,
    Field(discriminator="kind"),
]


class CandidateProvenance(DataModel):
    evidence: CandidateEvidence
    derivation_type: Derivation
    review_status: ReviewStatus = "pending"
    uncertainties: list[Identifier] = Field(default_factory=list)


class OntologyCandidate(CandidateProvenance):
    candidate_id: Identifier
    element_type: SevenElement
    name: Identifier
    definition: Identifier | Unknown
    aliases: list[Claim[Identifier]] = Field(default_factory=list)
    entity_catalog_id: Identifier | None = None
    type_catalog_id: Identifier | None = None
    source_terms: list[SourceTerm] = Field(default_factory=list)
    semantic_details: CandidateDetails
    examples: list[ObservedExample] = Field(default_factory=list)
    identification_basis: Identifier

    @model_validator(mode="after")
    def match_element(self) -> Self:
        if self.element_type.value != self.semantic_details.kind:
            raise ValueError("element_type must match semantic_details.kind")
        return self


LinkType = Literal[
    "subclass_of", "synonym_of", "attribute_owner", "relation_source", "relation_target",
    "state_owner", "event_participant", "action_executor", "action_target", "rule_applies_to",
    "rule_condition", "rule_conclusion",
]


class CandidateSemanticLink(CandidateProvenance):
    source_ref: KnowledgeReference
    link_type: LinkType
    target_ref: KnowledgeReference
    role: Identifier | None = None
