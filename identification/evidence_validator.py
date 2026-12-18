"""Check quoted evidence, graph references, and conservative candidate safeguards."""

import re
from collections import defaultdict
from collections.abc import Iterator

from pydantic import BaseModel

from document.evidence_index import EvidenceIndex
from schemas.candidate import EvidenceQuote, EventCandidateDetails, RuleCandidateDetails
from schemas.common import AssertionKind, KnowledgeReference
from schemas.document import DocumentChunk
from schemas.identification_result import RESULT_ITEM_SECTIONS, IdentificationResult

CONDITIONAL = re.compile(r"^(?:若|如果|一旦|假如|当.+?时|if\b|when\b|in case\b)", re.I | re.S)
NORMATIVE = re.compile(r"必须|不得|应当|应按|不应|严禁|禁止|规定|须|应至少|应不超过|\b(?:shall|must|required|prohibited)\b", re.I)
NUMERIC = re.compile(r"(?<![0-9A-Za-z.])[+-]?\d+(?:\.\d+)?|[+-]?\d+(?:\.\d+)?(?=\s*[%°℃])")


class IdentificationValidationError(ValueError):
    """A structurally valid candidate lacks resolvable evidence or references."""

    def __init__(self, message, item_errors=None):
        super().__init__(message)
        self.item_errors = item_errors or {}


def walk_models(value) -> Iterator[BaseModel]:
    if isinstance(value, BaseModel):
        yield value
        for field_value in vars(value).values():
            yield from walk_models(field_value)
    elif isinstance(value, list):
        for item in value:
            yield from walk_models(item)


def _anchors(chunk: DocumentChunk, index: EvidenceIndex) -> dict[str, list[str]]:
    passages = defaultdict(list)
    for part in chunk.slices:
        entry = index.lookup(part.block_id)
        passages[entry.source.evidence_id].append(entry.original_text[part.start:part.end])
    for ref in chunk.source_refs:
        entry = index.lookup(ref)
        if entry.source.row is not None and entry.source.column is not None and ref not in passages:
            passages[ref].append(entry.original_text)
    return dict(passages)


def evidence_catalog(chunk: DocumentChunk, index: EvidenceIndex) -> list[dict]:
    return [
        {"evidence_id": ref, "block_id": entry.block_id, "locator": entry.source.locator,
         "row": entry.source.row, "column": entry.source.column, "passages": passages}
        for ref, passages in _anchors(chunk, index).items()
        for entry in [index.lookup(ref)]
    ]


def _check_quote(quote: EvidenceQuote, chunk: DocumentChunk, index: EvidenceIndex, passages: dict) -> None:
    if quote.document_id != chunk.document_id or quote.document_id != index.document_id:
        raise IdentificationValidationError("证据 document_id 与当前文档不匹配")
    if quote.evidence_id not in passages or quote.block_id not in chunk.block_refs:
        raise IdentificationValidationError("证据 ID 或文档块 ID 不属于当前块")
    entry = index.lookup(quote.evidence_id)
    if entry.block_id != quote.block_id:
        raise IdentificationValidationError("证据与文档块对应关系不匹配")
    if not any(quote.quote in passage for passage in passages[quote.evidence_id]):
        raise IdentificationValidationError("引用文字与当前原文片段或表格单元格不匹配")


def _check_claims(details) -> None:
    if isinstance(details, EventCandidateDetails):
        claim = details.occurrence_semantics
        if claim and claim.value == "observed":
            if claim.assertion_kind != AssertionKind.FACT or all(CONDITIONAL.match(item.quote) for item in claim.evidence):
                raise IdentificationValidationError("条件性或非事实陈述不能标记为实际发生")
    if isinstance(details, RuleCandidateDetails):
        claim = details.conclusion_or_requirement
        nature = details.constraint_nature
        if (claim and isinstance(claim.value, str) and nature
                and isinstance(nature.value, str) and nature.value in {"mandatory", "prohibited"}):
            numbers = NUMERIC.findall(claim.value)
            normative_numbers = {number for item in claim.evidence if NORMATIVE.search(item.quote)
                                 for number in NUMERIC.findall(item.quote)}
            if numbers and (claim.assertion_kind != AssertionKind.REQUIREMENT or
                            not set(numbers).issubset(normative_numbers)):
                raise IdentificationValidationError("数值强制要求需要含该数值的原文规范证据，不能由实例泛化")


def _validate_item(section, value, chunk, index, anchors, element_by_id):
    for item in walk_models(value):
        if isinstance(item, EvidenceQuote):
            _check_quote(item, chunk, index, anchors)
        elif isinstance(item, KnowledgeReference) and item.root not in element_by_id:
            raise IdentificationValidationError("候选引用不存在；跨块原名称应放入 unresolved_references")
    if section == "semantic_links":
        prefix = value.link_type.split("_", 1)[0]
        if prefix in {"attribute", "relation", "state", "event", "action", "rule"}:
            if element_by_id[value.source_ref.root].lower() != prefix:
                raise IdentificationValidationError("候选关联的起点与关联类型不匹配")
    elif section == "reuse_candidates" and element_by_id[value.concept_ref.root] not in {"Event", "Action", "Rule"}:
        raise IdentificationValidationError("复用对象应为 Event、Action 或 Rule 候选")
    elif section == "ontology_candidates":
        _check_claims(value.semantic_details)
    elif section == "hyperedge_candidates":
        if not any(sum(
            any(proof.block_id == anchor.block_id and proof.quote in anchor.quote for proof in participant.evidence)
            for participant in value.participant_candidates
        ) >= 2 for anchor in value.evidence):
            raise IdentificationValidationError("超边参与对象缺少共同的原文语义片段")
        for parameter in value.parameter_candidates:
            if parameter.attribute_ref and element_by_id[parameter.attribute_ref.root] != "Attribute":
                raise IdentificationValidationError("超边参数 attribute_ref 应引用 Attribute 候选")


def validate_result(result: IdentificationResult, chunk: DocumentChunk, index: EvidenceIndex) -> None:
    if result.chunk_id != chunk.chunk_id:
        raise IdentificationValidationError("输出 chunk_id 与识别任务不匹配")
    element_by_id = {item.candidate_id: item.element_type for item in result.ontology_candidates}
    ids = [item.candidate_id for item in [*result.ontology_candidates, *result.hyperedge_candidates]]
    if len(ids) != len(set(ids)):
        raise IdentificationValidationError("块内候选 ID 重复")
    anchors = _anchors(chunk, index)
    errors = {}
    for section in RESULT_ITEM_SECTIONS:
        for ordinal, item in enumerate(getattr(result, section)):
            try:
                _validate_item(section, item, chunk, index, anchors, element_by_id)
            except IdentificationValidationError as error:
                errors[section, ordinal] = str(error)
    if errors:
        raise IdentificationValidationError(next(iter(errors.values())), errors)
