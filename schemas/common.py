"""Shared data structures for industrial ontology records."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    RootModel,
    StringConstraints,
    model_validator,
)

Identifier = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
NonNegativeInteger = Annotated[int, Field(strict=True, ge=0)]


class DataModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Unknown(DataModel):
    """An explicitly unknown value. Omission means information was not supplied."""

    status: Literal["unknown"]
    reason: Identifier | None = None


class SevenElement(StrEnum):
    ENTITY = "Entity"
    ATTRIBUTE = "Attribute"
    RELATION = "Relation"
    STATE = "State"
    EVENT = "Event"
    ACTION = "Action"
    RULE = "Rule"


class VerificationStatus(StrEnum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    MISSING = "missing"
    CONFLICT = "conflict"


class AssertionKind(StrEnum):
    FACT = "fact"
    DESIGN = "design"
    PLAN = "plan"
    HYPOTHESIS = "hypothesis"
    REQUIREMENT = "requirement"


class Evidence(DataModel):
    """A traceable document location or an identified data source."""

    origin: Literal["explicit", "inferred"]
    document: Identifier | None = None
    locator: Identifier | None = None
    data_source: Identifier | None = None
    excerpt: Identifier | None = None

    @model_validator(mode="after")
    def check_location(self) -> Self:
        if self.document is None and self.data_source is None:
            raise ValueError("evidence requires a document or data_source")
        if self.document is not None and self.locator is None:
            raise ValueError("document evidence requires a locator")
        return self


EvidenceList = Annotated[list[Evidence], Field(min_length=1)]


class KnowledgeReference(RootModel[Identifier]):
    """A knowledge node identifier, serialized as a string."""


class KnowledgeRegistry(DataModel):
    """Concept IDs map to seven elements. Node IDs map to their concept IDs.

    None means a registry map was not supplied. An empty map has no entries.
    """

    concepts: dict[Identifier, SevenElement] | None = None
    nodes: dict[Identifier, Identifier] | None = None

    def require_concept(self, concept_id: str) -> None:
        if self.concepts is not None and concept_id not in self.concepts:
            raise ValueError(f"unknown concept reference {concept_id!r}")

    def concept_for(self, node: KnowledgeReference) -> str | None:
        if self.nodes is None:
            return None
        if node.root not in self.nodes:
            raise ValueError(f"unknown node reference {node.root!r}")
        concept_id = self.nodes[node.root]
        self.require_concept(concept_id)
        return concept_id


def require_value(value: JsonValue | Unknown) -> JsonValue | Unknown:
    if value is None:
        raise ValueError("use an explicit unknown marker for an unknown value")
    return value


ValueContent = Annotated[
    Unknown | JsonValue, Field(union_mode="left_to_right"), AfterValidator(require_value)
]


class ValueQualifiers(DataModel):
    datatype: Identifier | Unknown | None = None
    unit: Identifier | Unknown | None = None
    value_semantics: Identifier | Unknown | None = None


class Value(ValueQualifiers):
    value: ValueContent
    datatype: Identifier | Unknown


class Condition(DataModel):
    object: KnowledgeReference
    property: Identifier = Field(description="属性标识或状态维度标识")
    operator: Identifier
    value: Value | KnowledgeReference | Unknown


class UnstructuredCondition(DataModel):
    status: Literal["pending_formalization"]
    text: Identifier


class ConditionGroup(DataModel):
    operator: Literal["AND", "OR", "NOT"]
    conditions: list["ConditionExpression"]

    @model_validator(mode="after")
    def check_operand_count(self) -> Self:
        if self.operator == "NOT" and len(self.conditions) != 1:
            raise ValueError("NOT requires exactly one condition")
        if self.operator != "NOT" and len(self.conditions) < 2:
            raise ValueError(f"{self.operator} requires at least two conditions")
        return self


ConditionExpression = Condition | ConditionGroup | UnstructuredCondition | Unknown | Literal["TRUE"]
ConditionGroup.model_rebuild()


def check_condition_references(
    condition: ConditionExpression | None, registry: KnowledgeRegistry
) -> None:
    if isinstance(condition, ConditionGroup):
        for item in condition.conditions:
            check_condition_references(item, registry)
    elif isinstance(condition, Condition):
        registry.concept_for(condition.object)
        if isinstance(condition.value, KnowledgeReference):
            registry.concept_for(condition.value)


class TimeQualifier(DataModel):
    kind: Identifier = Field(description="时间语义，例如发生、测量、执行或有效")
    instant: Identifier | Unknown | None = None
    start: Identifier | Unknown | None = None
    end: Identifier | Unknown | None = None

    @model_validator(mode="after")
    def check_form(self) -> Self:
        has_boundary = self.start is not None or self.end is not None
        if (self.instant is not None) == has_boundary:
            raise ValueError("supply either an instant or at least one interval boundary")
        return self


class VersionedReview(DataModel):
    version: Identifier | Unknown
    verification_status: VerificationStatus


class CommonQualifiers(DataModel):
    assertion_kind: Identifier | Unknown = Field(examples=[kind.value for kind in AssertionKind])
    verification_status: VerificationStatus
    time: TimeQualifier | Unknown | None = None
    location: Identifier | Unknown | None = None
    version: Identifier | Unknown | None = None
