"""Bounded evidence-based drafting through the existing model client."""

import json

from pydantic import Field

from schemas.common import DataModel, Identifier
from schemas.ontology_ir import ConceptDefinition
from services.llm_client import LLMClient, LLMError
from services.prompt_loader import load_prompt, log_prompt_request


class DefinitionProposal(DataModel):
    concept_id: Identifier
    definition: Identifier
    basis: Identifier
    evidence_ids: list[Identifier] = Field(min_length=1)


class DefinitionProposals(DataModel):
    proposals: list[DefinitionProposal]


def draft_definitions(concepts: list[ConceptDefinition], client: LLMClient) -> list[str]:
    notes = []
    prompt = load_prompt("ontology_construction.md")
    schema = DefinitionProposals.model_json_schema()
    for start in range(0, len(concepts), 8):
        batch = {concept.concept_id: concept for concept in concepts[start:start + 8]}
        inputs = [{
            "concept_id": concept.concept_id, "name": concept.name, "element_type": concept.element_type.value,
            "definition": concept.definition, "scope": concept.domain_scope,
            "evidence": [{"id": ev.evidence_id, "quote": ev.quote[:750]} for ev in concept.evidence[:6]],
        } for concept in batch.values()]
        try:
            user = json.dumps({"task": "construction_definitions", "concepts": inputs, "schema": schema},
                              ensure_ascii=False)
            log_prompt_request("construction_definitions", messages=[{"content": prompt}, {"content": user}],
                               prompt_files=["ontology_construction.md"])
            response = client.complete_definition(prompt, user)
            proposals = client.validate_completion(response, DefinitionProposals)
        except LLMError as error:
            notes.append(f"专业定义批次 {start // 8 + 1} 未更新，保留候选草稿。{error}")
            continue
        supplied = {row["concept_id"]: {ev["id"] for ev in row["evidence"]} for row in inputs}
        updated = set()
        for item in proposals.proposals:
            concept = batch.get(item.concept_id)
            if (concept is None or item.concept_id in updated or not set(item.evidence_ids) <= supplied[item.concept_id]):
                notes.append(f"忽略概念 {item.concept_id} 的无效定义建议或证据")
                continue
            concept.definition = item.definition
            concept.definition_basis = item.basis
            concept.derivation_status = "inferred"
            updated.add(item.concept_id)
    return notes
