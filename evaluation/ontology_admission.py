"""Offline evidence screening for saved ontology candidates."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from document.evidence_index import EvidenceIndex
from identification.evidence_validator import NORMATIVE
from schemas.candidate import OntologyCandidate
from schemas.common import KnowledgeReference, Unknown
from schemas.document import ParsedDocument

MODAL_REQUIREMENT = re.compile(r"需要|应保持|应配备|建议|允许|\b(?:should|may|recommended)\b", re.I)
CONDITIONAL_RULE = re.compile(r"(?:若|如果|当).+?(?:则|时[，,])|\bif\b.+?\bthen\b", re.I)
NON_ASSERTION = re.compile(r"[?？]|多少.+呢|更接近于|似乎|如同|\b(?:might|seems?)\b", re.I)
HEADINGS = {"heading"}
NON_BODY = HEADINGS | {"caption"}


def _normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _mentions(text, term):
    return bool(term and _normalize(term) in _normalize(text))


def _value(claim):
    return claim.value if claim is not None and not isinstance(claim.value, Unknown) else None


def screen(item, names, index, block_types):
    """Return review reasons. Passing only establishes minimal evidence support."""

    def passages(proofs, excluded=NON_BODY):
        return [
            proof.quote for proof in proofs
            if proof.document_id == index.document_id
            and (entry := index.by_evidence.get(proof.evidence_id)) is not None
            and entry.block_id == proof.block_id
            and proof.quote in entry.original_text
            and block_types[proof.block_id] not in excluded
        ]

    def reference_names(claims):
        return [names[value.root] for claim in claims if isinstance(value := _value(claim), KnowledgeReference)
                and value.root in names]

    def supported_text(claim):
        value = _value(claim)
        return isinstance(value, str) and any(_mentions(text, value) and not NON_ASSERTION.search(text)
                                              for text in passages(claim.evidence))

    kind, details = item.element_type.value, item.semantic_details
    quotes = passages(item.evidence, HEADINGS if kind == "Entity" else NON_BODY)
    if not quotes:
        return ["缺少相应类型可用的正文、表格或术语引文"]

    if kind == "Entity":
        labels = [item.name, *(_value(alias) for alias in item.aliases)]
        return [] if any(_mentions(text, label) for text in quotes for label in labels) else ["原文未定位到名称或别名"]

    if kind == "Attribute":
        owners = reference_names(details.owner_types)
        return [] if any(_mentions(text, owner) and _mentions(text, item.name)
                         for text in quotes for owner in owners) else ["属性名与归属对象缺少共同引文"]

    if kind == "Relation":
        sources, targets = reference_names(details.source_concepts), reference_names(details.target_concepts)
        if not sources or not targets:
            return ["缺少可解析的起点或终点"]
        # Narrow direct-statement check. Passive, implicit and cross-block evidence goes to review.
        direct = [sentence for text in quotes for sentence in re.split(r"(?<=[。！？；;!?])", text)
                  if not NON_ASSERTION.search(sentence)]
        gaps = []
        for source in sources:
            for target in targets:
                ordered = re.compile(".*?".join(re.escape(_normalize(term)) for term in (source, item.name, target)))
                if not any(ordered.search(_normalize(text)) for text in direct):
                    gaps.append(f"{source} / {target}")
        return [f"缺少同一引文中的明确顺向关系：{', '.join(gaps)}"] if gaps else []

    if kind == "State":
        owners = reference_names(details.owner_types)
        values = [_value(claim) for claim in details.state_values if supported_text(claim)]
        return [] if any(not NON_ASSERTION.search(text) and _mentions(text, owner) and _mentions(text, value)
                         for text in quotes for owner in owners for value in values) else ["缺少对象与状态值的共同证据"]

    if kind == "Event":
        mode = _value(details.occurrence_semantics)
        participant = any(_mentions(text, names.get(role.concept_ref.root))
                          for claim in details.participants if (role := _value(claim)) is not None for text in quotes)
        if mode != "type_definition" or not participant or not supported_text(details.event_type):
            return ["缺少有参与对象和原文锚点的事件类型依据"]
        return []

    if kind == "Action":
        actors = reference_names([*details.executor_types, *details.target_types])
        operation = _value(details.operation)
        return [] if supported_text(details.operation) and any(
            _mentions(text, actor) and _mentions(text, operation) for text in quotes for actor in actors
        ) else ["缺少操作及其执行者或作用对象的共同证据"]

    requirement = details.conclusion_or_requirement
    nature = _value(details.constraint_nature)
    predicate = (CONDITIONAL_RULE.search if nature == "inference" else
                 lambda text: NORMATIVE.search(text) or MODAL_REQUIREMENT.search(text))
    supported = _value(requirement) is not None and any(
        predicate(text) and not NON_ASSERTION.search(text) for text in passages(requirement.evidence)
    )
    if not supported or not nature or not (reference_names(details.applies_to) or _value(details.business_scope)):
        return ["缺少原文要求或明确推理结论，以及对应的适用对象或范围"]
    return []


def replay(identification, organization, labels):
    processing = identification.parent.parent
    document = ParsedDocument.model_validate_json((processing / "parsed_document.json").read_text())
    index = EvidenceIndex.model_validate_json((processing / "evidence_index.json").read_text())
    block_types = {block.block_id: block.block_type for block in document.blocks}
    candidates = [
        OntologyCandidate.model_validate({key: value for key, value in row.items() if key != "chunk_id"})
        for row in json.loads((identification / "ontology_candidates.json").read_text())
    ]
    names = {item.candidate_id: item.name for item in candidates}
    outcomes = {}
    for item in candidates:
        reasons = screen(item, names, index, block_types)
        outcomes[item.candidate_id] = {
            "name": item.name, "element": item.element_type.value, "decision": "review" if reasons else "retain",
            "reasons": reasons, "evidence": [proof.model_dump(mode="json") for proof in item.evidence],
        }
    decisions = json.loads((organization / "ambiguity_report.json").read_text())["decisions"]
    affected = sum(any(outcomes.get(pair[side], {}).get("decision") == "review" for side in ("left_id", "right_id"))
                   for pair in decisions)
    annotated = [{**outcomes[row["candidate_id"]], **row} for row in labels["existing_candidates"]]
    comparison = Counter(f'{row["expected"]}->{row["decision"]}' for row in annotated)
    blocks_by_suffix = {block.block_id.rsplit(":", 1)[-1]: block for block in document.blocks}
    coverage_probes = []
    for row in labels["missed_candidates"]:
        block = blocks_by_suffix[row["block_suffix"]]
        if row["quote"] not in block.content:
            raise ValueError(f"覆盖样例的引文和源块不一致：{row['name']}")
        matches = [item.name for item in candidates if item.element_type.value == row["element"] and any(
            _mentions(item.name, term) or any(_mentions(proof.quote, term) for proof in item.evidence)
            for term in row["search_terms"]
        )]
        coverage_probes.append({**row, "block_id": block.block_id,
                                "historical_candidates_with_related_text": matches})
    return {
        "document": document.name, "candidate_count": len(candidates), "provider_calls": 0,
        "screening_by_element": {kind: dict(Counter(item["decision"] for item in outcomes.values()
                                                  if item["element"] == kind))
                                 for kind in ("Entity", "Attribute", "Relation", "State", "Event", "Action", "Rule")},
        "saved_comparisons": len(decisions), "saved_comparisons_touching_review_candidates": affected,
        "annotated_comparison": dict(comparison), "annotated_candidates": annotated, "coverage_probes": coverage_probes,
        "all_candidates": outcomes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identification_run", type=Path)
    parser.add_argument("organization", type=Path)
    parser.add_argument("labels", type=Path)
    args = parser.parse_args()
    report = replay(args.identification_run, args.organization, json.loads(args.labels.read_text()))
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
