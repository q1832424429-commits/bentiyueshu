"""Machine-readable structure of the seven-element specification."""

from typing import Literal, Self

from pydantic import model_validator

from schemas.common import DataModel, Identifier, NonNegativeInteger, SevenElement

FieldLevel = Literal["M", "C", "O"]


class FieldDefinition(DataModel):
    label: Identifier | None = None
    level: FieldLevel
    description: Identifier


class LevelDefinition(DataModel):
    label: Identifier
    description: Identifier


class ElementDefinition(DataModel):
    label: Identifier
    definition: Identifier
    fields: dict[Identifier, FieldDefinition]
    example: Identifier


class CommonStructureDefinition(DataModel):
    structure: Identifier
    purpose: Identifier


class FieldCount(DataModel):
    M: NonNegativeInteger
    C: NonNegativeInteger
    O: NonNegativeInteger
    total: NonNegativeInteger


class SevenElementSpecification(DataModel):
    title: Identifier
    version: Identifier
    scope: Identifier
    field_levels: dict[FieldLevel, LevelDefinition]
    field_level_note: Identifier
    elements: dict[SevenElement, ElementDefinition]
    common_fields: dict[Identifier, FieldDefinition]
    common_field_notes: list[Identifier]
    common_structures: dict[Identifier, CommonStructureDefinition]
    common_structure_note: Identifier
    field_counts: dict[Identifier, FieldCount]
    field_count_note: Identifier
    baseline_status: Identifier

    @model_validator(mode="after")
    def check_field_counts(self) -> Self:
        if set(self.elements) != set(SevenElement):
            raise ValueError("the specification must define exactly the seven elements")
        if set(self.field_levels) != {"M", "C", "O"}:
            raise ValueError("the specification must define the M, C and O levels")
        expected: dict[str, FieldCount] = {}
        for element in self.elements.values():
            levels = [field.level for field in element.fields.values()]
            expected[element.label] = FieldCount(
                M=levels.count("M"), C=levels.count("C"), O=levels.count("O"), total=len(levels)
            )
        totals = {
            key: sum(getattr(count, key) for count in expected.values())
            for key in ("M", "C", "O", "total")
        }
        expected["合计"] = FieldCount(**totals)
        if self.field_counts != expected or totals["total"] != 56:
            raise ValueError("field count table must match the 56 element field definitions")
        return self


class SemanticBoundarySpecification(DataModel):
    version: Identifier
    element_boundaries: dict[SevenElement, Identifier]
    conflict_resolution: dict[Identifier, Identifier]
    general_principle: Identifier
    classification_questions: dict[SevenElement, Identifier]

    @model_validator(mode="after")
    def check_element_coverage(self) -> Self:
        if set(self.element_boundaries) != set(SevenElement):
            raise ValueError("semantic boundaries must cover all seven elements")
        if set(self.classification_questions) != set(SevenElement):
            raise ValueError("classification questions must cover all seven elements")
        return self


class HyperedgeConceptSpecification(DataModel):
    model: Literal["HyperedgeType"]
    purpose: Identifier
    fields: list[Identifier]
    qualifier_fields: list[Identifier]
    uncertain_constraint_policy: Identifier


class HyperedgeInstanceSpecification(DataModel):
    model: Literal["Hyperedge"]
    purpose: Identifier
    fields: list[Identifier]
    qualifier_fields: list[Identifier]
    parameter_reference_policy: Identifier


class HyperedgeSpecification(DataModel):
    schema_version: Identifier
    principles: dict[Identifier, Identifier]
    binary_relationship: Identifier
    concept_level: HyperedgeConceptSpecification
    instance_level: HyperedgeInstanceSpecification
