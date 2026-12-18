"""Resolve unmatched entities against a bounded catalog, without pairwise comparisons."""

import hashlib
import json
from pathlib import Path

from schemas.common import DataModel, Identifier
from services.llm_client import LLMError
from services.prompt_loader import load_prompt, log_prompt_request


class CatalogDecision(DataModel):
    candidate_id: Identifier
    catalog_id: Identifier | None


class CatalogDecisions(DataModel):
    decisions: list[CatalogDecision]


def resolve_entities(candidates, catalog, client, issues, metrics, checkpoint_dir=None):
    from organization.pipeline import normalize_name
    from schemas.organization import OrganizationIssue

    entries = {item.catalog_id: item for item in catalog.categories if item.element_type == "Entity"}
    pending = {}
    for item in candidates:
        if item.element_type != "Entity":
            continue
        if item.entity_catalog_id in entries:
            entry = entries[item.entity_catalog_id]
            item.name, item.definition = entry.name, entry.definition
            continue
        item.entity_catalog_id = None
        matches = [entry for entry in entries.values() if normalize_name(entry.name) == normalize_name(item.name)]
        if len(matches) == 1 and isinstance(item.definition, str) and normalize_name(item.definition) == normalize_name(matches[0].definition):
            item.entity_catalog_id = matches[0].catalog_id
            item.name, item.definition = matches[0].name, matches[0].definition
        else:
            pending[item.candidate_id] = item
    if not client or not pending:
        return
    prompt = load_prompt("entity_catalog_review.md", strip=True)
    items = list(pending.values())
    for start in range(0, len(items), 16):
        batch = items[start:start + 16]
        payload = json.dumps({
            "catalog": [{"id": e.catalog_id, "name": e.name, "definition": e.definition} for e in entries.values()],
            "candidates": [{"id": c.candidate_id, "name": c.name, "definition": str(c.definition),
                            "quotes": [e.quote[:240] for e in c.evidence[:2]]} for c in batch],
            "schema": CatalogDecisions.model_json_schema(),
        }, ensure_ascii=False)
        cache = None
        if checkpoint_dir:
            cache = Path(checkpoint_dir) / ("entity-catalog-" + hashlib.sha256((prompt + payload + client.model).encode()).hexdigest() + ".json")
        try:
            if cache and cache.exists():
                result = CatalogDecisions.model_validate_json(cache.read_bytes())
                metrics.cache_hits += 1
            else:
                metrics.model_calls += 1
                log_prompt_request("entity_catalog_review", messages=[{"content": prompt}, {"content": payload}],
                                   prompt_files=["entity_catalog_review.md"])
                result, usage = client.complete_structured(prompt, payload, CatalogDecisions)
                metrics.record_usage(usage)
            ids = {c.candidate_id for c in batch}
            returned = [d.candidate_id for d in result.decisions]
            if len(returned) != len(ids) or set(returned) != ids or any(
                d.catalog_id is not None and d.catalog_id not in entries for d in result.decisions
            ):
                raise LLMError("目录归类响应包含重复、缺失或无效引用")
            if cache and not cache.exists():
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(result.model_dump_json(), encoding="utf-8")
            by_id = {c.candidate_id: c for c in batch}
            for decision in result.decisions:
                if decision.catalog_id:
                    item, entry = by_id[decision.candidate_id], entries[decision.catalog_id]
                    item.entity_catalog_id = entry.catalog_id
                    item.name, item.definition = entry.name, entry.definition
        except LLMError as error:
            metrics.failed_pairs += len(batch)
            issues.append(OrganizationIssue(code="entity_catalog_review_failed",
                                            target_refs=[c.candidate_id for c in batch], message=str(error)))
