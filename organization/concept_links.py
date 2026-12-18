"""Collect known concept links and propose missing action and rule links."""

import json
from collections import defaultdict
from typing import get_args

from pydantic import Field, SkipValidation, ValidationError

from document.chunker import estimate_tokens
from identification.evidence_validator import evidence_catalog
from schemas.candidate import CandidateParticipation, EvidenceQuote
from schemas.common import DataModel, Identifier, KnowledgeReference
from schemas.concept_links import LINK_ENDPOINTS, ConceptLink, SupplementLinkType
from schemas.extraction import RequiredEvidence
from schemas.organization import OrganizationIssue
from services.llm_client import LLMError
from services.prompt_loader import load_prompt, log_prompt_request


DETAIL_ROLES = {
    "Attribute": (("owner_types", "attribute_owner"),),
    "Relation": (("source_concepts", "relation_source"), ("target_concepts", "relation_target")),
    "State": (("owner_types", "state_owner"),),
    "Event": (("participants", "event_participant"),),
    "Action": (("executor_types", "action_executor"), ("target_types", "action_target")),
    "Rule": (("applies_to", "rule_applies_to"),),
}


class LinkProposal(DataModel):
    context_id: Identifier
    source_ref: Identifier
    target_ref: Identifier
    link_type: SupplementLinkType
    evidence: RequiredEvidence = Field(description="原文证据编号和逐字引文")


class LinkProposals(DataModel):
    links: list[SkipValidation[LinkProposal]]


def merge_links(links):
    merged = {}
    for link in links:
        key = (link.source_ref.root, link.link_type, link.target_ref.root, link.role, link.scope)
        previous = merged.get(key)
        if previous is None:
            merged[key] = link
            continue
        proofs = {(proof.document_id, proof.evidence_id, proof.quote): proof
                  for proof in [*previous.evidence, *link.evidence]}
        merged[key] = previous.model_copy(update={"evidence": list(proofs.values())})
    return list(merged.values())


def collect_links(concepts, links, scope):
    """Reuse remapped candidate links and claims, including in old organization artifacts."""
    collected = [
        ConceptLink(source_ref=link.source_ref, target_ref=link.target_ref, link_type=link.link_type,
                    role=link.role, scope=scope, evidence=link.evidence, derivation_type=link.derivation_type,
                    review_status=link.review_status)
        for link in links if link.link_type in LINK_ENDPOINTS
    ]
    for concept in concepts:
        for member in concept.members:
            for field, link_type in DETAIL_ROLES.get(concept.element_type, ()):
                for claim in getattr(member.semantic_details, field):
                    reference, role = claim.value, None
                    if isinstance(reference, CandidateParticipation):
                        reference, role = reference.concept_ref, reference.role
                    if isinstance(reference, KnowledgeReference):
                        collected.append(ConceptLink(
                            source_ref=concept.canonical_concept_id, target_ref=reference, link_type=link_type,
                            role=role, scope=scope, evidence=claim.evidence, derivation_type=claim.derivation_type,
                        ))
    return merge_links(collected)


def _contexts(processed, concepts, chunk_by_id, links):
    local = defaultdict(set)
    known_links = defaultdict(list)
    by_id = {item.canonical_concept_id: item for item in concepts}
    terms = {}
    for item in concepts:
        ref = item.canonical_concept_id
        terms[ref] = {item.name, *item.aliases, *(term.term for member in item.members for term in member.source_terms)}
        for candidate_id in item.original_candidate_ids:
            if candidate_id in chunk_by_id:
                local[chunk_by_id[candidate_id]].add(ref)
    for link in links:
        known_links[link.source_ref.root].append([link.link_type, link.target_ref.root])
    supplements = get_args(SupplementLinkType)
    for chunk in processed.chunks:
        sources = {ref for ref in local[chunk.chunk_id] if by_id[ref].element_type in {"Action", "Rule"}}
        if not sources:
            continue
        excerpts = evidence_catalog(chunk, processed.evidence_index)
        text = "\n".join(part for entry in excerpts for part in entry["passages"]).casefold()
        nearby = local[chunk.chunk_id] | local[chunk.previous_chunk_id] | local[chunk.next_chunk_id]
        nearby.update(ref for ref, names in terms.items() if any(term.casefold() in text for term in names))
        allowed_targets = set()
        for source in sources:
            kinds = set().union(*(LINK_ENDPOINTS[role][1] for role in supplements
                                  if LINK_ENDPOINTS[role][0] == by_id[source].element_type))
            allowed_targets.update(ref for ref in nearby - {source} if by_id[ref].element_type in kinds)
        if not allowed_targets or not excerpts:
            continue
        context = {"context_id": chunk.chunk_id, "section_path": chunk.section_path,
                   "source_refs": sorted(sources), "target_refs": sorted(allowed_targets),
                   "known_links": {ref: known_links[ref] for ref in sorted(sources) if known_links[ref]},
                   "concepts": {}, "passages": []}
        for ref in sorted(sources | allowed_targets):
            item = by_id[ref]
            definition = item.members[0].definition
            context["concepts"][ref] = {
                "name": item.name, "element_type": item.element_type,
                "definition": definition[:240] if isinstance(definition, str) else None,
                "terms_in_text": sorted(term for term in terms[ref] if term.casefold() in text)[:12],
            }
        for number, entry in enumerate(excerpts, 1):
            context["passages"].append({"ref": f"E{number}", **entry})
        yield context


def _request_text(scope, contexts):
    return json.dumps({"task": "concept_link_supplement", "scope": scope, "contexts": contexts},
                      ensure_ascii=False, separators=(",", ":"))


def _ground(row, contexts, registry, document_id, scope):
    context = contexts.get(row.context_id)
    if (context is None or row.source_ref not in context["source_refs"] or
            row.target_ref not in context["target_refs"] or row.source_ref == row.target_ref):
        raise ValueError("关联超出本次请求的概念或证据范围")
    passages = {part["ref"]: part for part in context["passages"]}
    evidence = []
    for proof in row.evidence:
        passage = passages.get(proof.ref)
        if passage is None or not any(proof.quote in text for text in passage["passages"]):
            raise ValueError("关联引文与当前原文片段不匹配")
        evidence.append(EvidenceQuote(document_id=document_id, block_id=passage["block_id"],
                                      evidence_id=passage["evidence_id"], quote=proof.quote))
    link = ConceptLink(source_ref=row.source_ref, target_ref=row.target_ref, link_type=row.link_type,
                       scope=scope, evidence=evidence, derivation_type="inferred")
    link.validate_endpoints(registry)
    return link


def supplement_links(processed, concepts, chunk_by_id, existing, scope, client, issues, metrics, context_tokens):
    if client is None:
        return existing
    filename = "concept_link_supplement.md"
    system = load_prompt(filename) + "\n" + json.dumps(LinkProposals.model_json_schema(), ensure_ascii=False)
    registry = {item.canonical_concept_id: item.element_type for item in concepts}
    additions = []

    def request(batch):
        user = _request_text(scope, batch)
        contexts = {item["context_id"]: item for item in batch}
        metrics.model_calls += 1
        log_prompt_request("concept_link_supplement", messages=[{"content": system}, {"content": user}],
                           prompt_files=[filename])
        try:
            completion = client.complete(system, user, json_output=True)
            metrics.record_usage(completion.usage)
            output = client.validate_completion(completion, LinkProposals)
        except (LLMError, ValueError) as error:
            issues.append(OrganizationIssue(code="concept_link_supplement_failed", target_refs=list(contexts),
                                            message=str(error)))
            return
        for raw in output.links:
            try:
                row = LinkProposal.model_validate(raw)
                additions.append(_ground(row, contexts, registry, processed.document.document_id, scope))
            except (ValidationError, ValueError) as error:
                issues.append(OrganizationIssue(code="invalid_concept_link", target_refs=list(contexts),
                                                message=str(error)))

    budget = context_tokens - estimate_tokens(system) - 512
    batch = []
    for context in _contexts(processed, concepts, chunk_by_id, existing):
        if estimate_tokens(_request_text(scope, [context])) > budget:
            issues.append(OrganizationIssue(code="concept_link_budget", target_refs=[context["context_id"]],
                                            message="分块关联输入超出请求预算"))
            continue
        if batch and estimate_tokens(_request_text(scope, [*batch, context])) > budget:
            request(batch)
            batch = []
        batch.append(context)
    if batch:
        request(batch)
    return merge_links([*existing, *additions])
