"""Expand local evidence labels and apply narrowly scoped output repairs."""

from collections import Counter, defaultdict

from pydantic import ValidationError

from identification.evidence_validator import IdentificationValidationError, evidence_catalog, validate_result, walk_models
from schemas.common import KnowledgeReference
from schemas.identification_result import RESULT_ITEM_SECTIONS, IdentificationResult

REFERENCE_CLAIM_FIELDS = ("parent_concepts", "owner_types", "source_concepts", "target_concepts",
                          "executor_types", "target_types", "applies_to")


class ResponseError(ValueError):
    def __init__(self, message, item_errors=None):
        super().__init__(message)
        self.item_errors = item_errors or {}


def prepare_evidence(chunk, index):
    entries = evidence_catalog(chunk, index)
    by_evidence = {entry["evidence_id"]: f"E{n}" for n, entry in enumerate(entries, 1)}
    by_block = {ref: f"B{n}" for n, ref in enumerate(chunk.block_refs, 1)}
    spans = defaultdict(list)
    text = []
    offset = 0
    for part in chunk.slices:
        entry = index.lookup(part.block_id)
        label = by_evidence[entry.source.evidence_id]
        prefix = f"\n\n[{label}]\n" if text else f"[{label}]\n"
        passage = entry.original_text[part.start:part.end]
        start = offset + len(prefix)
        offset = start + len(passage)
        spans[label].append([start, offset])
        text.extend((prefix, passage))
    references = {}
    catalog = []
    for entry in entries:
        label = by_evidence[entry["evidence_id"]]
        block = by_block[entry["block_id"]]
        references[label] = (entry["evidence_id"], entry["block_id"], block)
        passage = {"ranges": spans[label]} if label in spans else {"passages": entry["passages"]}
        catalog.append({"evidence_id": label, "block_id": block, "row": entry["row"], "column": entry["column"], **passage})
    return "".join(text) if text else chunk.content, catalog, references


def _expand_quote(value, references, document_id):
    if not isinstance(value, dict):
        return value
    if set(value) == {"ref", "quote"} and isinstance(value["ref"], str) and value["ref"] in references:
        evidence_id, block_id, _ = references[value["ref"]]
        return {"document_id": document_id, "evidence_id": evidence_id, "block_id": block_id, "quote": value["quote"]}
    evidence_label = value.get("evidence_id")
    if (set(value) == {"document_id", "evidence_id", "block_id", "quote"}
            and isinstance(evidence_label, str) and evidence_label in references):
        evidence_id, block_id, block_label = references[evidence_label]
        return {**value, "evidence_id": evidence_id,
                "block_id": block_id if value["block_id"] == block_label else value["block_id"]}
    return value


def _expand(value, references, document_id):
    if isinstance(value, list):
        return [_expand(item, references, document_id) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: [_expand_quote(proof, references, document_id) for proof in item]
            if key == "evidence" and isinstance(item, list) else _expand(item, references, document_id)
            for key, item in value.items()}


def _condition_claims(claims, local_references):
    if not isinstance(claims, list):
        return
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        value = claim.get("value")
        if {"object", "property", "operator", "value", "evidence"} <= claim.keys():
            # Keep an ambiguous comparison as the cited text instead of deriving a type or operator.
            proofs = claim["evidence"]
            first = proofs[0] if isinstance(proofs, list) and proofs else None
            text = first.get("quote") if isinstance(first, dict) else None
            if isinstance(text, str):
                for key in ("object", "property", "operator"):
                    del claim[key]
                claim["value"] = {"status": "pending_formalization", "text": text}
        elif (isinstance(value, dict) and {"object", "property", "operator", "value"} <= value.keys()
              and isinstance(value["value"], str) and value["value"] not in local_references):
            # A bare comparison string can be either a literal or a concept reference.
            # Preserve the cited condition rather than choosing either meaning silently.
            proofs = claim.get("evidence")
            first = proofs[0] if isinstance(proofs, list) and proofs else None
            text = first.get("quote") if isinstance(first, dict) else None
            if isinstance(text, str):
                claim["value"] = {"status": "pending_formalization", "text": text}
        elif isinstance(value, str) and value != "TRUE":
            claim["value"] = {"status": "pending_formalization", "text": value}


def _prepare_candidate_fields(expanded):
    candidates = expanded.get("ontology_candidates")
    if not isinstance(candidates, list):
        candidates = []
    names_by_ref = {item.get("candidate_id"): item.get("name") for item in candidates if isinstance(item, dict)
                    and isinstance(item.get("candidate_id"), str)}
    name_counts = Counter(name for name in names_by_ref.values() if isinstance(name, str))
    local_references = set(names_by_ref) | {name for name, count in name_counts.items() if count == 1}
    for item in candidates:
        if not isinstance(item, dict) or "element_type" not in item:
            continue
        details = item.setdefault("semantic_details", {})
        if not isinstance(details, dict):
            continue
        details.setdefault("kind", item["element_type"])
        for field in (*REFERENCE_CLAIM_FIELDS, "participants"):
            claims = details.get(field)
            for claim in claims if isinstance(claims, list) else ():
                if not isinstance(claim, dict) or not isinstance(claim.get("concept_ref"), str):
                    continue
                ref, value = claim["concept_ref"], claim.get("value")
                if ref not in names_by_ref or value not in (None, ref, names_by_ref[ref]):
                    continue
                if field == "participants":
                    if not isinstance(claim.get("role"), str):
                        continue
                    claim["value"] = {"role": claim.pop("role"), "concept_ref": ref}
                else:
                    claim["value"] = ref
                del claim["concept_ref"]
        for field in ("conditions", "triggers", "preconditions", "exceptions"):
            _condition_claims(details.get(field), local_references)
        transitions = details.get("transitions")
        for transition in transitions if isinstance(transitions, list) else ():
            if isinstance(transition, dict):
                _condition_claims(transition.get("triggers"), local_references)
    edges = expanded.get("hyperedge_candidates")
    for edge in edges if isinstance(edges, list) else ():
        if isinstance(edge, dict):
            _condition_claims(edge.get("condition_candidates"), local_references)


def _resolve_names(result):
    # Resolve exact names only when they unambiguously identify a candidate in this chunk.
    counts = Counter(item.name for item in result.ontology_candidates)
    names = {item.name: item.candidate_id for item in result.ontology_candidates if counts[item.name] == 1}
    identifiers = {item.candidate_id for item in result.ontology_candidates}
    for item in walk_models(result):
        if isinstance(item, KnowledgeReference) and item.root not in identifiers and item.root in names:
            item.root = names[item.root]


def validate_response(data, chunk, index, references):
    if not isinstance(data, dict):
        raise ResponseError("识别响应必须为 JSON 对象")
    expanded = _expand(data, references, chunk.document_id)
    expanded.setdefault("chunk_id", chunk.chunk_id)
    _prepare_candidate_fields(expanded)
    try:
        result = IdentificationResult.model_validate(expanded)
    except ValidationError as failure:
        item_errors = defaultdict(list)
        general_errors = []
        for error in failure.errors(include_url=False, include_context=False, include_input=False):
            path = error["loc"]
            summary = f"{'.'.join(map(str, path)) or 'JSON'}：{error['msg']}"
            if len(path) > 1 and path[0] in RESULT_ITEM_SECTIONS and isinstance(path[1], int):
                item_errors[path[:2]].append(summary)
            else:
                general_errors.append(summary)
        messages = [*general_errors, *(values[0] for values in item_errors.values())]
        raise ResponseError("模型输出未通过 IdentificationResult 校验：" + "。".join(messages[:10]),
                            {key: "。".join(values[:4]) for key, values in item_errors.items()}
                            if not general_errors else None) from None
    _resolve_names(result)
    try:
        validate_result(result, chunk, index)
    except IdentificationValidationError as failure:
        raise ResponseError(str(failure), failure.item_errors) from None
    return result


def repair_payload(data, errors):
    return {
        "repair_items": [{"section": section, "index": ordinal, "item": data[section][ordinal], "error": error}
                         for (section, ordinal), error in errors.items()],
        "retained_candidates": [{key: item[key] for key in ("candidate_id", "name", "element_type") if key in item}
                                for ordinal, item in enumerate(data.get("ontology_candidates", []))
                                if ("ontology_candidates", ordinal) not in errors],
    }


def apply_repairs(previous, output, expected):
    if not isinstance(output, dict):
        return output
    if "repairs" not in output:
        if not expected:
            return output
        replacements = []
        for section, ordinal in expected:
            original = previous[section][ordinal]
            if (isinstance(original, dict) and isinstance(original.get("candidate_id"), str)
                    and isinstance(output.get(section), list)):
                matching = [row for row in output[section] if isinstance(row, dict)
                            and row.get("candidate_id") == original["candidate_id"]]
                if len(matching) == 1:
                    replacements.append({"section": section, "index": ordinal, "item": matching[0]})
        if not replacements:
            return output
        output = {"repairs": replacements}
    if not isinstance(output["repairs"], list) or not expected:
        raise ResponseError("修复响应未包含有效的待修复条目")
    fixed = {key: list(value) if isinstance(value, list) else value for key, value in previous.items()}
    updates = {}
    seen = set()
    duplicates = set()
    for row in output["repairs"]:
        if not isinstance(row, dict) or not {"section", "index", "item"} <= row.keys():
            continue
        section, ordinal = row["section"], row["index"]
        if not isinstance(section, str) or type(ordinal) is not int:
            continue
        key = section, ordinal
        if key in seen:
            duplicates.add(key)
        seen.add(key)
        reason = row.get("reason")
        if key in expected and (isinstance(row["item"], (dict, str)) or
                                row["item"] is None and isinstance(reason, str) and reason.strip()):
            updates[key] = row["item"], reason
    for section, ordinal in sorted(updates.keys() - duplicates, reverse=True):
        item, reason = updates[section, ordinal]
        if item is None:
            del fixed[section][ordinal]
            fixed["uncertainties"].append(f"移除无支持条目 {section}[{ordinal}]：{reason.strip()}")
        else:
            fixed[section][ordinal] = item
    return fixed


def recover_valid_items(data, chunk, index, references, errors):
    while errors:
        data = {section: [value for ordinal, value in enumerate(items) if (section, ordinal) not in errors]
                if section in RESULT_ITEM_SECTIONS and isinstance(items, list) else items
                for section, items in data.items()}
        if not any(data.get(section) for section in RESULT_ITEM_SECTIONS if section != "uncertainties"):
            return None
        try:
            return validate_response(data, chunk, index, references)
        except ResponseError as failure:
            errors = failure.item_errors
    return None
