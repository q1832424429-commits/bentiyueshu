"""Group natural document units, retaining source slices when subdivision is necessary."""

import re
from collections.abc import Callable

from pydantic import Field

from schemas.common import DataModel, NonNegativeInteger
from schemas.document import BlockSlice, ChunkContext, DocumentChunk, ParsedDocument

SENTENCE_BOUNDARY = re.compile(r"[。！？；]+[”’」』）)]*|[.!?]+(?=\s|$)|\n+")
CONTINUATION = re.compile(r"^[\s>*-]*(?:则|否则|随后|然后|当且仅当|同时|并且|then\b|otherwise\b)", re.I)
OPEN_CONDITION = re.compile(r"(?:[：:,，；;]|条件如下|要求如下)\s*$")


class ChunkConfig(DataModel):
    target_tokens: int = Field(default=3000, ge=16)
    neighbor_chars: NonNegativeInteger = 280


def estimate_tokens(text: str) -> int:
    """Conservative tokenizer-independent estimate for mixed Chinese and Latin text."""
    ascii_count = sum(char.isascii() for char in text)
    return len(text) - ascii_count + (ascii_count + 2) // 3


def _ranges(text, count, target, *, table=False):
    if count(text) <= target:
        return [(0, len(text))]
    if table:
        ends = [match.end() for match in re.finditer(r"\n", text)]
    else:
        ends = [match.end() for match in SENTENCE_BOUNDARY.finditer(text)]
    if not ends or ends[-1] != len(text):
        ends.append(len(text))
    atomic = []
    start = 0
    for end in ends:
        while not table and end - start > 1 and count(text[start:end]) > target:
            low, high = start + 1, end
            while low < high:
                middle = (low + high + 1) // 2
                if count(text[start:middle]) <= target:
                    low = middle
                else:
                    high = middle - 1
            # Prefer word boundaries when an individual sentence must be split.
            split = text.rfind(" ", start + max(1, (low - start) // 2), low) + 1
            split = split if split > start else low
            atomic.append((start, split))
            start = split
        if end > start:
            atomic.append((start, end))
        start = end

    ranges = []
    for start, end in atomic:
        if ranges and count(text[ranges[-1][0]:end]) <= target:
            ranges[-1] = (ranges[-1][0], end)
        else:
            ranges.append((start, end))
    return ranges


def table_row_ranges(block):
    offset = 0
    for row in block.table.rows:
        text = " | ".join(cell.text.replace("\n", " ") for cell in row)
        end = offset + len(text)
        yield offset, end, row
        offset = end + 1


def table_sources(block, start, end):
    if block.table is None:
        return []
    return [
        cell.source.evidence_id for row_start, row_end, row in table_row_ranges(block)
        if start < row_end and end > row_start or row_start == row_end and start <= row_start < end
        for cell in row
    ]


def _heading_ids(block, blocks):
    result = [block.block_id] if block.block_type == "heading" else []
    parent = block.parent_block_id
    while parent:
        ancestor = blocks[parent]
        if ancestor.block_type == "heading":
            result.append(parent)
        parent = ancestor.parent_block_id
    return list(reversed(result))


def chunk_document(
    document: ParsedDocument, config: ChunkConfig | None = None,
    *, token_counter: Callable[[str], int] | None = None,
) -> list[DocumentChunk]:
    config = config or ChunkConfig()
    count = token_counter or estimate_tokens
    target = config.target_tokens
    blocks = {block.block_id: block for block in document.blocks}
    groups = []
    group = []
    current_text = ""
    for block in document.blocks:
        if not block.content.strip() or block.parse_status == "unparsed":
            continue
        for start, end in _ranges(block.content, count, target, table=block.table is not None):
            fragment = block.content[start:end]
            if group:
                previous = group[-1][0]
                candidate = current_text + "\n\n" + fragment
                linked = (
                    previous.block_type == "heading" or block.block_id in previous.related_block_ids
                    or previous.block_id in block.related_block_ids or CONTINUATION.match(fragment)
                    or OPEN_CONDITION.search(current_text)
                )
                budget = target * 5 // 4 if linked and previous is not block else target
                if (previous.section_path != block.section_path or count(candidate) > budget):
                    groups.append(group)
                    group, current_text = [], ""
            group.append((block, start, end))
            current_text = current_text + "\n\n" + fragment if current_text else fragment
    if group:
        groups.append(group)

    chunks = []
    for index, group in enumerate(groups, 1):
        block_refs = list(dict.fromkeys(block.block_id for block, _, _ in group))
        first = group[0][0]
        heading_refs = _heading_ids(first, blocks)
        related = dict.fromkeys(
            ref for block, _, _ in group for ref in block.related_block_ids if ref not in block_refs
        )
        headers = {}
        sources = {}
        for block, start, end in group:
            sources[block.source.evidence_id] = None
            sources.update(dict.fromkeys(table_sources(block, start, end)))
            if block.table:
                lines = block.content.split("\n")
                rows_in_slice = [
                    i for i, (a, b, _) in enumerate(table_row_ranges(block), 1)
                    if start <= a and end >= b
                ]
                missing_headers = [i for i in block.table.header_rows if i not in rows_in_slice]
                if missing_headers:
                    headers[block.block_id] = "\n".join(lines[i - 1] for i in missing_headers)
        content = "\n\n".join(block.content[start:end] for block, start, end in group)
        tokens = count(content)
        chunks.append(DocumentChunk(
            chunk_id=f"{document.document_id}:c{index:05}", document_id=document.document_id,
            section_path=first.section_path, content=content, block_refs=block_refs, source_refs=list(sources),
            slices=[BlockSlice(block_id=block.block_id, start=start, end=end) for block, start, end in group],
            context=ChunkContext(heading_refs=heading_refs, related_block_refs=list(related), table_headers=headers),
            token_count=tokens, token_count_kind="exact" if token_counter is not None else "estimated",
            exceeds_target=tokens > target,
        ))

    for i, chunk in enumerate(chunks):
        if i:
            previous = chunks[i - 1]
            chunk.previous_chunk_id = previous.chunk_id
            if config.neighbor_chars:
                chunk.context.previous_excerpt = previous.content[-config.neighbor_chars:]
        if i + 1 < len(chunks):
            following = chunks[i + 1]
            chunk.next_chunk_id = following.chunk_id
            if config.neighbor_chars:
                chunk.context.next_excerpt = following.content[:config.neighbor_chars]
    return chunks
