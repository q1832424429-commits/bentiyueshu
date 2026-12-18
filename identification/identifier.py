"""One unified identification task per chunk, with bounded repair attempts."""

import json

from pydantic import Field

from document.chunker import estimate_tokens
from document.evidence_index import EvidenceIndex
from identification.candidate_pool import namespace_result
from identification.model_response import (
    ResponseError, apply_repairs, prepare_evidence, recover_valid_items, repair_payload, validate_response,
)
from schemas.common import DataModel
from schemas.document import DocumentChunk, DomainProfile
from schemas.identification_result import ChunkOutcome, IdentificationResult, ModelAttempt
from services.llm_client import LLMClient, LLMError, OpenAICompatibleClient
from services.prompt_loader import SPECIFICATION_FILES, load_prompt, log_prompt_request
from services.specification_loader import SpecificationLoader


class IdentificationConfig(DataModel):
    workers: int = Field(default=2, ge=1, le=32)
    repair_retries: int = Field(default=1, ge=0, le=4)
    max_chunk_tokens: int = Field(default=8000, ge=1)
    max_request_tokens: int = Field(default=32000, ge=1)


class ChunkIdentifier:
    def __init__(self, client: LLMClient, config: IdentificationConfig | None = None,
                 specifications: SpecificationLoader | None = None):
        self.client = client
        self.config = config or IdentificationConfig()
        self.recognition_context = (specifications or SpecificationLoader()).build_recognition_context()

    def request_body(self, chunk, profile, evidence, user_scope=None):
        current, catalog, references = prepare_evidence(chunk, evidence)
        context_refs = dict.fromkeys([*chunk.context.heading_refs, *chunk.context.related_block_refs])
        supplemental = chunk.context.model_dump(exclude={"heading_refs", "related_block_refs", "table_headers"}, exclude_none=True)
        supplemental["table_headers"] = list(chunk.context.table_headers.values())
        supplemental["linked_excerpts"] = [evidence.lookup(ref).original_text[:400]
                                            for ref in list(context_refs)[:12] if ref not in chunk.block_refs]
        payload = {
            "document_id": chunk.document_id, "chunk_id": chunk.chunk_id,
            "recognition_context": {key: value for key, value in self.recognition_context.items()
                                    if key not in {"evidence_schema", "instructions"}},
            "domain_profile": profile.model_dump(mode="json", exclude={"evidence_refs"}), "user_scope": user_scope,
            "section_path": chunk.section_path, "current_chunk": current,
            "supplemental_context": supplemental, "evidence_catalog": catalog,
        }
        return payload, references


class OntologyIdentifier(ChunkIdentifier):
    """Keep the original protocol for existing checkpoints and injected clients."""

    def __init__(self, client, config=None, specifications=None):
        super().__init__(client, config, specifications)
        self.guidance = load_prompt("deprecated/ontology_identification.md", legacy=True)
        self.prompt = self.guidance.split("## 证据及引用", 1)[0] + load_prompt(
            "deprecated/ontology_identification_format.md", legacy=True
        )

    @property
    def legacy_prompt(self):
        schema = json.dumps(IdentificationResult.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
        return self.guidance + "\n\n输出 JSON Schema\n" + schema

    def identify(self, chunk: DocumentChunk, profile: DomainProfile, evidence: EvidenceIndex,
                 user_scope: str | None = None) -> ChunkOutcome:
        if chunk.token_count > self.config.max_chunk_tokens:
            return ChunkOutcome(chunk_id=chunk.chunk_id, status="skipped_oversize",
                                error=f"块 Token 数 {chunk.token_count} 超过上限 {self.config.max_chunk_tokens}")
        payload, references = self.request_body(chunk, profile, evidence, user_scope)
        attempts = []
        error = None
        data = None
        item_errors = {}
        for _ in range(self.config.repair_retries + 1):
            request = payload.copy()
            if error is not None:
                request["repair_feedback"] = error
            if item_errors:
                request.update(repair_payload(data, item_errors))
            user = json.dumps(request, ensure_ascii=False, separators=(",", ":"))
            if estimate_tokens(self.prompt) + estimate_tokens(user) > self.config.max_request_tokens:
                error = "估算请求长度超过配置上限，请缩小分块或调整模型窗口配置"
                if not attempts:
                    return ChunkOutcome(chunk_id=chunk.chunk_id, status="skipped_oversize", error=error)
                break
            attempt = ModelAttempt()
            attempts.append(attempt)
            try:
                log_prompt_request(
                    "candidate_extraction_legacy",
                    messages=[{"content": self.prompt}, {"content": user}],
                    prompt_files=["deprecated/ontology_identification.md",
                                  "deprecated/ontology_identification_format.md"],
                    config_files=SPECIFICATION_FILES,
                    chunk_id=chunk.chunk_id,
                )
                completion = self.client.complete_identification(self.prompt, user)
                attempt.raw_output, attempt.usage = completion.text, completion.usage
                output = json.loads(completion.text)
                data = apply_repairs(data, output, item_errors)
            except ValueError:
                error = attempt.error = "模型输出不是可识别的 JSON 候选或修复对象"
                continue
            except LLMError as failure:
                error = attempt.error = str(failure)
                break
            try:
                result = validate_response(data, chunk, evidence, references)
            except ResponseError as failure:
                error = attempt.error = str(failure)
                item_errors = failure.item_errors
            else:
                result, mapping = namespace_result(result)
                return ChunkOutcome(chunk_id=chunk.chunk_id, status="completed", result=result,
                                    id_mapping=mapping, attempts=attempts)
        retained = recover_valid_items(data, chunk, evidence, references, item_errors)
        if retained is not None:
            result, mapping = namespace_result(retained)
            return ChunkOutcome(chunk_id=chunk.chunk_id, status="partial", result=result, id_mapping=mapping,
                                attempts=attempts, error=error)
        return ChunkOutcome(chunk_id=chunk.chunk_id, status="failed", attempts=attempts, error=error)


def create_identifier(client, config=None):
    if isinstance(client, OpenAICompatibleClient):
        from identification.staged import StagedOntologyIdentifier

        return StagedOntologyIdentifier(client, config)
    return OntologyIdentifier(client, config)
