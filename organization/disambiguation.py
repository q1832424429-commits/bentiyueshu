"""Bounded model batches and resumable, pair-specific semantic decisions."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from document.chunker import estimate_tokens
from identification.evidence_validator import walk_models
from schemas.candidate import EvidenceQuote
from schemas.document import TokenUsage
from schemas.organization import OrganizationIssue, PairDecision
from services.artifacts import write_json
from services.llm_client import LLMError
from services.prompt_loader import load_prompt, log_prompt_request
OUTPUT_TOKENS_PER_PAIR = 52
RETRY_BATCH_SIZE = 24


@dataclass
class AssessmentMetrics:
    model_calls: int = 0
    cache_hits: int = 0
    failed_pairs: int = 0
    usage: Counter = field(default_factory=Counter)

    def record_usage(self, usage: TokenUsage | None):
        if usage is not None:
            self.usage.update(usage.model_dump(exclude_none=True))


class BatchDecision(PairDecision):
    pair_id: str


def _json(value, *, sort_keys=False):
    return json.dumps(value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":"))


def _without_provenance(value, aliases):
    if isinstance(value, dict):
        if {"value", "assertion_kind", "derivation_type"} <= value.keys():
            claim = _without_provenance(value["value"], aliases)
            kind = value["assertion_kind"]
            return claim if kind == "fact" else {"value": claim, "assertion_kind": kind}
        return {key: _without_provenance(item, aliases) for key, item in value.items()
                if key not in {"evidence", "review_status", "candidate_id", "identification_basis", "derivation_type"}
                and item not in (None, [], {})}
    if isinstance(value, list):
        return [_without_provenance(item, aliases) for item in value]
    return aliases.get(value, value) if isinstance(value, str) else value


def _candidate_summary(item, aliases):
    value = _without_provenance(item.model_dump(mode="json"), aliases)
    if "semantic_details" in value:
        value["semantic_details"].pop("kind", None)
    quotes = dict.fromkeys(model.quote[:160] for model in walk_models(item) if isinstance(model, EvidenceQuote))
    value["quotes"] = list(quotes)[:3]
    return value


def _payload(task, summaries, pairs):
    return _json({
        "task": task,
        "candidates": {ref: summaries[ref] for ref in dict.fromkeys(ref for pair in pairs for ref in pair[1:])},
        "pairs": pairs,
    })


def _batches(task, summaries, pairs, input_budget):
    if not pairs:
        return
    payload = _payload(task, summaries, pairs)
    if estimate_tokens(payload) + len(pairs) * OUTPUT_TOKENS_PER_PAIR <= input_budget:
        yield pairs, payload
    elif len(pairs) == 1:
        yield pairs, None
    else:
        middle = len(pairs) // 2
        yield from _batches(task, summaries, pairs[:middle], input_budget)
        yield from _batches(task, summaries, pairs[middle:], input_budget)


def _request(client, prompt, payload, expected, metrics, task):
    metrics.model_calls += 1
    log_prompt_request(task, messages=[{"content": prompt}, {"content": payload}],
                       prompt_files=["concept_disambiguation.md"])
    completion = client.complete(prompt, payload, json_output=True)
    metrics.record_usage(completion.usage)
    try:
        body = json.loads(completion.text)
    except ValueError as error:
        raise LLMError("消歧响应不是有效 JSON") from error
    if not isinstance(body, dict) or not isinstance(body.get("decisions"), list):
        raise LLMError("消歧响应缺少 decisions 列表")
    rows = body["decisions"]
    counts = Counter(row["pair_id"] for row in rows if isinstance(row, dict) and isinstance(row.get("pair_id"), str))
    verified = {}
    for row in rows:
        try:
            result = BatchDecision.model_validate(row)
        except ValidationError:
            continue
        if result.pair_id in expected and counts[result.pair_id] == 1:
            verified[result.pair_id] = PairDecision(judgment=result.judgment, reason=result.reason)
    return verified


def assess_pairs(items, pairs, client, issues, task, *, context_tokens, checkpoint_dir, progress, metrics,
                 concept_names=None):
    if not pairs:
        return []
    if client is None:
        return [PairDecision(judgment="uncertain", reason="未配置语义审核模型") for _ in pairs]

    prompt = load_prompt("concept_disambiguation.md")
    item_refs = [f"c{i + 1}" for i in range(len(items))]
    # Keep referenced roles and endpoints readable even when their candidate is outside the batch.
    aliases = {**(concept_names or {}), **{item.candidate_id: item.name for item in items}}
    in_pairs = {i for pair in pairs for i in pair}
    summaries = {item_refs[i]: _candidate_summary(items[i], aliases) for i in sorted(in_pairs)}
    work = [(f"p{k + 1}", item_refs[i], item_refs[j]) for k, (i, j) in enumerate(pairs)]
    original = {key: (items[i].candidate_id, items[j].candidate_id) for (key, _, _), (i, j) in zip(work, pairs)}
    files = {}
    decisions = {}
    if checkpoint_dir is not None:
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        settings = _json([task, prompt, client.mode, client.model, getattr(client, "url", None)])
        for key, left, right in work:
            contract = _json([original[key], summaries[left], summaries[right]], sort_keys=True)
            fingerprint = hashlib.sha256((settings + contract).encode()).hexdigest()
            files[key] = path = checkpoint_dir / f"{fingerprint}.json"
            if path.is_file():
                try:
                    decisions[key] = PairDecision.model_validate_json(path.read_bytes())
                except (OSError, ValidationError):
                    continue
        metrics.cache_hits += len(decisions)

    label = "概念消歧" if task == "concept_disambiguation" else "超边类型消歧"
    if progress:
        progress(f"{label} {len(decisions)}/{len(pairs)} 对，已恢复 {len(decisions)} 对")
    input_budget = context_tokens - estimate_tokens(prompt)
    errors = {}
    pending = [pair for pair in work if pair[0] not in decisions]
    for retry in (False, True):
        size = RETRY_BATCH_SIZE if retry else max(len(pending), 1)
        for offset in range(0, len(pending), size):
            for batch, payload in _batches(task, summaries, pending[offset:offset + size], input_budget):
                expected = {pair[0] for pair in batch}
                if payload is None:
                    errors.update(dict.fromkeys(expected, "单对候选超过消歧请求预算"))
                    continue
                if progress:
                    progress(f"{label} {len(decisions)}/{len(pairs)} 对，发送 {len(batch)} 对{'补判' if retry else ''}")
                try:
                    verified = _request(client, prompt, payload, expected, metrics, task)
                except LLMError as error:
                    errors.update(dict.fromkeys(expected, str(error)))
                    continue
                for key, decision in verified.items():
                    if key in files:
                        write_json(files[key], decision.model_dump(mode="json"))
                    decisions[key] = decision
                errors.update(dict.fromkeys(expected - verified.keys(), "消歧回复漏项、重复或格式错误"))
                if progress:
                    progress(f"{label} {len(decisions)}/{len(pairs)} 对")
        pending = [pair for pair in pending if pair[0] not in decisions]

    metrics.failed_pairs += len(pending)
    for key, _, _ in pending:
        message = errors[key]
        issues.append(OrganizationIssue(code="semantic_assessment_failed", target_refs=list(original[key]), message=message))
        decisions[key] = PairDecision(judgment="uncertain", reason=message)
    return [decisions[key] for key, _, _ in work]
