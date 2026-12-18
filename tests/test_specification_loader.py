import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from yaml.constructor import ConstructorError

from schemas.common import SevenElement
from services.specification_loader import SpecificationLoader


def test_default_configuration_and_field_lookup(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    loader = SpecificationLoader()
    assert loader.load_seven_elements().common_fields["source"].level == "M"
    assert len(loader.load_semantic_boundaries().conflict_resolution) == 10
    assert len(loader.load_hyperedge_spec().principles) == 8
    assert loader.get_element_fields(SevenElement.ATTRIBUTE)["unit"].level == "C"
    with pytest.raises(ValueError):
        loader.get_element_fields("Hyperedge")


def test_malformed_configuration_is_rejected(tmp_path):
    level_file = tmp_path / "seven_elements.yaml"
    level_file.write_text("elements: {}\nelements: {}\n", encoding="utf-8")
    with pytest.raises(ConstructorError, match="duplicate key"):
        SpecificationLoader(tmp_path).load_seven_elements()

    source = Path(__file__).resolve().parents[1] / "config" / level_file.name
    level_file.write_text(
        source.read_text(encoding="utf-8").replace("total: 56", "total: 57"), encoding="utf-8"
    )
    with pytest.raises(ValidationError, match="56 element field definitions"):
        SpecificationLoader(tmp_path).load_seven_elements()


def test_json_schema_interfaces_are_serializable_and_reuse_components():
    common = SpecificationLoader.get_common_json_schemas()
    assert {"Evidence", "Value", "Condition", "ConditionGroup", "KnowledgeReference", "CommonQualifiers"} <= common.keys()
    schemas = SpecificationLoader.get_hyperedge_json_schemas()
    assert set(schemas) == {"Hyperedge", "HyperedgeType"}
    assert "semantic_element" not in schemas["Hyperedge"]["properties"]
    assert {"KnowledgeReference", "Condition", "Evidence"} <= schemas["Hyperedge"]["$defs"].keys()
    assert "RoleDefinition" in schemas["HyperedgeType"]["$defs"]
    assert "participants" in schemas["Hyperedge"]["required"]
    assert "role_definitions" in schemas["HyperedgeType"]["required"]
    json.dumps({"common": common, "hyperedge": schemas})


def test_recognition_context_has_concepts_without_instance_field_requirements():
    context = SpecificationLoader().build_recognition_context()
    assert context["stage"] == "concept_recognition"
    assert set(context["elements"]) == {element.value for element in SevenElement}
    assert all("definition" in entry and "boundary" in entry for entry in context["elements"].values())
    assert all("fields" not in entry for entry in context["elements"].values())
    assert context["hyperedge"]["concept_level"]["model"] == "HyperedgeType"
    assert "instance_level" not in context["hyperedge"]
    assert {"document", "locator", "origin"} <= context["evidence_schema"]["properties"].keys()
    assert any("不能直接泛化" in rule for rule in context["instructions"])
    json.dumps(context, ensure_ascii=False)
