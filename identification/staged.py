"""Extract smaller typed responses and keep the existing candidate pool contract."""

import json
import unicodedata

from pydantic import ValidationError

from document.chunker import estimate_tokens
from identification.candidate_pool import namespace_result
from identification.identifier import ChunkIdentifier
from identification.model_response import validate_response
from schemas.extraction import (EntityResponse, HyperedgeExtraction, LightweightOtherCandidate,
                                OtherElementsRepairResponse, OtherElementsResponse, PropertyRelationResponse,
                                ReuseExtraction, UnresolvedExtraction)
from schemas.identification_result import ChunkOutcome, IdentificationResult, RESULT_ITEM_SECTIONS
from services.instructor_client import extract_structured
from services.llm_client import LLMError
from services.prompt_loader import SPECIFICATION_FILES, load_prompt, load_staged_prompt, staged_prompt_files

STAGES = (
    ("entities", EntityResponse, ("Entity",)),
    ("properties_and_relations", PropertyRelationResponse, ("Attribute", "Relation")),
    ("other_elements", OtherElementsResponse, ("State", "Event", "Action", "Rule")),
)
CANDIDATE_BASIS = "依据当前块证据的候选识别"


def _convert_core(item, kind, fields):
    data = item.model_dump(mode="json", exclude_none=True)
    details = {target: data.pop(field) for field, target in fields.items() if field in data}
    data.update(element_type=kind, identification_basis=CANDIDATE_BASIS, semantic_details=details)
    return data


def _catalog_name(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _apply_catalog(concept, catalog):
    catalog_id = concept.pop("catalog_id", None)
    kind = concept["element_type"]
    entries = [entry for entry in catalog.categories if entry.element_type == kind] if catalog else []
    if catalog_id:
        entry = next((entry for entry in entries if entry.catalog_id == catalog_id), None)
    else:
        name = _catalog_name(concept["name"])
        entry = next((entry for entry in entries if _catalog_name(entry.name) == name), None)
    if entry is None:
        if catalog_id:
            raise ValueError(f"未知实体目录 ID：{catalog_id}")
        return
    original_name = concept["name"]
    if original_name != entry.name:
        proofs = [proof for proof in concept["evidence"] if original_name in proof["quote"]]
        terms = concept.setdefault("source_terms", [])
        if proofs and not any(term["term"] == original_name for term in terms):
            terms.append({"term": original_name, "evidence": proofs})
    concept.update(name=entry.name, definition=entry.definition)
    key = "entity_catalog_id" if kind == "Entity" else "type_catalog_id"
    concept[key] = entry.catalog_id


def _proposal(response, accepted, catalog=None):
    values = response.model_dump(mode="json", exclude_none=True)
    concepts, links = [], []
    if isinstance(response, EntityResponse):
        for item in response.entities:
            concept = _convert_core(item, "Entity", {"parents": "parent_concepts"})
            _apply_catalog(concept, catalog)
            concepts.append(concept)
    else:
        for items, kind, fields, link_fields in (
            (response.attributes, "Attribute", {"owners": "owner_types", "datatype": "datatype", "units": "units"},
             {"owner_types": "attribute_owner"}),
            (response.relations, "Relation", {"sources": "source_concepts", "targets": "target_concepts"},
             {"source_concepts": "relation_source", "target_concepts": "relation_target"}),
        ):
            for item in items:
                concept = _convert_core(item, kind, fields)
                _apply_catalog(concept, catalog)
                concepts.append(concept)
                for field, link_type in link_fields.items():
                    for claim in concept["semantic_details"][field]:
                        links.append(_link(concept, claim, link_type, claim["value"]))
    return {"ontology_candidates": concepts, "semantic_links": links,
            "unresolved_references": values["unresolved_references"], "uncertainties": values["uncertainties"]}


def _link(concept, claim, link_type, target):
    return {"source_ref": concept["candidate_id"], "target_ref": target, "link_type": link_type,
            "evidence": claim["evidence"], "derivation_type": claim["derivation_type"]}


def _check_relation_labels(response, accepted):
    if not isinstance(response, PropertyRelationResponse):
        return
    entity_names = {item.name for item in accepted.ontology_candidates if item.element_type == "Entity"}
    for relation in response.relations:
        # A relation label containing an endpoint is normally a whole statement, not a predicate type.
        if any(len(name) >= 2 and name in relation.name for name in entity_names):
            raise ValueError(f"关系类别须为独立谓词，起点或终点不得拼入名称：{relation.name}")


def _keep_condition_text(claims):
    for claim in claims:
        claim["value"] = {"status": "pending_formalization", "text": claim["value"]}


OTHER_ROW_MODELS = {
    "ontology_candidates": LightweightOtherCandidate,
    "hyperedge_candidates": HyperedgeExtraction,
    "unresolved_references": UnresolvedExtraction,
    "reuse_candidates": ReuseExtraction,
}


def _other_proposal(section, raw, ordinal, accepted, catalog):
    item = OTHER_ROW_MODELS[section].model_validate(raw)
    data = item.model_dump(mode="json", exclude_none=True)
    if section == "ontology_candidates":
        used = {candidate.candidate_id for candidate in accepted.ontology_candidates}
        used.update(edge.candidate_id for edge in accepted.hyperedge_candidates)
        identifier = f"other-{ordinal + 1:04d}"
        while identifier in used:
            identifier += "-new"
        data.update(candidate_id=identifier, identification_basis=CANDIDATE_BASIS,
                    derivation_type="inferred", semantic_details={"kind": data["element_type"]})
        _apply_catalog(data, catalog)
    elif section == "hyperedge_candidates":
        _keep_condition_text(data.get("condition_candidates", []))
    return data


def _validate_other_row(section, raw, ordinal, accepted, chunk, evidence, refs, catalog=None):
    previous = accepted.model_dump(mode="json")
    proposed = _other_proposal(section, raw, ordinal, accepted, catalog)
    combined = {name: previous[name] + ([proposed] if name == section else [])
                for name in RESULT_ITEM_SECTIONS}
    combined["chunk_id"] = chunk.chunk_id
    return validate_response(combined, chunk, evidence, refs)


class StagedOntologyIdentifier(ChunkIdentifier):
    def __init__(self, client, config=None, specifications=None):
        super().__init__(client, config, specifications)
        self.stage_prompts = {phase: load_staged_prompt(phase) for phase, _, _ in STAGES}
        self.entity_catalog = None
        self.reference_prompt = load_prompt("staged_references.md", strip=True)
        self.repair_prompt = load_prompt("staged_other_repair.md", strip=True)
        # This string fingerprints the actual stage contracts for checkpoint compatibility.
        self.prompt = json.dumps({"reference_instructions": self.reference_prompt,
                                  "other_repair": {"instructions": self.repair_prompt,
                                                   "schema": OtherElementsRepairResponse.model_json_schema()},
                                  "stages": {
            phase: {"instructions": self.stage_prompts[phase], "schema": response.model_json_schema()}
            for phase, response, _ in STAGES
        }}, ensure_ascii=False, sort_keys=True)

    def identify(self, chunk, profile, evidence, user_scope=None):
        if chunk.token_count > self.config.max_chunk_tokens:
            return ChunkOutcome(chunk_id=chunk.chunk_id, status="skipped_oversize", error="分块超出识别 Token 上限")
        payload, refs = self.request_body(chunk, profile, evidence, user_scope)
        recognition = payload["recognition_context"]
        context = {key: payload[key] for key in ("user_scope", "section_path", "current_chunk", "supplemental_context")}
        context["domain"] = {"industry": profile.industry, "domain": profile.domain}
        context["ontology_scope"] = profile.ontology_scope
        context["evidence_catalog"] = payload["evidence_catalog"]
        accepted = IdentificationResult(chunk_id=chunk.chunk_id, ontology_candidates=[], semantic_links=[],
                                        unresolved_references=[], hyperedge_candidates=[], uncertainties=[])
        attempts, failures = [], []

        def merge(response):
            _check_relation_labels(response, accepted)
            previous = accepted.model_dump(mode="json")
            proposed = _proposal(response, accepted, self.entity_catalog)
            combined = {section: previous[section] + proposed.get(section, []) for section in RESULT_ITEM_SECTIONS}
            combined["chunk_id"] = chunk.chunk_id
            return validate_response(combined, chunk, evidence, refs)

        for phase, model, elements in STAGES:
            request = {**context, "element_boundaries": {name: recognition["elements"][name] for name in elements}}
            include_references = bool(accepted.ontology_candidates)
            if accepted.ontology_candidates:
                request["accepted_concepts"] = [{"candidate_id": item.candidate_id, "name": item.name,
                                                 "element_type": item.element_type}
                                                for item in accepted.ontology_candidates]
            if self.entity_catalog:
                entries = [
                    {"catalog_id": entry.catalog_id, "element_type": entry.element_type,
                     "name": entry.name, "definition": entry.definition, "parent_id": entry.parent_id}
                    for entry in self.entity_catalog.categories if entry.element_type in elements
                ]
                if entries:
                    request["entity_catalog" if phase == "entities" else "type_catalog"] = entries
            if phase == "other_elements":
                request["hyperedge_principles"] = recognition["hyperedge"]["principles"]
            system = self.stage_prompts[phase] + (self.reference_prompt if include_references else "")
            user = json.dumps(request, ensure_ascii=False, separators=(",", ":"))
            schema = json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2)
            if sum(map(estimate_tokens, (system, user, schema))) > self.config.max_request_tokens:
                failures.append(f"{phase}：首轮输入及输出结构超出估算请求预算")
                continue
            if phase == "other_elements":
                accepted, errors = self._extract_other_items(
                    chunk, evidence, refs, request, system, user, accepted, attempts,
                    staged_prompt_files(phase, include_references=include_references),
                )
                failures.extend(errors)
                continue
            try:
                response = extract_structured(self.client, system=system, user=user, response_model=model,
                                              validate_pass=merge, attempts=attempts, phase=phase,
                                              retries=self.config.repair_retries,
                                              max_request_tokens=self.config.max_request_tokens,
                                              chunk_id=chunk.chunk_id,
                                              prompt_files=staged_prompt_files(phase, include_references=include_references),
                                              config_files=SPECIFICATION_FILES)
                accepted = merge(response)
            except LLMError as error:
                failures.append(str(error))
        if failures and not any(getattr(accepted, section) for section in RESULT_ITEM_SECTIONS if section != "uncertainties"):
            return ChunkOutcome(chunk_id=chunk.chunk_id, status="failed" if attempts else "skipped_oversize",
                                error="。".join(failures), attempts=attempts)
        result, mapping = namespace_result(accepted)
        return ChunkOutcome(chunk_id=chunk.chunk_id, status="partial" if failures else "completed", result=result,
                            id_mapping=mapping, attempts=attempts, error="。".join(failures) if failures else None)

    def _extract_other_items(self, chunk, evidence, refs, request, system, user, accepted, attempts, prompt_files):
        try:
            response = extract_structured(
                self.client, system=system, user=user, response_model=OtherElementsResponse,
                validate_pass=lambda _: None, attempts=attempts, phase="other_elements", retries=0,
                max_request_tokens=self.config.max_request_tokens, chunk_id=chunk.chunk_id,
                prompt_files=prompt_files, config_files=SPECIFICATION_FILES,
            )
        except LLMError as error:
            return accepted, [str(error)]

        pending = {}
        for section in OTHER_ROW_MODELS:
            for ordinal, raw in enumerate(getattr(response, section)):
                try:
                    accepted = _validate_other_row(section, raw, ordinal, accepted, chunk, evidence, refs, self.entity_catalog)
                except (ValidationError, ValueError) as error:
                    pending[section, ordinal] = (raw, str(error))
        accepted.uncertainties.extend(response.uncertainties)
        if pending:
            attempts[-1].error = "；".join(f"{section}[{ordinal}]：{error}" for
                                         (section, ordinal), (_, error) in pending.items())

        for _ in range(self.config.repair_retries):
            if not pending:
                break
            repair_system = self.repair_prompt
            repair_request = {
                "ontology_scope": request["ontology_scope"],
                "current_chunk": request["current_chunk"],
                "type_catalog": request.get("type_catalog", []),
                "evidence_catalog": request["evidence_catalog"],
                "accepted_concepts": [
                    {"candidate_id": item.candidate_id, "element_type": item.element_type, "name": item.name}
                    for item in accepted.ontology_candidates
                ],
                "repair_items": [
                    {"section": section, "index": ordinal, "item": raw, "error": error}
                    for (section, ordinal), (raw, error) in pending.items()
                ],
            }
            repair_user = json.dumps(repair_request, ensure_ascii=False, separators=(",", ":"))
            repair_schema = json.dumps(OtherElementsRepairResponse.model_json_schema(), ensure_ascii=False)
            if sum(map(estimate_tokens, (repair_system, repair_user, repair_schema))) > self.config.max_request_tokens:
                break
            try:
                repaired = extract_structured(
                    self.client, system=repair_system, user=repair_user,
                    response_model=OtherElementsRepairResponse, validate_pass=lambda _: None,
                    attempts=attempts, phase="other_elements", retries=0,
                    max_request_tokens=self.config.max_request_tokens, chunk_id=chunk.chunk_id,
                    prompt_files=["staged_other_repair.md"], config_files=SPECIFICATION_FILES,
                )
            except LLMError:
                break
            next_pending = dict(pending)
            seen = set()
            for repair in repaired.repairs:
                key = repair.section, repair.index
                if key not in pending or key in seen:
                    continue
                seen.add(key)
                if repair.item is None:
                    if repair.reason:
                        accepted.uncertainties.append(f"移除无支持条目 {key[0]}[{key[1]}]：{repair.reason}")
                        del next_pending[key]
                    continue
                try:
                    accepted = _validate_other_row(key[0], repair.item, key[1], accepted, chunk, evidence, refs, self.entity_catalog)
                except (ValidationError, ValueError) as error:
                    next_pending[key] = (repair.item, str(error))
                else:
                    del next_pending[key]
            pending = next_pending
        errors = [f"other_elements.{section}[{ordinal}]：{error}"
                  for (section, ordinal), (_, error) in pending.items()]
        return accepted, errors
