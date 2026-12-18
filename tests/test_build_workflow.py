import asyncio
import json

import httpx
import pytest

from api.main import create_app
from services.embedding_client import EmbeddingClient
from services.llm_client import MockLLMClient
from test_document_analyzer import mock_profile
from test_hyperedge_identification import SCENARIOS, make_case
from test_ontology_identifier import candidate, proof, response
from workflow.pipeline import build_ontology, recompile_ir


def _model(system, user):
    data = json.loads(user)
    if data.get("task") == "construction_definitions":
        return '{"proposals":[]}'
    if "task" in data:
        if data["task"] == "parent_generalization":
            return '{"proposals":[]}'
        return json.dumps({"decisions": [{"pair_id": key, "judgment": "different", "reason": "模拟"}
                                         for key, _, _ in data["pairs"]]})
    if "current_chunk" not in data:
        return mock_profile(system, user)
    for scenario in SCENARIOS:
        if scenario[1] in data["current_chunk"]:
            return json.dumps(make_case(data, scenario))
    submitted = response(data)
    submitted["ontology_candidates"] = [candidate("pump", "Entity", "液压泵", proof(data))]
    return json.dumps(submitted)


def test_build_resume_reuses_processing_and_completed_chunks(tmp_path):
    document = tmp_path / "source.txt"
    document.write_text("产线液压泵出现异常。", encoding="utf-8")
    requests = []

    def respond(system, user):
        body = json.loads(user)
        requests.append(body.get("task", "identify" if "current_chunk" in body else "preprocess"))
        return _model(system, user)

    mock = MockLLMClient(respond)
    first = build_ontology(document, client=mock, output_root=tmp_path / "outputs")
    info = json.loads((first.directory / "metadata.json").read_text(encoding="utf-8"))
    requests.clear()
    messages = []
    resumed = build_ontology(document, client=mock, resume_from=info["identification_run"], progress=messages.append)
    assert resumed.directory != first.directory
    assert "preprocess" not in requests and "identify" not in requests
    assert any("1/1" in message for message in messages)
    assert (resumed.directory / "ontology" / "ontology.ttl").is_file()


def test_full_workflow_four_synthetic_domains_and_recompile(tmp_path):
    client = MockLLMClient(_model)
    for index, source in enumerate([entry[1] for entry in SCENARIOS] + ["产线液压泵出现异常。"]):
        path = tmp_path / f"test-{index}.txt"
        path.write_text(source, encoding="utf-8")
        build = build_ontology(path, client=client, output_root=tmp_path / "outputs")
        assert build.validation.status == "partial"
        report = json.loads((build.directory / "build_report.json").read_text(encoding="utf-8"))
        assert report["identification"]["status"] == "completed"
        assert report["identification"]["mode"] == "mock"
        assert (build.directory / "ontology" / "ontology.ttl").exists()
        assert len(build.ir.hyperedge_types) == int(index < 3)
        assert recompile_ir(build.directory / "ontology" / "ontology_ir.json",
                            tmp_path / f"recompiled-{index}").status == "partial"


@pytest.mark.asyncio
async def test_api_build_report_download_validation_and_stream_limits(tmp_path, monkeypatch):
    def unused_embedding():
        raise AssertionError("默认草稿构建不需要向量召回")

    monkeypatch.setattr(EmbeddingClient, "from_env", unused_embedding)
    transport = httpx.ASGITransport(app=create_app(tmp_path, client=MockLLMClient(_model), max_upload_bytes=128))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as app:
        invalid = await app.post("/ontology/build", params={"filename": "../test.txt"}, content=b"x")
        assert invalid.status_code == 400
        too_large = await app.post("/ontology/build", params={"filename": "test.txt"}, content=b"x" * 130)
        assert too_large.status_code == 413
        req = await app.post("/ontology/build", params={"filename": "test.txt"}, content="液压泵维修。".encode())
        assert req.status_code == 202
        job = req.json()["task_id"]
        for _ in range(500):
            status = (await app.get(f"/ontology/tasks/{job}")).json()["status"]
            if status in {"completed", "failed"}:
                break
            await asyncio.sleep(0.02)
        assert status == "completed"
        report = (await app.get(f"/ontology/tasks/{job}/report")).json()
        assert report["status"] == "partial"
        assert report["organization"]["embedding_modes"] == []
        assert report["organization"]["semantic_model_calls"] == 0
        assert report["organization"]["semantic_review_enabled"] is False
        assert "ontology/ontology.ttl" in (await app.get(f"/ontology/tasks/{job}/files")).json()["files"]
        assert (await app.get(f"/ontology/tasks/{job}/files/ontology/ontology.ttl")).status_code == 200
        assert len((await app.get(f"/ontology/{job}/concepts")).json()) == 1
        assert (await app.get(f"/ontology/{job}/hyperedge-types")).json() == []
        assert (await app.post(f"/ontology/{job}/validate")).json()["status"] == "partial"
