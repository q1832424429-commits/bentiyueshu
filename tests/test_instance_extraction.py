import json

from instance_extraction.pipeline import extract_document
from services.llm_client import MockLLMClient
from test_build_workflow import _model
from workflow.pipeline import build_ontology


def test_instance_extraction_records_and_invalid_evidence(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("产线液压泵出现异常。", encoding="utf-8")
    built = build_ontology(source, client=MockLLMClient(_model), output_root=tmp_path / "build")
    ontology = built.directory / "ontology" / "ontology_ir.json"

    def respond(_, user):
        payload = json.loads(user)
        concept = next(c for c in payload["ontology"] if c["element_type"] == "Entity")
        ref = payload["passages"][0]["evidence_id"]
        def item(local_id, quote):
            return {"local_id": local_id, "element_type": "Entity", "concept_id": concept["concept_id"],
                    "fields": {"entity_id": local_id, "name": "液压泵", "entity_type": concept["concept_id"]},
                    "evidence": [{"ref": ref, "quote": quote}]}
        return json.dumps({"records": [item("a", "液压泵"), item("b", "虚构证据")]}, ensure_ascii=False)

    directory = extract_document(source, ontology, output_root=tmp_path / "out", client=MockLLMClient(respond))
    assert len(json.loads((directory / "instances.json").read_text())) == 1
    pending = json.loads((directory / "pending_records.json").read_text())
    assert len(pending) == 1
    assert "证据无法" in pending[0]["errors"][0]
