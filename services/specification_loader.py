"""Validated configuration and schemas for the ontology recognition workflow."""

from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import BaseModel
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

from schemas.common import (
    CommonQualifiers,
    Condition,
    ConditionGroup,
    Evidence,
    KnowledgeReference,
    KnowledgeRegistry,
    SevenElement,
    TimeQualifier,
    Unknown,
    UnstructuredCondition,
    Value,
    VersionedReview,
)
from schemas.hyperedge import Hyperedge, HyperedgeType
from schemas.seven_elements import (
    FieldDefinition,
    HyperedgeSpecification,
    SemanticBoundarySpecification,
    SevenElementSpecification,
)

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"
Model = TypeVar("Model", bound=BaseModel)


class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict:
        self.flatten_mapping(node)
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ConstructorError(None, None, "specification keys must be strings", key_node.start_mark)
            if key in keys:
                raise ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


class SpecificationLoader:
    def __init__(self, config_dir: str | Path | None = None) -> None:
        self.config_dir = Path(config_dir) if config_dir is not None else DEFAULT_CONFIG_DIR

    def _load(self, filename: str, model: type[Model]) -> Model:
        with (self.config_dir / filename).open(encoding="utf-8") as source:
            data = yaml.load(source, Loader=UniqueKeyLoader)
        return model.model_validate(data)

    def load_seven_elements(self) -> SevenElementSpecification:
        return self._load("seven_elements.yaml", SevenElementSpecification)

    def load_semantic_boundaries(self) -> SemanticBoundarySpecification:
        return self._load("semantic_boundaries.yaml", SemanticBoundarySpecification)

    def load_hyperedge_spec(self) -> HyperedgeSpecification:
        spec = self._load("hyperedge_spec.yaml", HyperedgeSpecification)
        for level, model in ((spec.concept_level, HyperedgeType), (spec.instance_level, Hyperedge)):
            fields = level.fields + level.qualifier_fields
            if len(fields) != len(set(fields)) or set(fields) != set(model.model_fields):
                raise ValueError(f"hyperedge_spec.yaml fields do not match {model.__name__}")
        return spec

    def get_element_fields(self, element: SevenElement | str) -> dict[str, FieldDefinition]:
        return self.load_seven_elements().elements[SevenElement(element)].fields

    @staticmethod
    def get_common_json_schemas() -> dict[str, dict]:
        models = (
            Evidence, Value, Condition, ConditionGroup, UnstructuredCondition, KnowledgeReference,
            CommonQualifiers, TimeQualifier, VersionedReview, Unknown,
            KnowledgeRegistry,
        )
        return {model.__name__: model.model_json_schema() for model in models}

    @staticmethod
    def get_hyperedge_json_schemas() -> dict[str, dict]:
        return {
            Hyperedge.__name__: Hyperedge.model_json_schema(),
            HyperedgeType.__name__: HyperedgeType.model_json_schema(),
        }

    def build_recognition_context(self) -> dict:
        """Provide concept-level guidance without requiring instance record fields."""
        seven = self.load_seven_elements()
        boundaries = self.load_semantic_boundaries()
        hyperedge = self.load_hyperedge_spec()
        return {
            "stage": "concept_recognition",
            "specification_version": seven.version,
            "scope": seven.scope,
            "elements": {
                element.value: {
                    "label": definition.label,
                    "definition": definition.definition,
                    "classification_question": boundaries.classification_questions[element],
                    "boundary": boundaries.element_boundaries[element],
                }
                for element, definition in seven.elements.items()
            },
            "conflict_resolution": boundaries.conflict_resolution,
            "general_principle": boundaries.general_principle,
            "hyperedge": {
                "principles": hyperedge.principles,
                "binary_relationship": hyperedge.binary_relationship,
                "concept_level": hyperedge.concept_level.model_dump(mode="json"),
            },
            "evidence_schema": Evidence.model_json_schema(),
            "instructions": [
                "识别文档支持的领域概念、语义关系和候选约束。实例字段及 M/C/O 等级供实例级校验参考。",
                "本阶段不填写七要素实例记录的 56 个字段，也不生成 Hyperedge 实例。",
                "概念与约束保留来源证据，区分原文明确陈述与模型归纳。",
                "具体实例中的取值不能直接泛化成领域约束。未知信息显式标记，待审专业限制不得当作强制约束。",
            ],
        }
