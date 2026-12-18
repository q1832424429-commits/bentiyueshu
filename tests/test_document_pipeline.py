import json

import pytest

from document.chunker import ChunkConfig
from document.pipeline import process_document
from schemas.document import DomainProfile
from services.llm_client import LLMError, MockLLMClient
from test_document_analyzer import mock_profile


def test_pipeline_outputs_coverage_and_isolated_runs(tmp_path):
    first_file = tmp_path / "thermal.md"
    second_file = tmp_path / "assembly.txt"
    first_file.write_text("# 控制\n\n按工况执行。\n\n## 检查\n\n不得遗漏另一专业章节。\n\n![](model.png)\n",
                          encoding="utf-8")
    second_file.write_text("第一章 装配\n\n检查间隙。", encoding="utf-8")
    output = tmp_path / "outputs"
    mock = MockLLMClient(mock_profile)
    options = {"client": mock, "output_root": output, "chunk_config": ChunkConfig(target_tokens=45)}
    first = process_document(first_file, user_scope="控制章节", **options)
    second = process_document(second_file, **options)
    repeated = process_document(first_file, **options)
    assert first.document.document_id != second.document.document_id
    assert first.output_directory.parent != second.output_directory.parent
    assert first.output_directory != repeated.output_directory
    assert repeated.output_directory.parent == first.output_directory.parent
    paths = {
        "parsed_document.json", "domain_profile.json", "document_chunks.json", "evidence_index.json",
        "document_processing_report.json",
    }
    for result in (first, second, repeated):
        assert {item.name for item in result.output_directory.iterdir()} == paths
        for name in paths:
            json.loads((result.output_directory / name).read_text(encoding="utf-8"))
        assert result.report.uncovered_block_ids == []
        assert result.report.analysis_mode == "mock"
        DomainProfile.model_validate_json((result.output_directory / "domain_profile.json").read_text(encoding="utf-8"))
    assert first.analysis.profile.ontology_scope == "控制章节"
    assert any("不得遗漏" in chunk.content for chunk in first.chunks)
    image_id = first.report.image_block_ids[0]
    assert "视觉内容未解析" in first.report.excluded_blocks[image_id]
    assert first.evidence_index.lookup(image_id).source.line_start == 9
    assert sum(bool(chunk_ids) for chunk_ids in first.report.chunk_membership.values()) == (
        first.report.original_block_count - len(first.report.excluded_blocks)
    )


def test_analysis_failure_does_not_publish_incomplete_outputs(tmp_path):
    path = tmp_path / "controls.txt"
    path.write_text("控制内容", encoding="utf-8")
    output = tmp_path / "outputs"
    with pytest.raises(LLMError):
        process_document(path, client=MockLLMClient(lambda s, u: "invalid"), output_root=output)
    assert not output.exists()
