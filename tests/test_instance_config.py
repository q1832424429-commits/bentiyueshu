from instance_extraction.config import load_project_llm_config


def test_project_config_quotes_comments_and_environment_precedence(tmp_path, monkeypatch):
    config = tmp_path / ".env"
    config.write_text(
        "# model settings\nONTOLOGY_LLM_MODEL='configured model'\n"
        "export ONTOLOGY_LLM_BASE_URL=https://example.invalid/v1 # comment\n"
        "ONTOLOGY_LLM_API_KEY=local-key\nOTHER_SETTING=ignored\n", encoding="utf-8"
    )
    monkeypatch.delenv("ONTOLOGY_LLM_MODEL", raising=False)
    monkeypatch.delenv("ONTOLOGY_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("ONTOLOGY_LLM_API_KEY", "existing-key")
    monkeypatch.delenv("OTHER_SETTING", raising=False)
    load_project_llm_config(config)
    import os
    assert os.environ["ONTOLOGY_LLM_MODEL"] == "configured model"
    assert os.environ["ONTOLOGY_LLM_BASE_URL"] == "https://example.invalid/v1"
    assert os.environ["ONTOLOGY_LLM_API_KEY"] == "existing-key"
    assert "OTHER_SETTING" not in os.environ
