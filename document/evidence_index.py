"""Index blocks and cell evidence, and check coverage by exact character ranges."""

from collections import defaultdict

from pydantic import Field

from schemas.common import DataModel
from schemas.document import DomainAnalysis, DocumentChunk, EvidenceEntry, ParsedDocument, ProcessingReport


class EvidenceIndex(DataModel):
    document_id: str
    by_block: dict[str, str]
    by_evidence: dict[str, EvidenceEntry] = Field(default_factory=dict)
    block_to_chunks: dict[str, list[str]]

    def lookup(self, reference: str) -> EvidenceEntry:
        return self.by_evidence[self.by_block.get(reference, reference)]


def build_evidence_index(document: ParsedDocument, chunks: list[DocumentChunk]) -> EvidenceIndex:
    chunks_by_block = {block.block_id: [] for block in document.blocks}
    chunks_by_evidence = defaultdict(list)
    for chunk in chunks:
        for ref in chunk.block_refs:
            chunks_by_block[ref].append(chunk.chunk_id)
        for ref in chunk.source_refs:
            chunks_by_evidence[ref].append(chunk.chunk_id)

    by_block = {}
    by_evidence = {}
    for block in document.blocks:
        source = block.source
        by_block[block.block_id] = source.evidence_id
        by_evidence[source.evidence_id] = EvidenceEntry(
            block_id=block.block_id, source=source, original_text=block.content,
            chunk_ids=chunks_by_block[block.block_id],
        )
        if block.table is not None:
            for row in block.table.rows:
                for cell in row:
                    ref = cell.source.evidence_id
                    by_evidence[ref] = EvidenceEntry(
                        block_id=block.block_id, source=cell.source, original_text=cell.text, chunk_ids=chunks_by_evidence[ref],
                    )

    return EvidenceIndex(document_id=document.document_id, by_block=by_block,
                         by_evidence=by_evidence, block_to_chunks=chunks_by_block)


def _has_full_coverage(text: str, ranges: list[tuple[int, int]]) -> bool:
    end = 0
    for start, stop in sorted(ranges):
        if text[end:start].strip() or stop > len(text) or stop < start:
            return False
        end = max(end, stop)
    return not text[end:].strip()


def build_report(
    document: ParsedDocument, chunks: list[DocumentChunk], index: EvidenceIndex,
    analysis: DomainAnalysis, user_scope: str | None,
) -> ProcessingReport:
    ranges = defaultdict(list)
    for chunk in chunks:
        for part in chunk.slices:
            ranges[part.block_id].append((part.start, part.end))
    excluded = {
        block.block_id: block.issue or "该块无可作为识别输入的文本"
        for block in document.blocks
        if block.parse_status == "unparsed" or not block.content.strip()
    }
    uncovered = [
        block.block_id for block in document.blocks
        if block.block_id not in excluded and not _has_full_coverage(block.content, ranges[block.block_id])
    ]
    return ProcessingReport(
        document_id=document.document_id, parse_status=document.parse_status,
        original_block_count=len(document.blocks),
        parsed_block_ids=[block.block_id for block in document.blocks if block.parse_status == "parsed"],
        issues={block.block_id: block.issue for block in document.blocks if block.issue},
        chunk_membership=index.block_to_chunks, excluded_blocks=excluded, uncovered_block_ids=uncovered,
        table_block_ids=[block.block_id for block in document.blocks if block.block_type == "table"],
        image_block_ids=[block.block_id for block in document.blocks if block.block_type == "image"],
        chunk_count=len(chunks), oversized_chunk_ids=[chunk.chunk_id for chunk in chunks if chunk.exceeds_target],
        user_scope=user_scope,
        scope_policy="全部可用正文分块；按用户范围进行的语义筛选延后，摘要和模型判断不排除任何正文。",
        analysis_mode=analysis.mode, model=analysis.model, usage=analysis.usage,
    )
