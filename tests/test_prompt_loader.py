import pytest

from services.prompt_loader import PROMPT_DIR, load_prompt, load_staged_prompt, staged_prompt_files


def test_active_prompt_composition_and_legacy_marker():
    files = staged_prompt_files("properties_and_relations", include_references=True)
    assert files == ["staged_common.md", "staged_properties_relations.md", "staged_references.md"]
    assert load_staged_prompt("properties_and_relations", include_references=True) == "".join(
        load_prompt(name, strip=True) for name in files
    )
    assert load_prompt("deprecated/ontology_identification.md", legacy=True).startswith("你是工业文档")
    assert (PROMPT_DIR / "deprecated/ontology_identification.md").read_text().startswith("<!-- DEPRECATED")
    with pytest.raises(ValueError):
        load_prompt("deprecated/ontology_identification.md")
    with pytest.raises(ValueError):
        load_prompt("../.env")
