"""Format-neutral document, model output, and evidence contracts."""

from typing import Literal

from pydantic import Field, PositiveInt

from schemas.common import DataModel, Evidence, Identifier, NonNegativeInteger

BlockType = Literal["paragraph", "heading", "table", "image", "caption", "formula", "unsupported"]
BBox = tuple[float, float, float, float]


class DocumentSource(Evidence):
    evidence_id: Identifier
    page: PositiveInt | None = None
    bbox: BBox | None = None
    paragraph: PositiveInt | None = None
    table: PositiveInt | None = None
    row: PositiveInt | None = None
    column: PositiveInt | None = None
    line_start: PositiveInt | None = None
    line_end: PositiveInt | None = None


class TableCell(DataModel):
    text: str
    source: DocumentSource


class TableData(DataModel):
    rows: list[list[TableCell]]
    header_rows: list[PositiveInt] = Field(default_factory=list)
    header_basis: Literal["explicit", "inferred", "unknown"] = "unknown"


class DocumentBlock(DataModel):
    block_id: Identifier
    document_id: Identifier
    block_type: BlockType
    section_path: list[str]
    content: str
    source: DocumentSource
    order_index: NonNegativeInteger
    parent_block_id: Identifier | None = None
    heading_level: PositiveInt | None = None
    table: TableData | None = None
    asset_ref: str | None = None
    raw_structure: str | None = None
    parse_status: Literal["parsed", "partial", "unparsed"] = "parsed"
    issue: str | None = None
    related_block_ids: list[str] = Field(default_factory=list)
    reference_labels: list[str] = Field(default_factory=list)
    anchor_ids: list[str] = Field(default_factory=list)


class PdfBookmark(DataModel):
    title: Identifier
    level: PositiveInt
    page: PositiveInt | None


class ParsedDocument(DataModel):
    document_id: Identifier
    name: Identifier
    title: Identifier
    title_basis: Literal["metadata", "heading", "filename"]
    file_format: Literal["docx", "pdf", "txt", "markdown"]
    parse_status: Literal["parsed", "partial", "unparsed"]
    blocks: list[DocumentBlock]
    pdf_bookmarks: list[PdfBookmark] = Field(default_factory=list)


class DomainProfile(DataModel):
    industry: list[Identifier]
    domain: list[Identifier]
    document_type: Identifier | None
    summary: Identifier | None
    business_scenarios: list[Identifier]
    core_topics: list[Identifier]
    terminology_context: dict[Identifier, Identifier]
    ontology_scope: Identifier
    uncertainties: list[Identifier]
    evidence_refs: list[Identifier]


class TokenUsage(DataModel):
    input_tokens: NonNegativeInteger | None = None
    output_tokens: NonNegativeInteger | None = None
    total_tokens: NonNegativeInteger | None = None


class DomainAnalysis(DataModel):
    profile: DomainProfile
    mode: Literal["mock", "api"]
    model: Identifier
    usage: TokenUsage | None = None
    sampled_evidence_refs: list[str]


class BlockSlice(DataModel):
    block_id: Identifier
    start: NonNegativeInteger
    end: NonNegativeInteger


class ChunkContext(DataModel):
    heading_refs: list[str]
    related_block_refs: list[str]
    previous_excerpt: str | None = None
    next_excerpt: str | None = None
    table_headers: dict[str, str] = Field(default_factory=dict)


class DocumentChunk(DataModel):
    chunk_id: Identifier
    document_id: Identifier
    section_path: list[str]
    content: str
    block_refs: list[str]
    source_refs: list[str]
    slices: list[BlockSlice]
    previous_chunk_id: Identifier | None = None
    next_chunk_id: Identifier | None = None
    context: ChunkContext
    token_count: NonNegativeInteger
    token_count_kind: Literal["estimated", "exact"]
    exceeds_target: bool


class EvidenceEntry(DataModel):
    block_id: Identifier
    source: DocumentSource
    original_text: str
    chunk_ids: list[str]


class ProcessingReport(DataModel):
    document_id: Identifier
    parse_status: Literal["parsed", "partial", "unparsed"]
    original_block_count: NonNegativeInteger
    parsed_block_ids: list[str]
    issues: dict[str, str]
    chunk_membership: dict[str, list[str]]
    excluded_blocks: dict[str, str]
    uncovered_block_ids: list[str]
    table_block_ids: list[str]
    image_block_ids: list[str]
    chunk_count: NonNegativeInteger
    oversized_chunk_ids: list[str]
    user_scope: str | None
    scope_policy: Identifier
    analysis_mode: Literal["mock", "api"]
    model: Identifier
    usage: TokenUsage | None
