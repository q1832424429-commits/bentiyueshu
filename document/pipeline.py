"""Public preprocessing entry point and per-document artifact publishing."""

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from document.analyzer import analyze_document
from document.chunker import ChunkConfig, chunk_document
from document.evidence_index import EvidenceIndex, build_evidence_index, build_report
from document.parser import parse_document
from schemas.document import DomainAnalysis, DocumentChunk, ParsedDocument, ProcessingReport
from services.llm_client import LLMClient, OpenAICompatibleClient


@dataclass(frozen=True)
class ProcessingResult:
    output_directory: Path
    document: ParsedDocument
    analysis: DomainAnalysis
    chunks: list[DocumentChunk]
    evidence_index: EvidenceIndex
    report: ProcessingReport


def _dump(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return [item.model_dump(mode="json") for item in value]


def process_document(
    file_path: str | Path, user_scope: str | None = None, *,
    client: LLMClient | None = None, output_root: str | Path = "outputs",
    chunk_config: ChunkConfig | None = None,
    token_counter: Callable[[str], int] | None = None,
) -> ProcessingResult:
    document = parse_document(file_path)
    scope = (user_scope or "").strip() or None
    analysis = analyze_document(document, client if client is not None else OpenAICompatibleClient.from_env(), scope)
    chunks = chunk_document(document, chunk_config, token_counter=token_counter)
    index = build_evidence_index(document, chunks)
    report = build_report(document, chunks, index, analysis, scope)

    directory = Path(output_root) / document.document_id
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"run-{uuid4().hex}"
    artifacts = {
        "parsed_document.json": document,
        "domain_profile.json": analysis.profile,
        "document_chunks.json": chunks,
        "evidence_index.json": index,
        "document_processing_report.json": report,
    }
    # Stage the full result on the same filesystem before making a run visible.
    with tempfile.TemporaryDirectory(dir=directory, prefix=".staging-") as staging:
        staging_path = Path(staging)
        for name, value in artifacts.items():
            (staging_path / name).write_text(json.dumps(_dump(value), ensure_ascii=False, indent=2), encoding="utf-8")
        staging_path.rename(destination)
    return ProcessingResult(destination, document, analysis, chunks, index, report)
