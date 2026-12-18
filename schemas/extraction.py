"""Stage-specific response models for ontology candidate extraction."""

from typing import Annotated, Generic, Literal, TypeVar

from pydantic import Field, SkipValidation, ValidationInfo, field_validator, model_validator

from schemas.candidate import CandidateParameterDescription, CandidateParticipation, Derivation
from schemas.common import AssertionKind, DataModel, Identifier, Unknown, Value
from schemas.hyperedge_candidate import ConstructionBasis


class ChunkEvidence(DataModel):
    ref: Identifier = Field(description="当前块的证据编号")
    quote: Identifier = Field(description="该证据片段中逐字出现的原文")


RequiredEvidence = Annotated[list[ChunkEvidence], Field(min_length=1)]


T = TypeVar("T")


class Supported(DataModel, Generic[T]):
    value: T
    evidence: RequiredEvidence
    assertion_kind: AssertionKind | Unknown = Field(default_factory=lambda: Unknown(status="unknown"))
    derivation_type: Derivation = "inferred"

    @field_validator("assertion_kind", mode="before")
    @classmethod
    def normalize_unknown_assertion(cls, value):
        if isinstance(value, str) and value in {"unknown", "inference", "inferred"}:
            return {"status": "unknown"}
        return value


SupportedText = Supported[Identifier]


class SourceTermExtraction(DataModel):
    term: Identifier
    evidence: RequiredEvidence

    @model_validator(mode="after")
    def term_appears_in_quote(self):
        if not any(self.term in proof.quote for proof in self.evidence):
            raise ValueError("source term must occur verbatim in its evidence quote")
        return self


class ExtractedConcept(DataModel):
    candidate_id: Identifier
    name: Identifier
    definition: Identifier
    evidence: RequiredEvidence
    derivation_type: Derivation = "inferred"


class EntityExtraction(ExtractedConcept):
    catalog_id: Identifier | None = Field(default=None, description="文档实体大类目录 ID，无法匹配时留空")
    source_terms: list[SourceTermExtraction] = Field(default_factory=list, description="支持此类型的原文术语")
    parents: list[SupportedText] = Field(default_factory=list, description="值是本块实体候选 ID")


class AttributeExtraction(ExtractedConcept):
    source_terms: list[SourceTermExtraction] = Field(default_factory=list, description="支持此类型的原文术语")
    owners: list[SupportedText] = Field(default_factory=list, description="值是已接受的实体候选 ID")
    datatype: SupportedText | None = None
    units: list[SupportedText] = Field(default_factory=list)


class RelationExtraction(ExtractedConcept):
    source_terms: list[SourceTermExtraction] = Field(default_factory=list, description="支持此类型的原文谓词")
    sources: list[SupportedText] = Field(default_factory=list, description="值是关系起点候选 ID")
    targets: list[SupportedText] = Field(default_factory=list, description="值是关系终点候选 ID")


class UnresolvedExtraction(DataModel):
    original_name: Identifier
    expected_role: Identifier
    source_ref: Identifier | None = None
    reason: Identifier
    evidence: RequiredEvidence


class ExtractionResponse(DataModel):
    uncertainties: list[Identifier] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_against_chunk(self, info: ValidationInfo):
        validate = (info.context or {}).get("validate_pass")
        if validate is not None:
            validate(self)
        return self


class EntityResponse(ExtractionResponse):
    entities: list[EntityExtraction]
    unresolved_references: list[UnresolvedExtraction] = Field(default_factory=list)


class PropertyRelationResponse(ExtractionResponse):
    attributes: list[AttributeExtraction]
    relations: list[RelationExtraction]
    unresolved_references: list[UnresolvedExtraction] = Field(default_factory=list)


class StateExtractionDetails(DataModel):
    kind: Literal["State"]
    dimension: SupportedText | None = None
    owner_types: list[SupportedText] = Field(default_factory=list)
    state_values: list[SupportedText] = Field(default_factory=list)


class EventExtractionDetails(DataModel):
    kind: Literal["Event"]
    event_type: SupportedText | None = None
    participants: list[Supported[CandidateParticipation]] = Field(default_factory=list)
    triggers: list[SupportedText] = Field(default_factory=list)
    possible_impacts: list[SupportedText] = Field(default_factory=list)
    occurrence_semantics: Supported[Literal["observed", "hypothetical", "predicted", "type_definition", "planned"]] | None = None


class ActionExtractionDetails(DataModel):
    kind: Literal["Action"]
    action_type: SupportedText | None = None
    executor_types: list[SupportedText] = Field(default_factory=list)
    target_types: list[SupportedText] = Field(default_factory=list)
    operation: SupportedText | None = None
    methods: list[SupportedText] = Field(default_factory=list)
    parameters: list[Supported[CandidateParameterDescription]] = Field(default_factory=list)
    preconditions: list[SupportedText] = Field(default_factory=list)
    expected_results: list[SupportedText] = Field(default_factory=list)


class RuleExtractionDetails(DataModel):
    kind: Literal["Rule"]
    rule_type: SupportedText | None = None
    applies_to: list[SupportedText] = Field(default_factory=list)
    business_scope: SupportedText | None = None
    conditions: list[SupportedText] = Field(default_factory=list)
    conclusion_or_requirement: SupportedText | None = None
    constraint_nature: Supported[Literal["mandatory", "recommended", "permitted", "prohibited", "inference"]] | None = None
    exceptions: list[SupportedText] = Field(default_factory=list)


class OtherCandidate(ExtractedConcept):
    semantic_details: Annotated[StateExtractionDetails | EventExtractionDetails | ActionExtractionDetails |
                                RuleExtractionDetails, Field(discriminator="kind")]


class RoleExtraction(DataModel):
    participant_id: Identifier
    role_name: Identifier
    role_semantics: Identifier
    concept_ref: Identifier
    evidence: RequiredEvidence
    derivation_type: Derivation = "inferred"


class ParameterExtraction(DataModel):
    name: Identifier
    attribute_ref: Identifier | None = None
    owner_role: Identifier | None = None
    owner_participant_id: Identifier | None = None
    observed_value: Value | None = None
    evidence: RequiredEvidence
    derivation_type: Derivation = "inferred"


class HyperedgeExtraction(ExtractedConcept):
    participant_candidates: Annotated[list[RoleExtraction], Field(min_length=2)]
    parameter_candidates: list[ParameterExtraction] = Field(default_factory=list)
    condition_candidates: list[SupportedText] = Field(default_factory=list)
    construction_basis: ConstructionBasis


class ReuseExtraction(DataModel):
    concept_ref: Identifier
    reason: Identifier
    evidence: RequiredEvidence
    derivation_type: Derivation = "inferred"


class LightweightOtherCandidate(DataModel):
    element_type: Literal["State", "Event", "Action", "Rule"]
    name: Identifier
    definition: Identifier
    evidence: RequiredEvidence


class OtherElementsResponse(ExtractionResponse):
    # Skip row validation here: one malformed candidate must not discard its siblings.
    # The stage validates every row against its own model and the source document.
    ontology_candidates: list[SkipValidation[LightweightOtherCandidate]] = Field(default_factory=list)
    hyperedge_candidates: list[SkipValidation[dict]] = Field(default_factory=list)
    unresolved_references: list[SkipValidation[dict]] = Field(default_factory=list)
    reuse_candidates: list[SkipValidation[dict]] = Field(default_factory=list)


class OtherElementsRepair(DataModel):
    section: Literal["ontology_candidates", "hyperedge_candidates", "unresolved_references", "reuse_candidates"]
    index: int = Field(ge=0)
    item: dict | None = None
    reason: Identifier | None = None


class OtherElementsRepairResponse(DataModel):
    repairs: list[OtherElementsRepair]
