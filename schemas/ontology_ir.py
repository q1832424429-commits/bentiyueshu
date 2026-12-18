"""The typed source of truth used by all ontology compilers."""

import re
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from schemas.candidate import CandidateDetails, CandidateEvidence, Derivation, EvidenceQuote
from schemas.common import ConditionExpression, DataModel, Identifier, KnowledgeRegistry, NonNegativeInteger, SevenElement, ValueContent, VerificationStatus
from schemas.concept_links import ConceptLink
from schemas.document import DomainProfile
from schemas.hyperedge import HyperedgeType
from schemas.organization import ReferenceReview


_EXAMPLE_CLAUSE = re.compile(
    r"^(?:本次|此次|该次|本轮|本例|给定证据中|证据中|原文示例中)"
    r"|^(?:in (?:this|the current) (?:measurement|observation|sample|test)|the recorded value in this (?:test|sample))\b",
    re.IGNORECASE,
)
_EXAMPLE_ASIDE = re.compile(r"[（(]\s*(?:给定证据中|证据中|原文示例中)[^（）()]*[）)]")


class ConceptDefinition(DataModel):
    concept_id: Identifier
    name: Identifier
    definition: Identifier | None
    element_type: SevenElement
    aliases: list[Identifier]
    parent_concepts: list[Identifier]
    domain_scope: Identifier
    evidence: CandidateEvidence
    derivation_status: Derivation
    review_status: VerificationStatus
    version: Identifier
    details: list[CandidateDetails]
    definition_basis: Identifier | None = None
    entity_catalog_status: Literal["catalog", "unmapped"] | None = None
    type_catalog_status: Literal["catalog", "unmapped"] | None = None

    @property
    def deferred_by_catalog(self) -> bool:
        return "unmapped" in {self.entity_catalog_status, self.type_catalog_status}

    @model_validator(mode="after")
    def check_details(self) -> Self:
        if any(item.kind != self.element_type.value for item in self.details):
            raise ValueError("concept definition mixes seven elements")
        return self

    def type_definition(self) -> str | None:
        """Keep reusable definition clauses and leave marked examples to the evidence."""
        if self.definition is None:
            return None
        definition = _EXAMPLE_ASIDE.sub("", self.definition)
        parts = re.split(r"([。；;\n]|(?<=[!?])\s+|(?<=\.)\s+)", definition)
        clauses = [
            text + separator
            for text, separator in zip(parts[::2], [*parts[1::2], ""])
            if text.strip() and not _EXAMPLE_CLAUSE.match(text.strip())
        ]
        return "".join(clauses).strip(" ；;\n") or None


class CountConstraint(DataModel):
    kind: Literal["min_count", "max_count", "role_min_count", "role_max_count"]
    count: NonNegativeInteger


class ReferenceConstraint(DataModel):
    kind: Literal["class", "domain", "range_class", "role_allowed_type"]
    concept_ref: Identifier


class DatatypeConstraint(DataModel):
    kind: Literal["datatype", "unit"]
    value: Identifier


class RequiredConstraint(DataModel):
    kind: Literal["required"]


class EnumerationConstraint(DataModel):
    kind: Literal["enum"]
    values: Annotated[list[str | int | float | bool], Field(min_length=1)]


class RangeConstraint(DataModel):
    kind: Literal["numeric_range"]
    minimum: int | float | None = None
    maximum: int | float | None = None

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if self.minimum is None and self.maximum is None:
            raise ValueError("numeric range requires a bound")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("numeric range bounds are reversed")
        return self


class ConditionalConstraint(DataModel):
    kind: Literal["conditional"]
    condition: ConditionExpression
    requirement: Identifier
    required_path: Identifier | None = None


ConstraintDetail = Annotated[
    CountConstraint | ReferenceConstraint | DatatypeConstraint | RequiredConstraint
    | EnumerationConstraint | RangeConstraint | ConditionalConstraint,
    Field(discriminator="kind"),
]


class OntologyConstraint(DataModel):
    constraint_id: Identifier
    target_ref: Identifier
    target_path: Identifier
    detail: ConstraintDetail
    applicable_scope: Identifier
    scope_is_target_class: bool = False
    severity: Literal["violation", "warning", "info"]
    origin: Literal["base_spec", "hyperedge_spec", "document", "inferred", "human"]
    source: CandidateEvidence
    review_status: VerificationStatus

    @property
    def enforceable(self) -> bool:
        return self.review_status == VerificationStatus.CONFIRMED and self.scope_is_target_class


class OntologyAxiom(DataModel):
    axiom_id: Identifier
    subject: Identifier
    kind: Literal["subclass", "equivalent", "disjoint", "inverse", "symmetric", "transitive", "domain", "range"]
    object: Identifier | None = None
    source: CandidateEvidence
    review_status: VerificationStatus


class RuleConclusion(DataModel):
    kind: Literal["attribute_restriction", "state_requirement", "action_required", "action_prohibited", "inference", "anomaly", "unformalized"]
    target_ref: Identifier | None = None
    description: Identifier
    value: ValueContent | None = None


class BusinessRule(DataModel):
    rule_id: Identifier
    concept_ref: Identifier
    scope: Identifier
    condition: ConditionExpression
    exceptions: list[ConditionExpression] = Field(default_factory=list)
    conclusion: RuleConclusion
    source: CandidateEvidence
    review_status: VerificationStatus


class ConceptRegistry(KnowledgeRegistry):
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    parents: dict[str, list[str]] = Field(default_factory=dict)
    candidate_mapping: dict[str, str] = Field(default_factory=dict)


class TerminologyMapping(DataModel):
    term: Identifier
    concept_id: Identifier
    evidence: CandidateEvidence
    review_status: VerificationStatus = VerificationStatus.PENDING


class OntologyIR(DataModel):
    ontology_id: Identifier
    ontology_name: Identifier
    namespace: Identifier
    version: Identifier
    base_spec_version: Identifier
    domain_profile: DomainProfile
    scope: Identifier
    entities: list[ConceptDefinition]
    attributes: list[ConceptDefinition]
    relations: list[ConceptDefinition]
    states: list[ConceptDefinition]
    events: list[ConceptDefinition]
    actions: list[ConceptDefinition]
    rules: list[ConceptDefinition]
    hyperedge_types: list[HyperedgeType]
    axioms: list[OntologyAxiom]
    constraints: list[OntologyConstraint]
    business_rules: list[BusinessRule]
    evidence: list[EvidenceQuote]
    candidate_mappings: dict[str, str]
    terminology_mappings: list[TerminologyMapping] = Field(default_factory=list)
    concept_links: list[ConceptLink] = Field(default_factory=list)
    unresolved_items: list[ReferenceReview]
    review_status: VerificationStatus
    construction_notes: list[Identifier] = Field(default_factory=list)

    def by_element(self):
        return {
            SevenElement.ENTITY: self.entities, SevenElement.ATTRIBUTE: self.attributes,
            SevenElement.RELATION: self.relations, SevenElement.STATE: self.states,
            SevenElement.EVENT: self.events, SevenElement.ACTION: self.actions, SevenElement.RULE: self.rules,
        }

    def all_concepts(self):
        return [concept for group in self.by_element().values() for concept in group]

    def registry(self) -> ConceptRegistry:
        return ConceptRegistry(
            concepts={item.concept_id: item.element_type for item in self.all_concepts()},
            aliases={item.concept_id: [item.name, *item.aliases] for item in self.all_concepts()},
            parents={item.concept_id: item.parent_concepts for item in self.all_concepts()},
            candidate_mapping=self.candidate_mappings,
        )
