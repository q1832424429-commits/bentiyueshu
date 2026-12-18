import pytest
from pydantic import ValidationError

from schemas.candidate import Claim, OntologyCandidate
from schemas.common import SevenElement, Unknown


def test_all_seven_have_typed_concept_details():
    evidence = [{"document_id": "doc", "block_id": "block", "evidence_id": "ref", "quote": "原文"}]
    for element in SevenElement:
        model = OntologyCandidate.model_validate({
            "candidate_id": "local", "element_type": element.value, "name": "候选概念",
            "definition": {"status": "unknown"}, "identification_basis": "原文包含相关术语",
            "semantic_details": {"kind": element.value}, "evidence": evidence, "derivation_type": "inferred",
        })
        assert model.semantic_details.__class__.__name__ == f"{element.value}CandidateDetails"
        assert isinstance(model.definition, Unknown)
        assert model.review_status == "pending"
    payload = model.model_dump(mode="json")
    payload["element_type"] = "Attribute"
    with pytest.raises(ValidationError, match="must match"):
        OntologyCandidate.model_validate(payload)
    payload["element_type"] = "Rule"
    payload["review_status"] = "confirmed"
    with pytest.raises(ValidationError):
        OntologyCandidate.model_validate(payload)


def test_known_claim_needs_provenance_but_explicit_unknown_is_allowed():
    assert isinstance(Claim[str].model_validate({
        "value": {"status": "unknown"}, "assertion_kind": {"status": "unknown"},
    }).value, Unknown)
    with pytest.raises(ValidationError, match="require derivation_type and evidence"):
        Claim[str].model_validate({"value": "额定温度", "assertion_kind": "design"})
