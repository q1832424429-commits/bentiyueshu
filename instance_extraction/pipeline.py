"""Extract document records with explicit provenance and pending failures."""
import json
from pathlib import Path
from uuid import uuid4, uuid5, NAMESPACE_URL

from document.parser import parse_document
from document.chunker import chunk_document
from document.evidence_index import build_evidence_index
from identification.evidence_validator import evidence_catalog
from instance_extraction.models import Response
from instance_extraction.ontology_context import load_context
from instance_extraction.validator import validate_records
from services.llm_client import OpenAICompatibleClient, LLMError
from services.prompt_loader import load_prompt, log_prompt_request


def extract_document(file_path, ontology_path, *, output_root="outputs/instance-extraction", client=None):
    client = client or OpenAICompatibleClient.from_env()
    ir, spec, concepts = load_context(ontology_path)
    if not any(item["element_type"] == "Entity" for item in concepts):
        raise ValueError("本体没有可用的实体类型，请先重建或审核实体类型目录")
    document = parse_document(file_path)
    chunks = chunk_document(document)
    index = build_evidence_index(document, chunks)
    prompt = load_prompt("instance_extraction.md", strip=True)
    accepted, pending, failures = [], [], {}
    for chunk in chunks:
        entries = evidence_catalog(chunk, index)
        payload = {"chunk_id": chunk.chunk_id, "passages": entries, "ontology": concepts,
                   "fields": {kind.value: {key: value.model_dump(mode="json") for key, value in entry.fields.items()}
                              for kind, entry in spec.elements.items()},
                   "schema": Response.model_json_schema()}
        user = json.dumps(payload, ensure_ascii=False)
        log_prompt_request("instance_extraction", messages=[{"content": prompt}, {"content": user}],
                           prompt_files=["instance_extraction.md"], chunk_id=chunk.chunk_id)
        try:
            response, _ = client.complete_structured(prompt, user, Response)
        except LLMError as error:
            failures[chunk.chunk_id] = str(error)
            continue
        decisions = validate_records(response.records, chunk, index, concepts, spec)
        rejected = {r.local_id for r, errors in decisions if errors}
        changed = True
        while changed:
            changed = False
            for record, errors in decisions:
                for field in ("owner", "source_entity", "target_entity", "state_subject", "target", "executor"):
                    value = record.fields.get(field)
                    if isinstance(value, str) and value in rejected and record.local_id not in rejected:
                        errors.append("引用的记录未通过校验：" + field)
                        rejected.add(record.local_id)
                        changed = True
        identifiers = {r.local_id: "instance-" + uuid5(NAMESPACE_URL, chunk.chunk_id + "\0" + r.local_id).hex
                       for r, _ in decisions}
        for record, errors in decisions:
            data = record.model_dump(mode="json")
            data["instance_id"] = identifiers[record.local_id]
            data["chunk_id"] = chunk.chunk_id
            for key in ("owner", "source_entity", "target_entity", "state_subject", "target", "executor"):
                value = data["fields"].get(key)
                if isinstance(value, str) and value in identifiers:
                    data["fields"][key] = identifiers[value]
            data["evidence"] = [{"evidence_id": p.ref, "quote": p.quote,
                                  "block_id": index.lookup(p.ref).block_id,
                                  "locator": index.lookup(p.ref).source.locator}
                                 if p.ref in index.by_evidence else p.model_dump(mode="json") for p in record.evidence]
            if errors:
                pending.append({"record": data, "errors": errors})
            else:
                accepted.append(data)
    directory = Path(output_root) / document.document_id / ("run-" + uuid4().hex)
    directory.mkdir(parents=True)
    report = {"document_id": document.document_id, "ontology_id": ir.ontology_id,
              "ontology_review_status": ir.review_status.value, "chunks": len(chunks),
              "accepted": len(accepted), "pending": len(pending), "failures": failures,
              "parse_status": document.parse_status,
              "unparsed_blocks": [b.block_id for b in document.blocks if b.parse_status != "parsed"]}
    for name, value in (("instances.json", accepted), ("pending_records.json", pending),
                        ("validation_report.json", report)):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    return directory
