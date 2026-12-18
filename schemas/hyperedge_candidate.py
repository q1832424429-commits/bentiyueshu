"""Candidate structures use observed roles and conditions without formal cardinalities."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from schemas.candidate import CandidateEvidence, CandidateProvenance, Claim, ObservedExample
from schemas.common import ConditionExpression, DataModel, Identifier, KnowledgeReference, Value


class ParticipantCandidate(CandidateProvenance):
    participant_id: Identifier
    role_name: Identifier
    role_semantics: Identifier
    concept_ref: KnowledgeReference


class ParameterCandidate(CandidateProvenance):
    name: Identifier
    attribute_ref: KnowledgeReference | None = None
    owner_role: Identifier | None = None
    owner_participant_id: Identifier | None = None
    observed_value: Value | None = None


class ConstructionBasis(DataModel):
    joint_business_semantics: Identifier
    binary_decomposition_loses_meaning: Literal[True]
    lost_meaning: Identifier
    existing_node_sufficient: Literal[False]
    existing_node_assessment: Identifier


class HyperedgeCandidate(CandidateProvenance):
    candidate_id: Identifier
    name: Identifier
    definition: Identifier
    participant_candidates: Annotated[list[ParticipantCandidate], Field(min_length=2)]
    parameter_candidates: list[ParameterCandidate] = Field(default_factory=list)
    condition_candidates: list[Claim[ConditionExpression]] = Field(default_factory=list)
    observed_example: ObservedExample | None = None
    construction_basis: ConstructionBasis

    @model_validator(mode="after")
    def check_ownership(self) -> Self:
        by_role: dict[str, set[str]] = {}
        ids = set()
        for participant in self.participant_candidates:
            if participant.participant_id in ids:
                raise ValueError("participant_id must be unique within a hyperedge candidate")
            ids.add(participant.participant_id)
            by_role.setdefault(participant.role_name, set()).add(participant.participant_id)
        for parameter in self.parameter_candidates:
            if parameter.owner_role is None:
                if parameter.owner_participant_id is not None:
                    raise ValueError("owner_participant_id requires owner_role")
                continue
            owners = by_role.get(parameter.owner_role)
            if owners is None:
                raise ValueError("parameter owner_role is absent")
            if parameter.owner_participant_id is None and len(owners) > 1:
                raise ValueError("parameter owner_participant_id is required for a shared role")
            if parameter.owner_participant_id is not None and parameter.owner_participant_id not in owners:
                raise ValueError("parameter owner_participant_id does not belong to owner_role")
        return self


class ReuseCandidate(CandidateProvenance):
    concept_ref: KnowledgeReference
    reason: Identifier
