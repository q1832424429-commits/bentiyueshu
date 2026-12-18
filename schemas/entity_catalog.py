"""Document-scoped reusable ontology types and their supporting evidence."""

from typing import Literal

from pydantic import Field, model_validator

from schemas.common import DataModel, Identifier, SevenElement
from schemas.extraction import ChunkEvidence, RequiredEvidence
from schemas.document import TokenUsage


class MediumProposal(DataModel):
    name: Identifier
    definition: Identifier
    evidence: RequiredEvidence


class EntityClassProposal(DataModel):
    object_class: Identifier = Field(description="对象本身所属的单一上位类名，去掉工序、用途、位置等修饰")
    definition: Identifier
    evidence: RequiredEvidence
    subtypes: list[MediumProposal] = Field(default_factory=list)


class CatalogProposal(DataModel):
    element_type: Literal["Attribute", "Relation", "State", "Event", "Action", "Rule"]
    name: Identifier
    definition: Identifier
    evidence: RequiredEvidence
    subtypes: list[MediumProposal] = Field(default_factory=list)


class CatalogResponse(DataModel):
    entity_classes: list[EntityClassProposal]
    categories: list[CatalogProposal] = Field(max_length=56)


class CatalogType(DataModel):
    element_type: SevenElement = SevenElement.ENTITY
    catalog_id: Identifier
    name: Identifier
    definition: Identifier
    evidence: list[ChunkEvidence]
    parent_id: Identifier | None = None


class EntityCatalog(DataModel):
    categories: list[CatalogType]
    sample: dict[str, str]
    warning: str | None = None
    usage: TokenUsage | None = None
    model_calls: int = 0

    @model_validator(mode="after")
    def unique_ids(self):
        if len({item.catalog_id for item in self.categories}) != len(self.categories):
            raise ValueError("目录 ID 重复")
        by_id = {entry.catalog_id: entry for entry in self.categories}
        for entry in self.categories:
            if entry.parent_id is not None:
                parent = by_id.get(entry.parent_id)
                if parent is None or parent.element_type != entry.element_type or parent.parent_id is not None:
                    raise ValueError("目录父类不存在、跨要素或超过中粒度")
        return self
