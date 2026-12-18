"""Rebuild a missing catalog from validated candidate evidence."""
import json

from document.chunker import estimate_tokens
from identification.entity_catalog import _catalog_entries
from schemas.entity_catalog import CatalogResponse, EntityCatalog
from services.llm_client import LLMError
from services.prompt_loader import load_prompt, log_prompt_request


def recover_catalog(processed, candidates, client, max_tokens):
    sample = {}
    rows = []
    for item in candidates:
        proofs = []
        for proof in item.evidence[:2]:
            try:
                entry = processed.evidence_index.lookup(proof.evidence_id)
            except KeyError:
                continue
            if proof.quote not in entry.original_text:
                continue
            sample[proof.evidence_id] = entry.original_text
            proofs.append({"ref": proof.evidence_id, "quote": proof.quote})
        if proofs:
            rows.append({"element_type": item.element_type, "name": item.name,
                         "definition": item.definition if isinstance(item.definition, str) else None,
                         "evidence": proofs})
    prompt = load_prompt("catalog_recovery.md", strip=True)
    payload = json.dumps({"ontology_scope": processed.report.user_scope or processed.analysis.profile.ontology_scope,
                          "candidates": rows, "schema": CatalogResponse.model_json_schema()}, ensure_ascii=False)
    if not rows or estimate_tokens(prompt + payload) > max_tokens:
        return EntityCatalog(categories=[], sample={}, warning="目录补建缺少候选或超出请求预算")
    log_prompt_request("catalog_recovery", messages=[{"content": prompt}, {"content": payload}],
                       prompt_files=["catalog_recovery.md"])
    try:
        completion = client.complete_identification(prompt, payload)
        response = client.validate_completion(completion, CatalogResponse)
        entries = _catalog_entries(response, sample, processed.document)
        return EntityCatalog(categories=entries, sample=sample, model_calls=1, usage=completion.usage,
                             warning=None if entries else "目录补建未获得可验证的类型")
    except LLMError as error:
        return EntityCatalog(categories=[], sample={}, model_calls=1, warning=str(error))
