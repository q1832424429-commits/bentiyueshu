"""Describe overall business context from bounded representative document excerpts."""

import json
import re

from schemas.document import DomainAnalysis, DomainProfile, ParsedDocument
from services.llm_client import LLMClient, LLMError
from services.prompt_loader import load_prompt, log_prompt_request
from services.specification_loader import SpecificationLoader
ABSTRACT = re.compile(r"^(?:摘要|概述|概要|abstract|executive summary)(?:\s|[:：]|$)", re.I)


def _sample(items, limit):
    if len(items) <= limit:
        return items
    return [items[i * (len(items) - 1) // (limit - 1)] for i in range(limit)]


def build_analysis_input(document: ParsedDocument, user_scope: str | None, specifications: SpecificationLoader) -> dict:
    def entry(block, text):
        return {"evidence_id": block.source.evidence_id, "section_path": block.section_path, "text": text}

    headings, prose, abstracts, tables = [], [], [], []
    for block in document.blocks:
        if not block.content.strip() or block.parse_status == "unparsed":
            continue
        if block.block_type == "heading":
            headings.append({**entry(block, block.content), "level": block.heading_level})
        elif block.block_type == "table" and block.table:
            table = block.table
            tables.append({
                **entry(block, "\n".join(block.content.splitlines()[:3])[:600]),
                "headers": [[cell.text[:200] for cell in table.rows[i - 1]] for i in table.header_rows],
                "header_basis": table.header_basis, "row_count": len(table.rows),
            })
        elif block.block_type in {"paragraph", "caption", "formula"}:
            prose.append(entry(block, block.content[:750]))
            if ABSTRACT.match(block.content) or any(ABSTRACT.match(heading) for heading in block.section_path):
                abstracts.append(entry(block, block.content[:1200]))

    # Reuse the specification scope at this stage without injecting candidate recognition instructions.
    recognition = specifications.build_recognition_context()
    return {
        "title": document.title, "title_basis": document.title_basis, "user_scope": user_scope,
        "specification_version": recognition["specification_version"], "industrial_scope": recognition["scope"],
        "outline": headings, "abstract": _sample(abstracts, 4),
        "pdf_bookmarks": [bookmark.model_dump(mode="json") for bookmark in document.pdf_bookmarks],
        "representative_text": _sample(prose, 12), "table_overview": _sample(tables, 8),
        "parse_status": document.parse_status,
    }


def analyze_document(
    document: ParsedDocument, client: LLMClient, user_scope: str | None = None,
    *, specifications: SpecificationLoader | None = None,
) -> DomainAnalysis:
    inputs = build_analysis_input(document, user_scope, specifications or SpecificationLoader())
    schema = json.dumps(DomainProfile.model_json_schema(), ensure_ascii=False)
    prompt = load_prompt("document_understanding.md") + schema
    user = json.dumps(inputs, ensure_ascii=False)
    log_prompt_request("document_understanding", messages=[{"content": prompt}, {"content": user}],
                       prompt_files=["document_understanding.md"],
                       config_files=("seven_elements.yaml", "semantic_boundaries.yaml", "hyperedge_spec.yaml"))
    profile, usage = client.complete_structured(prompt, user, DomainProfile)
    refs = list(dict.fromkeys(
        item["evidence_id"]
        for group in ("outline", "abstract", "representative_text", "table_overview")
        for item in inputs[group]
    ))
    unknown = set(profile.evidence_refs) - set(refs)
    if unknown:
        raise LLMError("DomainProfile 包含输入中不存在的证据引用")
    if refs and profile.summary and not profile.evidence_refs:
        raise LLMError("DomainProfile 提供了摘要，但没有引用输入证据")
    return DomainAnalysis(profile=profile, mode=client.mode, model=client.model,
                          usage=usage, sampled_evidence_refs=refs)
