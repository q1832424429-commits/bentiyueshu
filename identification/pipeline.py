"""Run candidate identification across all chunks and checkpoint each completed task."""

import hashlib
import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from document.pipeline import ProcessingResult
from identification.candidate_pool import candidate_pool
from identification.identifier import ChunkIdentifier, IdentificationConfig, OntologyIdentifier, create_identifier
from schemas.document import TokenUsage
from schemas.identification_result import ChunkOutcome, IdentificationReport
from services.artifacts import write_json
from services.prompt_loader import load_prompt
from schemas.entity_catalog import CatalogResponse, EntityCatalog
from services.llm_client import LLMClient, OpenAICompatibleClient


@dataclass(frozen=True)
class DocumentIdentification:
    output_directory: Path
    outcomes: list[ChunkOutcome]
    report: IdentificationReport


def _manifest(processed: ProcessingResult, identifier: ChunkIdentifier, scope: str | None, *, legacy=False) -> dict:
    contents = {
        "chunks": [chunk.model_dump(mode="json") for chunk in processed.chunks],
        "domain_profile": processed.analysis.profile.model_dump(mode="json"),
        "evidence": processed.evidence_index.model_dump(mode="json"),
        "scope": scope, "prompt": identifier.legacy_prompt if legacy else identifier.prompt,
        "recognition_context": identifier.recognition_context,
    }
    if hasattr(identifier, "entity_catalog"):
        contents["entity_catalog_contract"] = {
            "prompt": load_prompt("entity_catalog.md"), "schema": CatalogResponse.model_json_schema(),
        }
    canonical = json.dumps(contents, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "document_id": processed.document.document_id,
        "mode": identifier.client.mode, "model": identifier.client.model,
        "input_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }


def _usage(outcomes: list[ChunkOutcome]) -> tuple[TokenUsage | None, int, int]:
    attempts = [attempt for outcome in outcomes for attempt in outcome.attempts]
    available = [attempt.usage for attempt in attempts if attempt.usage is not None]
    if not available:
        return None, len(attempts), 0

    def sum_available(field):
        values = [getattr(usage, field) for usage in available if getattr(usage, field) is not None]
        return sum(values) if values else None

    totals = TokenUsage(**{field: sum_available(field) for field in TokenUsage.model_fields})
    return totals, len(attempts), len(available)


def identify_document(
    processed_document: ProcessingResult, llm_client: LLMClient | None = None, *,
    config: IdentificationConfig | None = None, resume_from: str | Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> DocumentIdentification:
    processed = processed_document
    client = llm_client if llm_client is not None else OpenAICompatibleClient.from_env()
    identifier = create_identifier(client, config)
    root = processed.output_directory / "identification"
    scope = processed.report.user_scope
    manifest = _manifest(processed, identifier, scope)
    if resume_from is None:
        directory = root / f"run-{uuid4().hex}"
        directory.mkdir(parents=True)
        write_json(directory / "manifest.json", manifest)
    else:
        directory = Path(resume_from)
        if directory.resolve().parent != root.resolve():
            raise ValueError("恢复目录必须属于当前文档预处理运行")
        existing = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        if existing != manifest:
            old_identifier = OntologyIdentifier(client, config)
            if existing not in (_manifest(processed, old_identifier, scope),
                                _manifest(processed, old_identifier, scope, legacy=True)):
                raise ValueError("恢复目录的文档、识别输入或模型不匹配")
            identifier = old_identifier

    if hasattr(identifier, "entity_catalog"):
        from identification.entity_catalog import build_entity_catalog

        catalog_path = directory / "entity_catalog.json"
        if catalog_path.exists():
            identifier.entity_catalog = EntityCatalog.model_validate_json(catalog_path.read_bytes())
        else:
            identifier.entity_catalog = build_entity_catalog(processed, client, identifier.config.max_request_tokens)
            write_json(catalog_path, identifier.entity_catalog.model_dump(mode="json"))
        if progress:
            progress(f"实体大类目录 {len(identifier.entity_catalog.categories)} 类"
                     + (f"，{identifier.entity_catalog.warning}" if identifier.entity_catalog.warning else ""))
    checkpoints = directory / "checkpoints"
    checkpoints.mkdir(exist_ok=True)
    outcomes = {}
    if progress:
        progress(f"识别检查点 {directory}")
    with ThreadPoolExecutor(max_workers=identifier.config.workers) as executor:
        pending = {}
        for ordinal, chunk in enumerate(processed.chunks, 1):
            checkpoint = checkpoints / f"{ordinal:05}.json"
            previous = ChunkOutcome.model_validate_json(checkpoint.read_text(encoding="utf-8")) if checkpoint.exists() else None
            if previous is not None and previous.chunk_id != chunk.chunk_id:
                raise ValueError("检查点与当前块不匹配")
            if previous is not None and previous.status == "completed":
                outcomes[ordinal] = previous
                continue
            task = executor.submit(identifier.identify, chunk, processed.analysis.profile, processed.evidence_index, scope)
            pending[task] = ordinal, chunk.chunk_id, checkpoint, previous
        if progress:
            progress(f"候选识别 {len(outcomes)}/{len(processed.chunks)} 块，等待 {len(pending)} 块")
        for task in as_completed(pending):
            ordinal, chunk_id, checkpoint, previous = pending[task]
            try:
                outcome = task.result()
            except Exception as failure:
                # A provider implementation can fail outside the standard LLMError interface.
                outcome = ChunkOutcome(chunk_id=chunk_id, status="failed", error=f"识别任务异常：{type(failure).__name__}")
            if previous is not None:
                outcome.attempts = previous.attempts + outcome.attempts
                if previous.result is not None and outcome.result is None:
                    outcome = previous.model_copy(update={"attempts": outcome.attempts,
                                                          "error": outcome.error or previous.error})
            write_json(checkpoint, outcome.model_dump(mode="json"))
            outcomes[ordinal] = outcome
            if progress:
                label = {"completed": "通过", "partial": "部分保留", "failed": "失败", "skipped_oversize": "超限跳过"}
                progress(f"候选识别 {len(outcomes)}/{len(processed.chunks)} 块，第 {ordinal} 块{label[outcome.status]}")

    ordered = [outcomes[ordinal] for ordinal in sorted(outcomes)]
    pool = candidate_pool(ordered)
    successful = [item.chunk_id for item in ordered if item.status == "completed"]
    failures = {item.chunk_id: item.error or "识别失败" for item in ordered if item.status in {"failed", "partial"}}
    skipped = [item.chunk_id for item in ordered if item.status == "skipped_oversize"]
    upstream = processed.report
    partial = bool(failures or skipped or upstream.excluded_blocks or upstream.uncovered_block_ids)
    usage, total_attempts, measured_attempts = _usage(ordered)
    report = IdentificationReport(
        document_id=processed.document.document_id, status="no_chunks" if not ordered else "partial" if partial else "completed",
        total_chunks=len(ordered), completed_chunk_ids=successful, failures=failures, skipped_chunk_ids=skipped,
        partial_chunk_ids=[item.chunk_id for item in ordered if item.status == "partial"],
        upstream_parse_status=upstream.parse_status, upstream_unavailable_blocks=upstream.excluded_blocks,
        upstream_uncovered_block_ids=upstream.uncovered_block_ids,
        model=client.model, mode=client.mode, usage=usage,
        entity_catalog_model_calls=getattr(getattr(identifier, "entity_catalog", None), "model_calls", 0),
        entity_catalog_usage=getattr(getattr(identifier, "entity_catalog", None), "usage", None),
        model_attempt_count=total_attempts, attempts_with_token_usage=measured_attempts,
        ontology_candidate_count=len(pool["ontology_candidates"]), semantic_link_count=len(pool["semantic_links"]),
        hyperedge_candidate_count=len(pool["hyperedge_candidates"]), unresolved_reference_count=len(pool["unresolved_references"]),
    )
    write_json(directory / "identification_results.json", [item.model_dump(mode="json") for item in ordered])
    for name, value in pool.items():
        write_json(directory / f"{name}.json", value)
    write_json(directory / "identification_report.json", report.model_dump(mode="json"))
    return DocumentIdentification(directory, ordered, report)


def load_processed_document(directory: str | Path) -> ProcessingResult:
    """Load the five artifacts emitted by document.pipeline for independent runs."""
    from pydantic import TypeAdapter

    from document.evidence_index import EvidenceIndex
    from schemas.document import DocumentChunk, DomainAnalysis, DomainProfile, ParsedDocument, ProcessingReport

    path = Path(directory)
    document = ParsedDocument.model_validate_json((path / "parsed_document.json").read_bytes())
    profile = DomainProfile.model_validate_json((path / "domain_profile.json").read_bytes())
    chunks = TypeAdapter(list[DocumentChunk]).validate_json((path / "document_chunks.json").read_bytes())
    evidence = EvidenceIndex.model_validate_json((path / "evidence_index.json").read_bytes())
    report = ProcessingReport.model_validate_json((path / "document_processing_report.json").read_bytes())
    if any(doc_id != document.document_id for doc_id in [evidence.document_id, report.document_id,
                                                       *(chunk.document_id for chunk in chunks)]):
        raise ValueError("文档预处理文件属于不同文档")
    if len(chunks) != report.chunk_count or len({chunk.chunk_id for chunk in chunks}) != len(chunks):
        raise ValueError("预处理分块数量不一致或分块 ID 重复")
    analysis = DomainAnalysis(profile=profile, mode=report.analysis_mode, model=report.model,
                              usage=report.usage, sampled_evidence_refs=profile.evidence_refs)
    return ProcessingResult(path, document, analysis, chunks, evidence, report)
