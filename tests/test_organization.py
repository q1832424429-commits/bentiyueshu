import json

from document.pipeline import process_document
from identification.pipeline import identify_document
from organization.disambiguation import AssessmentMetrics, assess_pairs
from organization.pipeline import organize_document, write_organization
from services.llm_client import MockLLMClient
from test_document_analyzer import mock_profile
from test_ontology_identifier import candidate, claim, proof, response


def test_normalization_model_merge_remaps_links_and_retains_scope(tmp_path):
    file = tmp_path / "source.md"
    file.write_text("# A\n\n水泵也称泵。\n\n# B\n\n泵的流量用于冷却。", encoding="utf-8")
    processed = process_document(file, client=MockLLMClient(mock_profile), output_root=tmp_path / "outputs")

    def detect(_, user):
        data = json.loads(user)
        out = response(data)
        evidence = proof(data, data["evidence_catalog"][-1])
        if data["section_path"] == ["A"]:
            item = candidate("pump", "Entity", "水泵", evidence)
            item["aliases"] = [claim("泵", evidence)]
            out["ontology_candidates"] = [item]
        else:
            out["ontology_candidates"] = [
                candidate("pump", "Entity", "泵", evidence),
                candidate("rate", "Attribute", "流量", evidence, owner_types=[claim("pump", evidence)]),
            ]
            out["semantic_links"] = [
                {"source_ref": "rate", "target_ref": "pump", "link_type": "attribute_owner",
                 "evidence": [evidence], "derivation_type": "explicit"},
            ]
        return json.dumps(out)

    identified = identify_document(processed, MockLLMClient(detect))
    standalone = organize_document(processed, identified)
    assert len(standalone.concepts) == 3
    assert standalone.report.recall_mode == "lexical"
    def judge(_, user):
        data = json.loads(user)
        if data["task"] == "parent_generalization":
            return '{"proposals":[]}'
        return json.dumps({"decisions": [{"pair_id": key, "judgment": "equivalent", "reason": "原文别名"}
                                         for key, _, _ in data["pairs"]]})

    organized = organize_document(processed, identified, MockLLMClient(judge), semantic_review=True)
    assert len(organized.concepts) == 2
    pump = next(value for value in organized.concepts if value.element_type == "Entity")
    flow = next(value for value in organized.concepts if value.element_type == "Attribute")
    assert len(pump.original_candidate_ids) == len(pump.evidence) == 2
    assert flow.members[0].semantic_details.owner_types[0].value.root == pump.canonical_concept_id
    assert organized.semantic_links[0].target_ref.root == pump.canonical_concept_id
    assert pump.review_status == "pending"
    assert len(list(write_organization(organized, tmp_path / "organization").glob("*.json"))) == 7


def test_same_name_distinct_and_cycle_is_reported(tmp_path):
    file = tmp_path / "source.txt"
    file.write_text("泵指两种不同设备。", encoding="utf-8")
    processed = process_document(file, client=MockLLMClient(mock_profile), output_root=tmp_path / "outputs")

    def detect(_, user):
        data = json.loads(user)
        ev = proof(data)
        out = response(data)
        out["ontology_candidates"] = [candidate("a", "Entity", "泵", ev), candidate("b", "Entity", "泵", ev)]
        out["semantic_links"] = [
            {"source_ref": start, "target_ref": end, "link_type": "subclass_of", "evidence": [ev], "derivation_type": "inferred"}
            for start, end in [("a", "b"), ("b", "a")]
        ]
        return json.dumps(out)

    identified = identify_document(processed, MockLLMClient(detect))

    def judge(_, user):
        data = json.loads(user)
        if data["task"] == "parent_generalization":
            return '{"proposals":[]}'
        return json.dumps({"decisions": [{"pair_id": key, "judgment": "different", "reason": "同名异义"}
                                         for key, _, _ in data["pairs"]]})

    organized = organize_document(processed, identified, MockLLMClient(judge), semantic_review=True)
    assert len(organized.concepts) == 2 and not organized.hierarchy
    assert any(issue.code == "cyclic_hierarchy" for issue in organized.report.issues)


def test_batched_disambiguation_retries_missing_pairs_and_resumes(tmp_path):
    from schemas.candidate import OntologyCandidate

    source = {"document_id": "d", "block_id": "b", "evidence_id": "e", "quote": "有三种泵"}
    items = [OntologyCandidate.model_validate(candidate(f"id{i}", "Entity", f"泵{i}", source)) for i in range(3)]
    requests = []
    messages = []

    def judge(_, user):
        data = json.loads(user)
        requests.append(data)
        if len(requests) == 1:
            return json.dumps({"decisions": [
                {"pair_id": "p2", "judgment": "equivalent", "reason": "有效"},
                {"pair_id": "p1", "judgment": "equivalent", "reason": "重复"},
                {"pair_id": "p1", "judgment": "related", "reason": "重复"},
                {"pair_id": "p99", "judgment": "equivalent", "reason": "未知编号"},
            ]})
        return json.dumps({"decisions": [{"pair_id": key, "judgment": "different", "reason": "复核"}
                                         for key, _, _ in data["pairs"]]})

    issues = []
    mock = MockLLMClient(judge)
    pairs = [(0, 1), (0, 2), (1, 2)]
    metrics = AssessmentMetrics()
    params = dict(context_tokens=32000, checkpoint_dir=tmp_path, progress=messages.append)
    first = assess_pairs(items, pairs, mock, issues, "concept_disambiguation", **params, metrics=metrics)
    assert [item.judgment for item in first] == ["different", "equivalent", "different"]
    assert [len(item["candidates"]) for item in requests] == [3, 3]
    assert [[pair[0] for pair in data["pairs"]] for data in requests] == [["p1", "p2", "p3"], ["p1", "p3"]]
    assert metrics.model_calls == 2 and metrics.failed_pairs == 0 and not issues
    assert any("3/3" in message for message in messages)
    metrics = AssessmentMetrics()
    resumed = assess_pairs(items, pairs, mock, issues, "concept_disambiguation", **params, metrics=metrics)
    assert resumed == first and metrics.model_calls == 0 and metrics.cache_hits == 3
    # The same comparison can have a different wire ID after other pairs have been resolved.
    metrics = AssessmentMetrics()
    subset = assess_pairs(items, [pairs[2]], mock, issues, "concept_disambiguation", **params, metrics=metrics)
    assert subset == first[2:] and metrics.model_calls == 0 and metrics.cache_hits == 1


def test_disambiguation_context_budget_splits_before_the_model_call():
    from schemas.candidate import OntologyCandidate

    proof = {"document_id": "d", "block_id": "b", "evidence_id": "e", "quote": "三种泵"}
    items = [OntologyCandidate.model_validate(candidate(f"id{i}", "Entity", f"泵{i}", proof)) for i in range(3)]
    batches = []

    def respond(system, user):
        task = json.loads(user)
        batches.append(task["pairs"])
        return json.dumps({"decisions": [{"pair_id": pair[0], "judgment": "different", "reason": "功能不同"}
                                         for pair in task["pairs"]]})

    mock = MockLLMClient(respond)
    metrics = AssessmentMetrics()
    decisions = assess_pairs(items, [(0, 1), (0, 2), (1, 2)], mock, [], "concept_disambiguation", context_tokens=650,
                             checkpoint_dir=None, progress=None, metrics=metrics)
    assert [decision.judgment for decision in decisions] == ["different"] * 3
    assert 1 < len(batches) <= 3
    assert sum(map(len, batches)) == 3
