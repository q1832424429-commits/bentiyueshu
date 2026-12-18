import json
from collections import Counter

from document.pipeline import process_document
from identification.identifier import IdentificationConfig, OntologyIdentifier
from identification.pipeline import _manifest, identify_document, load_processed_document
from schemas.document import TokenUsage
from services.llm_client import Completion, LLMError, MockLLMClient
from test_document_analyzer import mock_profile
from test_ontology_identifier import candidate, proof, response


class MeasuredMock(MockLLMClient):
    def complete(self, system, user, *, json_output=False):
        text = self.responder(system, user)
        return Completion(text, TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15))


def test_checkpoint_resume_ids_and_partial_coverage(tmp_path):
    path = tmp_path / "hydraulic.md"
    path.write_text("# 动力\n\n设备为液压泵。\n\n# 检测\n\n仪器为压力传感器。", encoding="utf-8")
    processed = process_document(path, client=MockLLMClient(mock_profile), output_root=tmp_path / "outputs")
    calls = Counter()
    blocked = True

    def responder(system, user):
        data = json.loads(user)
        calls[data["chunk_id"]] += 1
        if blocked and data["section_path"] == ["检测"]:
            raise LLMError("simulated provider error")
        output = response(data)
        output["ontology_candidates"] = [candidate("local", "Entity", "候选设备", proof(data))]
        return json.dumps(output)

    mock = MeasuredMock(responder)
    first = identify_document(processed, mock, config=IdentificationConfig(workers=2))
    assert first.report.status == "partial" and first.report.ontology_candidate_count == 1
    assert len(first.report.failures) == 1 and len(first.report.completed_chunk_ids) == 1
    assert first.report.usage.total_tokens == 15
    assert len(list((first.output_directory / "checkpoints").glob("*.json"))) == 2
    assert first.outcomes[0].attempts[0].raw_output
    legacy = _manifest(processed, OntologyIdentifier(mock), processed.report.user_scope, legacy=True)
    (first.output_directory / "manifest.json").write_text(json.dumps(legacy), encoding="utf-8")
    blocked = False
    loaded = load_processed_document(processed.output_directory)
    resumed = identify_document(loaded, mock, resume_from=first.output_directory)
    assert resumed.report.status == "completed"
    assert resumed.report.completed_chunk_ids == [chunk.chunk_id for chunk in processed.chunks]
    assert resumed.report.model_attempt_count == 3 and resumed.report.usage.total_tokens == 30
    assert resumed.outcomes[0].id_mapping == first.outcomes[0].id_mapping
    assert resumed.outcomes[0].id_mapping["local"] != resumed.outcomes[1].id_mapping["local"]
    assert list(calls.values()) == [1, 2]
    expected = {"identification_results", "ontology_candidates", "semantic_links", "hyperedge_candidates",
                "unresolved_references", "identification_report"}
    assert expected <= {file.stem for file in resumed.output_directory.glob("*.json")}


def test_oversize_skips_explicitly_and_valid_empty_result_is_covered(tmp_path):
    path = tmp_path / "assembly.txt"
    path.write_text("装配检测作业说明。", encoding="utf-8")
    processed = process_document(path, client=MockLLMClient(mock_profile), output_root=tmp_path / "outputs")
    counter = Counter()

    def responder(system, user):
        counter["calls"] += 1
        return json.dumps(response(json.loads(user)))

    client = MockLLMClient(responder)
    blocked = identify_document(processed, client, config=IdentificationConfig(max_request_tokens=5))
    assert blocked.report.status == "partial" and len(blocked.report.skipped_chunk_ids) == 1
    assert not counter
    actual = identify_document(processed, client, resume_from=blocked.output_directory)
    assert actual.report.status == "completed"
    assert actual.report.ontology_candidate_count == 0
    assert counter["calls"] == 1
