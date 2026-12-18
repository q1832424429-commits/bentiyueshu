"""Turn organized candidate drafts into a traceable typed ontology IR."""

from collections import defaultdict
from uuid import NAMESPACE_URL, uuid5

from construction.definition_review import draft_definitions
from document.pipeline import ProcessingResult
from organization.concept_links import collect_links
from schemas.candidate import RuleCandidateDetails
from schemas.common import ConditionGroup, Evidence, UnstructuredCondition, Unknown
from schemas.hyperedge import ConditionDefinition, HyperedgeType, ParameterDefinition, RoleDefinition
from schemas.ontology_ir import BusinessRule, ConceptDefinition, OntologyAxiom, OntologyConstraint, OntologyIR, RuleConclusion, TerminologyMapping
from schemas.organization import OrganizedOntology
from services.llm_client import LLMClient
from services.specification_loader import SpecificationLoader


def _key(prefix, *fields):
    return prefix + uuid5(NAMESPACE_URL, repr(fields)).hex


def _source(candidate, processed):
    return [
        Evidence(
            origin=candidate.derivation_type, document=processed.document.name,
            locator=processed.evidence_index.lookup(proof.evidence_id).source.locator, excerpt=proof.quote,
        )
        for proof in candidate.evidence
    ]


def _build_hyperedges(organized, processed, version):
    grouped = defaultdict(list)
    for item in organized.hyperedges:
        grouped[item.draft_type_id].append(item.candidate)
    definitions = []
    for type_id, observations in grouped.items():
        roles = defaultdict(list)
        parameters = defaultdict(list)
        conditions = []
        for observation in observations:
            for role in observation.participant_candidates:
                roles[role.role_name].append(role)
            for parameter in observation.parameter_candidates:
                parameters[(parameter.name, parameter.owner_role)].append(parameter)
            for claim in observation.condition_candidates:
                raw = claim.value
                structure = "group" if isinstance(raw, ConditionGroup) else (
                    "condition" if hasattr(raw, "operator") else
                    "unstructured" if hasattr(raw, "text") else "unconditional" if raw == "TRUE" else None
                )
                if structure is not None:
                    conditions.append(ConditionDefinition(
                        condition_id=_key("condition-", observation.candidate_id, len(conditions)),
                        name="观察到的适用条件", definition=getattr(raw, "text", None) or "来自证据的条件结构",
                        allowed_structures=[structure], allowed_operators=[raw.operator] if hasattr(raw, "operator") else None,
                        source=_source(observation, processed), verification_status="pending",
                    ))
        representative = observations[0]
        definitions.append(HyperedgeType(
            type_id=type_id, name=representative.name, definition=representative.definition,
            role_definitions=[
                RoleDefinition(role_id=name, name=name, definition=" / ".join(dict.fromkeys(role.role_semantics for role in members)),
                               allowed_concept_types=sorted({role.concept_ref.root for role in members}),
                               source=[source for role in members for source in _source(role, processed)], verification_status="pending")
                for name, members in roles.items()
            ],
            parameter_definitions=[
                ParameterDefinition(parameter_id=_key("parameter-", type_id, name, owner), name=name, definition=name,
                                    owner_role=owner, attribute_type_ref=next(iter(references)) if len(references) == 1 else None,
                                    source=[source for item in members for source in _source(item, processed)], verification_status="pending")
                for (name, owner), members in parameters.items()
                for references in [{item.attribute_ref.root for item in members if item.attribute_ref}]
            ],
            condition_definitions=conditions, constraints=[], version=version,
            source=[source for member in observations for source in _source(member, processed)], verification_status="pending",
        ))
    return definitions


def _business_rules(concepts):
    rules = []
    for concept in concepts:
        for detail in concept.details:
            if not isinstance(detail, RuleCandidateDetails) or not detail.conclusion_or_requirement                     or not isinstance(detail.conclusion_or_requirement.value, str):
                continue
            conclusion = detail.conclusion_or_requirement
            conditions = [item.value for item in detail.conditions]
            if not conditions:
                condition = Unknown(status="unknown", reason="原文未给出可形式化的条件")
            elif len(conditions) == 1:
                condition = conditions[0]
            else:
                condition = UnstructuredCondition(status="pending_formalization", text="多个条件的组合方式待确认")
            rules.append(BusinessRule(
                rule_id=_key("rule-", concept.concept_id, len(rules)), concept_ref=concept.concept_id, scope=concept.domain_scope,
                condition=condition, exceptions=[item.value for item in detail.exceptions],
                conclusion=RuleConclusion(kind="unformalized", description=conclusion.value),
                source=conclusion.evidence, review_status="pending",
            ))
    return rules


def build_ir(
    organized: OrganizedOntology, processed: ProcessingResult, *, version: str = "0.1.0",
    constraints: tuple[OntologyConstraint, ...] = (), axioms: tuple[OntologyAxiom, ...] = (),
    approved_rules: tuple[BusinessRule, ...] = (), client: LLMClient | None = None,
) -> OntologyIR:
    if organized.report.document_id != processed.document.document_id:
        raise ValueError("语义组织结果与源文档不一致")
    scope = processed.report.user_scope or processed.analysis.profile.ontology_scope
    concept_links = organized.concept_links
    if concept_links is None:
        concept_links = collect_links(organized.concepts, organized.semantic_links, scope)
    parents = defaultdict(list)
    for edge in organized.hierarchy:
        parents[edge.child].append(edge.parent)
    groups = defaultdict(list)
    for concept in organized.concepts:
        representative = concept.members[0]
        item = ConceptDefinition(
            concept_id=concept.canonical_concept_id, element_type=concept.element_type, name=concept.name,
            definition=representative.definition if isinstance(representative.definition, str) else None,
            aliases=concept.aliases, parent_concepts=parents[concept.canonical_concept_id], domain_scope=scope,
            evidence=concept.evidence, derivation_status=representative.derivation_type,
            review_status="pending", version=version, details=[member.semantic_details for member in concept.members],
            entity_catalog_status=("catalog" if any(m.entity_catalog_id for m in concept.members) else "unmapped")
            if organized.report.entity_catalog_enabled and concept.element_type == "Entity" else None,
            type_catalog_status=("catalog" if any(m.type_catalog_id for m in concept.members) else "unmapped")
            if concept.element_type != "Entity" and concept.element_type in organized.report.catalog_elements else None,
        )
        groups[item.element_type].append(item)
    terminology = [
        TerminologyMapping(term=source.term, concept_id=concept.canonical_concept_id, evidence=source.evidence)
        for concept in organized.concepts for member in concept.members for source in member.source_terms
    ]
    notes = draft_definitions([item for group in groups.values() for item in group
                               if not item.deferred_by_catalog], client) if client else []
    for group in groups.values():
        for item in group:
            item.definition = item.type_definition()
    hierarchy = [
        OntologyAxiom(axiom_id=_key("axiom-", edge.child, edge.parent), subject=edge.child,
                      kind="subclass", object=edge.parent, source=edge.evidence, review_status="pending")
        for edge in organized.hierarchy
    ]
    document_id = processed.document.document_id
    proofs = {
        (proof.evidence_id, proof.quote): proof for concept in organized.concepts for proof in concept.evidence
    }
    for item in [*terminology, *concept_links]:
        for proof in item.evidence:
            proofs[proof.evidence_id, proof.quote] = proof
    for edge in organized.hyperedges:
        for proof in edge.candidate.evidence:
            proofs[proof.evidence_id, proof.quote] = proof
    for item in [*constraints, *axioms, *approved_rules]:
        for proof in item.source:
            proofs[proof.evidence_id, proof.quote] = proof
    return OntologyIR(
        ontology_id=_key("ontology-", document_id), ontology_name=processed.document.title,
        namespace=f"https://ontology.example.invalid/{document_id}#", version=version,
        base_spec_version=SpecificationLoader().load_seven_elements().version,
        domain_profile=processed.analysis.profile, scope=scope, entities=groups["Entity"], attributes=groups["Attribute"],
        relations=groups["Relation"], states=groups["State"], events=groups["Event"], actions=groups["Action"],
        rules=groups["Rule"], hyperedge_types=_build_hyperedges(organized, processed, version),
        axioms=hierarchy + list(axioms), constraints=list(constraints),
        business_rules=_business_rules(groups["Rule"]) + list(approved_rules), evidence=list(proofs.values()),
        candidate_mappings=organized.candidate_mapping, unresolved_items=organized.references, review_status="pending",
        terminology_mappings=terminology,
        concept_links=concept_links,
        construction_notes=notes,
    )
