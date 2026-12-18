"""Structured response for the experimental knowledge extractor."""
from typing import Any

from pydantic import Field

from schemas.common import DataModel, Identifier, SevenElement


class Proof(DataModel):
    ref: Identifier
    quote: Identifier


class Record(DataModel):
    local_id: Identifier
    element_type: SevenElement
    concept_id: Identifier
    fields: dict[str, Any]
    evidence: list[Proof] = Field(min_length=1)


class Response(DataModel):
    records: list[Record] = Field(default_factory=list)
