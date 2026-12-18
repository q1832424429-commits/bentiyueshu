"""Hyperedge concept definitions and validation-time fact records."""

from typing import Annotated, Literal, Self

from pydantic import Field, ValidationInfo, model_validator

from schemas.common import (
    CommonQualifiers,
    ConditionExpression,
    DataModel,
    EvidenceList,
    Identifier,
    KnowledgeReference,
    KnowledgeRegistry,
    NonNegativeInteger,
    SevenElement,
    Unknown,
    ValueContent,
    ValueQualifiers,
    VerificationStatus,
    VersionedReview,
    check_condition_references,
)


class Participant(DataModel):
    node_ref: KnowledgeReference
    role: Identifier


class Parameter(ValueQualifiers):
    attribute_ref: KnowledgeReference | None = None
    owner_role: Identifier | None = None
    owner_node_ref: KnowledgeReference | None = None
    value: ValueContent | None = None

    @model_validator(mode="after")
    def check_representation(self) -> Self:
        if self.attribute_ref is not None:
            if any(item is not None for item in (self.value, self.datatype, self.unit, self.value_semantics)):
                raise ValueError("attribute_ref cannot be combined with an inline value or its metadata")
        elif self.value is None or self.datatype is None:
            raise ValueError("an inline parameter requires both value and datatype")
        if self.owner_node_ref is not None and self.owner_role is None:
            raise ValueError("owner_node_ref requires owner_role")
        return self


class RoleDefinition(DataModel):
    role_id: Identifier
    name: Identifier
    definition: Identifier
    allowed_concept_types: Annotated[list[Identifier], Field(min_length=1)] | Unknown | None = None
    min_participants: NonNegativeInteger | Unknown | None = None
    max_participants: NonNegativeInteger | Literal["unbounded"] | Unknown | None = None
    source: EvidenceList
    verification_status: VerificationStatus

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        minimum, maximum = self.min_participants, self.max_participants
        if isinstance(minimum, int) and isinstance(maximum, int) and minimum > maximum:
            raise ValueError("min_participants cannot exceed max_participants")
        return self


class ParameterDefinition(ValueQualifiers):
    parameter_id: Identifier
    name: Identifier
    definition: Identifier
    attribute_type_ref: Identifier | Unknown | None = None
    owner_role: Identifier | None = None
    source: EvidenceList
    verification_status: VerificationStatus


class ConditionDefinition(DataModel):
    condition_id: Identifier
    name: Identifier
    definition: Identifier
    allowed_structures: list[Literal["condition", "group", "unstructured", "unconditional"]] | Unknown | None = None
    allowed_operators: list[Identifier] | Unknown | None = None
    source: EvidenceList
    verification_status: VerificationStatus


class ConstraintDefinition(DataModel):
    constraint_id: Identifier
    definition: Identifier
    source: EvidenceList
    verification_status: VerificationStatus


def require_unique(identifiers: list[str], label: str) -> None:
    if len(identifiers) != len(set(identifiers)):
        raise ValueError(f"duplicate {label} identifiers")


class HyperedgeType(VersionedReview):
    type_id: Identifier
    name: Identifier
    definition: Identifier
    role_definitions: Annotated[list[RoleDefinition], Field(min_length=1)]
    parameter_definitions: list[ParameterDefinition]
    condition_definitions: list[ConditionDefinition]
    constraints: list[ConstraintDefinition]
    source: EvidenceList

    @model_validator(mode="after")
    def check_definition(self, info: ValidationInfo) -> Self:
        role_ids = [role.role_id for role in self.role_definitions]
        require_unique(role_ids, "role")
        require_unique([item.parameter_id for item in self.parameter_definitions], "parameter")
        require_unique([item.condition_id for item in self.condition_definitions], "condition")
        require_unique([item.constraint_id for item in self.constraints], "constraint")
        for item in self.parameter_definitions:
            if item.owner_role is not None and item.owner_role not in role_ids:
                raise ValueError(f"unknown role {item.owner_role!r} in parameter definition")

        registry: KnowledgeRegistry | None = (info.context or {}).get("registry")
        if registry is not None:
            self.check_concept_references(registry)
        return self

    def check_concept_references(self, registry: KnowledgeRegistry) -> None:
        for role in self.role_definitions:
            if isinstance(role.allowed_concept_types, list):
                for concept_id in role.allowed_concept_types:
                    registry.require_concept(concept_id)
        for parameter in self.parameter_definitions:
            concept_id = parameter.attribute_type_ref
            if isinstance(concept_id, str):
                registry.require_concept(concept_id)
                if registry.concepts is not None and registry.concepts[concept_id] != SevenElement.ATTRIBUTE:
                    raise ValueError(f"attribute_type_ref {concept_id!r} must reference an Attribute concept")


class Hyperedge(CommonQualifiers):
    hyperedge_id: Identifier
    hyperedge_type: Identifier
    definition: Identifier
    participants: Annotated[list[Participant], Field(min_length=1)]
    parameters: list[Parameter]
    conditions: ConditionExpression | None
    source: EvidenceList

    @model_validator(mode="after")
    def check_instance(self, info: ValidationInfo) -> Self:
        nodes_by_role: dict[str, set[str]] = {}
        for participant in self.participants:
            node_ids = nodes_by_role.setdefault(participant.role, set())
            if participant.node_ref.root in node_ids:
                raise ValueError(f"duplicate node {participant.node_ref.root!r} in role {participant.role!r}")
            node_ids.add(participant.node_ref.root)

        for parameter in self.parameters:
            if parameter.owner_role is None:
                continue
            role_nodes = nodes_by_role.get(parameter.owner_role)
            if role_nodes is None:
                raise ValueError(f"unknown participant role {parameter.owner_role!r} in parameter")
            if parameter.owner_node_ref is None and len(role_nodes) > 1:
                raise ValueError(f"role {parameter.owner_role!r} has multiple nodes; specify owner_node_ref")
            if parameter.owner_node_ref is not None and parameter.owner_node_ref.root not in role_nodes:
                raise ValueError(f"owner_node_ref does not participate in role {parameter.owner_role!r}")

        context = info.context or {}
        registry: KnowledgeRegistry | None = context.get("registry")
        type_definition: HyperedgeType | None = context.get("hyperedge_type")
        concepts_by_node = self._check_node_references(registry) if registry is not None else {}
        if type_definition is not None:
            if registry is not None:
                type_definition.check_concept_references(registry)
            self._check_roles(type_definition, nodes_by_role, concepts_by_node)
        return self

    def _check_node_references(self, registry: KnowledgeRegistry) -> dict[str, str | None]:
        concepts_by_node = {
            participant.node_ref.root: registry.concept_for(participant.node_ref)
            for participant in self.participants
        }
        for parameter in self.parameters:
            if parameter.attribute_ref is not None:
                concept_id = registry.concept_for(parameter.attribute_ref)
                if concept_id is not None and registry.concepts is not None:
                    if registry.concepts[concept_id] != SevenElement.ATTRIBUTE:
                        raise ValueError(f"attribute_ref {parameter.attribute_ref.root!r} must reference an Attribute node")
        check_condition_references(self.conditions, registry)
        return concepts_by_node

    def _check_roles(
        self,
        type_definition: HyperedgeType,
        nodes_by_role: dict[str, set[str]],
        concepts_by_node: dict[str, str | None],
    ) -> None:
        if self.hyperedge_type != type_definition.type_id:
            raise ValueError(f"hyperedge_type does not match {type_definition.type_id!r}")
        roles = {role.role_id: role for role in type_definition.role_definitions}
        unknown_roles = nodes_by_role.keys() - roles.keys()
        if unknown_roles:
            raise ValueError(f"unknown participant roles: {sorted(unknown_roles)}")
        if type_definition.verification_status != VerificationStatus.CONFIRMED:
            return
        for role in roles.values():
            if role.verification_status != VerificationStatus.CONFIRMED:
                continue
            node_ids = nodes_by_role.get(role.role_id, set())
            minimum, maximum = role.min_participants, role.max_participants
            if isinstance(minimum, int) and len(node_ids) < minimum:
                raise ValueError(f"role {role.role_id!r} requires at least {minimum} participants")
            if isinstance(maximum, int) and len(node_ids) > maximum:
                raise ValueError(f"role {role.role_id!r} allows at most {maximum} participants")
            if isinstance(role.allowed_concept_types, list):
                for node_id in sorted(node_ids):
                    concept_id = concepts_by_node.get(node_id)
                    if concept_id is not None and concept_id not in role.allowed_concept_types:
                        raise ValueError(
                            f"concept {concept_id!r} is not allowed for role {role.role_id!r}"
                        )
