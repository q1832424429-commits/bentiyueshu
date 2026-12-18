"""Build a bounded, evidence-backed document-level type catalog."""

import json
import re
import unicodedata
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

from document.chunker import estimate_tokens
from schemas.common import SevenElement
from schemas.entity_catalog import CatalogResponse, CatalogType, EntityCatalog
from services.llm_client import LLMError
from services.prompt_loader import load_prompt, log_prompt_request


def sample_blocks(document, max_chars=12000, max_blocks=32):
    eligible = [b for b in document.blocks if b.content.strip() and b.parse_status != "unparsed"
                and b.block_type in {"paragraph", "table", "heading"}]
    if len(eligible) > max_blocks:
        eligible = [eligible[i * (len(eligible) - 1) // (max_blocks - 1)] for i in range(max_blocks)]
    result = {}
    remaining = max_chars
    for index, block in enumerate(eligible):
        if remaining <= 0:
            break
        text = block.content[:min(800, remaining // (len(eligible) - index))]
        result[block.source.evidence_id] = text
        remaining -= len(text)
    return result


# Reject names that concatenate multiple business roles in the entity catalog.
_COMPOSITE_CLASS_LABEL = re.compile(r"[、，,；;/／]|(?<=\w)\s*与\s*(?=\w)|\s+(?:and|or)\s+", re.IGNORECASE)


def _normalized_label(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _catalog_entries(response, sample, document):
    headings = {_normalized_label(b.content) for b in document.blocks if b.block_type == "heading"}
    drafts = [
        (SevenElement.ENTITY, item.object_class, item.definition, item.evidence)
        for item in response.entity_classes
    ]
    drafts.extend(
        (SevenElement(item.element_type), item.name, item.definition, item.evidence)
        for item in response.categories
    )
    categories = {}
    category_counts = Counter()
    for kind, name, definition, evidence in drafts:
        normalized = _normalized_label(name)
        if normalized in headings or (kind == SevenElement.ENTITY and _COMPOSITE_CLASS_LABEL.search(normalized)):
            continue
        if not all(proof.ref in sample and proof.quote in sample[proof.ref] for proof in evidence):
            continue
        key = (kind, normalized)
        if prev := categories.get(key):
            known = {(proof.ref, proof.quote) for proof in prev.evidence}
            prev.evidence.extend(proof for proof in evidence if (proof.ref, proof.quote) not in known)
        elif category_counts[kind] < 8:
            category_counts[kind] += 1
            identifier = uuid5(NAMESPACE_URL, "\0".join((document.document_id, *key))).hex
            categories[key] = CatalogType(catalog_id="type-" + identifier, element_type=kind,
                                          name=name, definition=definition, evidence=evidence.copy())
    for proposal in response.entity_classes + response.categories:
        kind = SevenElement.ENTITY if hasattr(proposal, "object_class") else SevenElement(proposal.element_type)
        parent_name = proposal.object_class if kind == SevenElement.ENTITY else proposal.name
        parent = categories.get((kind, _normalized_label(parent_name)))
        if parent is None:
            continue
        for subtype in proposal.subtypes:
            key = (kind, _normalized_label(subtype.name))
            if key in categories or key[1] in headings:
                continue
            if not all(proof.ref in sample and proof.quote in sample[proof.ref] for proof in subtype.evidence):
                continue
            identifier = uuid5(NAMESPACE_URL, "\0".join((document.document_id, *key))).hex
            categories[key] = CatalogType(catalog_id="type-" + identifier, element_type=kind, name=subtype.name,
                                          definition=subtype.definition, evidence=subtype.evidence.copy(),
                                          parent_id=parent.catalog_id)
    return list(categories.values())


def build_entity_catalog(processed, client, max_tokens=32000):
    sample = sample_blocks(processed.document)
    if not sample:
        return EntityCatalog(categories=[], sample={}, warning="无可用目录样本")
    prompt = load_prompt("entity_catalog.md", strip=True)
    payload = json.dumps({"ontology_scope": processed.report.user_scope or processed.analysis.profile.ontology_scope,
                          "title": processed.document.title,
                          "headings": [b.content[:160] for b in processed.document.blocks if b.block_type == "heading"][:64],
                          "sample": sample, "schema": CatalogResponse.model_json_schema()}, ensure_ascii=False)
    if estimate_tokens(prompt + payload) > max_tokens:
        return EntityCatalog(categories=[], sample=sample, warning="目录请求超出预算")
    try:
        log_prompt_request("entity_catalog", messages=[{"content": prompt}, {"content": payload}],
                           prompt_files=["entity_catalog.md"])
        completion = client.complete_identification(prompt, payload)
        response = client.validate_completion(completion, CatalogResponse)
        categories = _catalog_entries(response, sample, processed.document)
        return EntityCatalog(categories=categories, sample=sample, usage=completion.usage, model_calls=1,
                             warning=None if categories else "未得到有证据支持的目录，按分块规则继续识别")
    except LLMError as error:
        return EntityCatalog(categories=[], sample=sample, warning=str(error), model_calls=1)
