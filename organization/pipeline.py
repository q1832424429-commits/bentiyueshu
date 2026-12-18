"""Organize candidate concepts, their evidence, and draft semantic relationships."""

import json
import math
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import networkx as nx
from pydantic import TypeAdapter

from document.pipeline import ProcessingResult
from identification.evidence_validator import walk_models
from identification.pipeline import DocumentIdentification
from organization.concept_links import collect_links, supplement_links
from organization.disambiguation import AssessmentMetrics, assess_pairs
from schemas.candidate import EvidenceQuote, OntologyCandidate
from schemas.common import KnowledgeReference
from schemas.document import TokenUsage
from schemas.identification_result import ChunkOutcome, IdentificationReport, IdentificationResult
from schemas.organization import (
    CanonicalConcept, HierarchyEdge, OrganizationIssue, OrganizationReport, OrganizedHyperedge,
    OrganizedOntology, PairRecord, ParentProposals, ReferenceReview,
)
from services.embedding_client import Embedding, EmbeddingBatch
from services.llm_client import LLMClient, LLMError
from services.prompt_loader import load_prompt, log_prompt_request

Supplement = Callable[[tuple[str, ...]], list[IdentificationResult]]


def normalize_name(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _id(prefix, ids):
    return prefix + uuid5(NAMESPACE_URL, json.dumps(sorted(ids), ensure_ascii=False)).hex


def _aliases(item):
    return [alias.value for alias in item.aliases if isinstance(alias.value, str)]


def _evidence(items):
    return list({
        (proof.evidence_id, proof.quote): proof for item in items for proof in item.evidence
    }.values())


def _pair_score(left, right):
    left_names = {normalize_name(name) for name in [left.name, *_aliases(left)]}
    right_names = {normalize_name(name) for name in [right.name, *_aliases(right)]}
    if left_names & right_names:
        return 1.0
    names = max(SequenceMatcher(None, a, b).ratio() for a in left_names for b in right_names)
    left_def = normalize_name(left.definition) if isinstance(left.definition, str) else ""
    right_def = normalize_name(right.definition) if isinstance(right.definition, str) else ""
    definitions = SequenceMatcher(None, left_def, right_def).ratio() if left_def and right_def else 0
    return max(names, 0.90 * definitions)


def _normalized_embeddings(concepts, embedding):
    descriptions = [" ".join([item.name, *_aliases(item), item.definition if isinstance(item.definition, str) else ""])
                    for item in concepts]
    batch = embedding(descriptions)
    dense = batch.dense if isinstance(batch, EmbeddingBatch) else batch
    sparse = batch.sparse if isinstance(batch, EmbeddingBatch) else []
    if len(dense) != len(concepts) or not dense[0] or any(
        len(row) != len(dense[0]) or not all(math.isfinite(value) for value in row) for row in dense
    ):
        raise ValueError("稠密向量的数量、维度或数值无效")
    if isinstance(batch, EmbeddingBatch) and (len(sparse) != len(concepts) or any(
        not isinstance(row, dict) or any(not isinstance(term, str) or not math.isfinite(weight)
                                         for term, weight in row.items()) for row in sparse
    )):
        raise ValueError("稀疏向量的数量或词项权重无效")
    dense_norms = [math.hypot(*row) or 1.0 for row in dense]
    sparse_norms = [math.hypot(*row.values()) or 1.0 for row in sparse]
    return (
        [[value / norm for value in row] for row, norm in zip(dense, dense_norms)],
        [{term: weight / norm for term, weight in row.items()} for row, norm in zip(sparse, sparse_norms)],
    )


def _retrieval(concepts, embedding, limit, issues):
    dense, sparse = [], []
    if embedding is not None and concepts:
        try:
            dense, sparse = _normalized_embeddings(concepts, embedding)
        except (ValueError, TypeError, LLMError) as error:
            issues.append(OrganizationIssue(code="embedding_fallback", target_refs=[], message=str(error)))

    ranking = defaultdict(list)
    by_type = defaultdict(list)
    for index, item in enumerate(concepts):
        by_type[item.element_type].append(index)
    for i, j in (pair for group in by_type.values() for pair in combinations(group, 2)):
        left, right = concepts[i], concepts[j]
        score = _pair_score(left, right)
        if dense:
            score = max(score, sum(a * b for a, b in zip(dense[i], dense[j])))
        if sparse:
            left_weights, right_weights = sorted((sparse[i], sparse[j]), key=len)
            score = max(score, sum(weight * right_weights.get(term, 0.0) for term, weight in left_weights.items()))
        if score >= 0.58:
            ranking[i].append((score, j))
            ranking[j].append((score, i))
    pairs = {tuple(sorted((i, j))) for i, neighbors in ranking.items()
             for _, j in sorted(neighbors, key=lambda pair: (-pair[0], pair[1]))[:limit]}
    modes = [mode for mode, rows in (("dense", dense), ("sparse", sparse)) if rows]
    return sorted(pairs), modes


def _judge_pairs(items, pairs, client, issues, task, **assessment):
    decisions = assess_pairs(items, pairs, client, issues, task, **assessment)
    return [
        PairRecord(**decision.model_dump(), left_id=items[i].candidate_id,
                   right_id=items[j].candidate_id, evidence=_evidence([items[i], items[j]]))
        for (i, j), decision in zip(pairs, decisions, strict=True)
    ]


def _exact_entity_pairs(items, chunk_by_id):
    """Names nominate duplicates; matching definitions and context prevent blind merges."""
    by_name = defaultdict(list)
    names = {item.candidate_id: normalize_name(item.name) for item in items}
    per_chunk = Counter((chunk_by_id[item.candidate_id], names[item.candidate_id])
                        for item in items if item.element_type == "Entity")
    for index, item in enumerate(items):
        if item.element_type != "Entity" or not isinstance(item.definition, str):
            continue
        if per_chunk[chunk_by_id[item.candidate_id], names[item.candidate_id]] != 1:
            continue
        details = item.semantic_details
        scope_and_type = tuple(normalize_name(claim.value) if claim and isinstance(claim.value, str) else None
                               for claim in (details.business_scope, details.object_type))
        parents = tuple(sorted({names[claim.value.root] for claim in details.parent_concepts
                                if isinstance(claim.value, KnowledgeReference)}))
        key = (names[item.candidate_id], normalize_name(item.definition), scope_and_type, parents)
        by_name[key].append(index)
    return sorted((i, j) for group in by_name.values() for i, j in combinations(group, 2)
                  if chunk_by_id[items[i].candidate_id] != chunk_by_id[items[j].candidate_id])


def _groups(items, decisions):
    groups = {item.candidate_id: {item.candidate_id} for item in items}
    approved = {frozenset((item.left_id, item.right_id)) for item in decisions if item.judgment == "equivalent"}
    for item in decisions:
        left, right = groups[item.left_id], groups[item.right_id]
        if left is right or item.judgment != "equivalent":
            continue
        # Require affirmative evidence for every pair to avoid transitive false merges.
        if all(frozenset((a, b)) in approved for a in left for b in right):
            merged = left | right
            groups.update({key: merged for key in merged})
    return sorted({tuple(sorted(group)) for group in groups.values()})


def _exact_draft_groups(items):
    """Index literal matches without weakening endpoint or other semantic claims."""
    groups = defaultdict(list)
    for item in items:
        definition = item.definition
        if not isinstance(definition, str):
            groups[(item.candidate_id,)].append(item.candidate_id)
            continue
        details = item.semantic_details.model_dump(mode="json", exclude_defaults=True)
        for key, value in details.items():
            claims = value if isinstance(value, list) else [value]
            for claim in claims:
                if isinstance(claim, dict) and "value" in claim:
                    claim.pop("evidence", None)
            if isinstance(value, list):
                value.sort(key=lambda part: json.dumps(part, ensure_ascii=False, sort_keys=True))
        signature = (item.element_type, normalize_name(item.name), normalize_name(definition),
                     json.dumps(details, sort_keys=True, ensure_ascii=False))
        groups[signature].append(item.candidate_id)
    return [tuple(sorted(group)) for group in groups.values()]


def _remap(item, mapping):
    result = item.model_copy(deep=True)
    for ref in walk_models(result):
        if isinstance(ref, KnowledgeReference):
            ref.root = mapping[ref.root]
    return result


def _hierarchy(concepts, candidates, decisions, links, mapping, issues):
    graph = nx.DiGraph()
    graph.add_nodes_from(item.canonical_concept_id for item in concepts)
    types = {item.canonical_concept_id: item.element_type for item in concepts}
    proposed = [(link.source_ref.root, link.target_ref.root, link.evidence, "候选上下位关联")
                for link in links if link.link_type == "subclass_of"]
    for item in decisions:
        if item.judgment == "subclass_of":
            proposed.append((item.left_id, item.right_id, item.evidence, item.reason))
        elif item.judgment == "superclass_of":
            proposed.append((item.right_id, item.left_id, item.evidence, item.reason))
    for item in candidates:
        for claim in getattr(item.semantic_details, "parent_concepts", []):
            if isinstance(claim.value, KnowledgeReference):
                proposed.append((item.candidate_id, claim.value.root, claim.evidence, "候选上位概念"))
    for source, target, evidence, basis in proposed:
        child, parent = mapping[source], mapping[target]
        if child == parent or types[child] != types[parent]:
            issues.append(OrganizationIssue(code="invalid_hierarchy", target_refs=[child, parent],
                                            message="自引用或跨七要素继承"))
            continue
        if graph.has_edge(child, parent):
            existing = graph[child][parent]["edge"]
            existing.evidence = list({(ev.evidence_id, ev.quote): ev for ev in existing.evidence + evidence}.values())
        else:
            graph.add_edge(child, parent, edge=HierarchyEdge(child=child, parent=parent, evidence=evidence, basis=basis))
    # Exclude all conflicting edges of every cycle rather than arbitrarily accepting one direction.
    for component in list(nx.strongly_connected_components(graph)):
        if len(component) > 1:
            issues.append(OrganizationIssue(code="cyclic_hierarchy", target_refs=sorted(component), message="继承候选形成循环"))
            graph.remove_edges_from(list(graph.subgraph(component).edges()))
    return [data["edge"] for _, _, data in graph.edges(data=True)]


def _parent_proposals(concepts, client, issues):
    if client is None:
        return [], []
    prompt = load_prompt("concept_generalization.md", strip=True)
    proposed, edges = [], []
    by_type = defaultdict(list)
    for item in concepts:
        by_type[item.element_type].append(item)
    for kind, group in sorted(by_type.items()):
        for start in range(0, len(group), 12):
            batch = group[start:start + 12]
            if len(batch) < 2:
                continue
            nodes = {item.canonical_concept_id: item for item in batch}
            payload = {"task": "parent_generalization", "schema": ParentProposals.model_json_schema(),
                       "concepts": [{"id": item.canonical_concept_id, "name": item.name,
                                     "definition": item.members[0].definition if isinstance(item.members[0].definition, str) else None,
                                     "quotes": [ev.quote[:400] for ev in item.evidence[:3]]} for item in batch]}
            try:
                user = json.dumps(payload, ensure_ascii=False)
                log_prompt_request("parent_generalization", messages=[{"content": prompt}, {"content": user}],
                                   prompt_files=["concept_generalization.md"])
                output, _ = client.complete_structured(prompt, user, ParentProposals)
            except LLMError as error:
                issues.append(OrganizationIssue(code="generalization_failed", target_refs=list(nodes), message=str(error)))
                continue
            for item in output.proposals:
                refs = {ref.root for ref in item.child_refs}
                if len(refs) < 2 or not refs <= nodes.keys():
                    issues.append(OrganizationIssue(code="invalid_parent_proposal", target_refs=sorted(refs), message="上位建议引用无效"))
                    continue
                if any(normalize_name(item.name) == existing.normalized_name for existing in [*concepts, *proposed]):
                    continue
                identifier = _id("generalized-", [kind, normalize_name(item.name), *refs])
                support = _evidence(nodes[ref] for ref in sorted(refs))
                if not support:
                    continue
                inferred = OntologyCandidate.model_validate({
                    "candidate_id": identifier, "element_type": kind, "name": item.name, "definition": item.definition,
                    "semantic_details": {"kind": kind}, "identification_basis": item.reason,
                    "derivation_type": "inferred", "evidence": support,
                })
                proposed.append(CanonicalConcept(
                    canonical_concept_id=identifier, element_type=kind, name=item.name, normalized_name=normalize_name(item.name),
                    aliases=[], original_candidate_ids=[], members=[inferred], evidence=support,
                ))
                edges.extend(HierarchyEdge(child=child, parent=identifier, evidence=nodes[child].evidence, basis=item.reason)
                             for child in sorted(refs))
    return proposed, edges


def _edge_pairs(hyperedges, limit):
    roles = [sorted((normalize_name(role.role_name), role.concept_ref.root) for role in edge.participant_candidates)
             for edge in hyperedges]
    nearby = defaultdict(list)
    for i, j in combinations(range(len(hyperedges)), 2):
        left, right = hyperedges[i], hyperedges[j]
        if roles[i] == roles[j] or SequenceMatcher(None, normalize_name(left.name), normalize_name(right.name)).ratio() >= .65:
            nearby[i].append(j)
            nearby[j].append(i)
    return sorted({tuple(sorted((i, j))) for i, neighbors in nearby.items() for j in neighbors[:limit]})


def _lookup_issue(results, processed):
    ids = {item.candidate_id for result in results for item in result.ontology_candidates}
    edge_ids = {item.candidate_id for result in results for item in result.hyperedge_candidates}
    if sum(len(result.ontology_candidates) + len(result.hyperedge_candidates) for result in results) != len(ids | edge_ids):
        raise ValueError("全局候选 ID 重复")
    issues = []
    for result in results:
        for item in walk_models(result):
            if isinstance(item, KnowledgeReference) and item.root not in ids:
                raise ValueError(f"上游候选引用未注册 {item.root!r}")
            if isinstance(item, EvidenceQuote):
                try:
                    entry = processed.evidence_index.lookup(item.evidence_id)
                except KeyError:
                    entry = None
                if (entry is None or item.block_id != entry.block_id or item.quote not in entry.original_text
                        or item.document_id != processed.document.document_id):
                    issues.append(OrganizationIssue(
                        code="evidence_mismatch", target_refs=[item.evidence_id], message="无法回查候选证据",
                    ))
    return issues


def organize_document(
    processed: ProcessingResult, identification: DocumentIdentification, client: LLMClient | None = None,
    *, embedding: Embedding | None = None, neighbor_limit: int = 6, supplement: Supplement | None = None,
    supplement_limit: int = 1, disambiguation_context_tokens: int = 32000,
    checkpoint_dir: Path | None = None, progress: Callable[[str], None] | None = None,
    semantic_review: bool = False,
) -> OrganizedOntology:
    if processed.document.document_id != identification.report.document_id:
        raise ValueError("预处理文档与候选识别文档不一致")
    if neighbor_limit < 1 or not 0 <= supplement_limit <= 3 or disambiguation_context_tokens < 1:
        raise ValueError("无效的召回或补充识别次数")
    results = [outcome.result for outcome in identification.outcomes if outcome.result is not None]
    covered = {item.chunk_id: item for item in processed.chunks}
    if any(result.chunk_id not in covered for result in results):
        raise ValueError("识别结果含有未注册的分块")
    from identification.evidence_validator import validate_result

    if supplement is not None:
        requested = set()
        for _ in range(supplement_limit):
            context = {
                neighbor for item in results if item.unresolved_references
                for neighbor in (covered[item.chunk_id].previous_chunk_id, item.chunk_id,
                                 covered[item.chunk_id].next_chunk_id)
                if neighbor and neighbor not in requested
            }
            if not context:
                break
            requested.update(context)
            replacements = supplement(tuple(sorted(context)))
            if len({item.chunk_id for item in replacements}) != len(replacements):
                raise ValueError("补充识别返回重复分块")
            if any(item.chunk_id not in context for item in replacements):
                raise ValueError("补充识别结果超出定向范围")
            for replacement in replacements:
                validate_result(replacement, covered[replacement.chunk_id], processed.evidence_index)
            by_chunk = {item.chunk_id: item.model_copy(deep=True) for item in results}
            for extra in replacements:
                earlier = by_chunk.get(extra.chunk_id)
                if earlier is None:
                    by_chunk[extra.chunk_id] = extra
                    continue
                for field in ("ontology_candidates", "hyperedge_candidates"):
                    known = {item.candidate_id for item in getattr(earlier, field)}
                    getattr(earlier, field).extend(item for item in getattr(extra, field) if item.candidate_id not in known)
                for field in ("semantic_links", "unresolved_references", "reuse_candidates", "uncertainties"):
                    values = getattr(earlier, field)
                    values.extend(item for item in getattr(extra, field) if item not in values)
            results = list(by_chunk.values())
    issues = _lookup_issue(results, processed)
    candidates = [item.model_copy(deep=True) for result in results for item in result.ontology_candidates]
    metrics = AssessmentMetrics()
    assessment = {"context_tokens": disambiguation_context_tokens, "checkpoint_dir": checkpoint_dir,
                  "progress": progress, "metrics": metrics}
    from schemas.entity_catalog import EntityCatalog

    catalog_path = identification.output_directory / "entity_catalog.json"
    catalog = EntityCatalog.model_validate_json(catalog_path.read_bytes()) if catalog_path.exists() else None
    if catalog is not None and not catalog.categories and client is not None:
        from organization.catalog_recovery import recover_catalog

        if progress:
            progress("根据已识别候选补建类型目录")
        catalog = recover_catalog(processed, candidates, client, disambiguation_context_tokens)
        if checkpoint_dir:
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            write_json(checkpoint_dir / "recovered_catalog.json", catalog.model_dump(mode="json"))
    catalog_mode = bool(catalog and catalog.categories)
    entries_by_id = {item.catalog_id: item for item in catalog.categories} if catalog else {}
    catalog_elements = sorted({item.element_type for item in entries_by_id.values()})
    if catalog and catalog.warning:
        issues.append(OrganizationIssue(code="entity_catalog_warning", target_refs=[], message=catalog.warning))
    if semantic_review and catalog and catalog.categories:
        from organization.entity_catalog import resolve_entities

        resolve_entities(candidates, catalog, client, issues, metrics, checkpoint_dir)
    chunk_by_id = {item.candidate_id: result.chunk_id for result in results for item in result.ontology_candidates}
    catalog_groups, remaining = defaultdict(list), []
    for item in candidates:
        catalog_id = item.entity_catalog_id if item.element_type == "Entity" else item.type_catalog_id
        entry = entries_by_id.get(catalog_id)
        if entry is not None and entry.element_type == item.element_type and entry.name == item.name:
            catalog_groups[catalog_id].append(item.candidate_id)
        else:
            if catalog_id and catalog_mode:
                item.entity_catalog_id = None
                item.type_catalog_id = None
                issues.append(OrganizationIssue(code="invalid_catalog_ref", target_refs=[item.candidate_id],
                                                message="候选引用的目录类型或名称不匹配"))
            remaining.append(item)

    if semantic_review:
        if progress:
            progress(f"候选召回，共 {len(remaining)} 个未按目录归并的概念")
        retrieval, positions = [], []
        for i, item in enumerate(remaining):
            if not catalog_mode or item.element_type != "Entity":
                retrieval.append(item)
                positions.append(i)
        local_pairs, embedding_modes = _retrieval(retrieval, embedding, neighbor_limit, issues)
        pairs = [(positions[i], positions[j]) for i, j in local_pairs]
        exact_pairs = set() if catalog_mode else set(_exact_entity_pairs(remaining, chunk_by_id))
        decisions = [PairRecord(left_id=remaining[i].candidate_id, right_id=remaining[j].candidate_id,
                                judgment="equivalent", reason="实体名称、定义和类型引用一致",
                                evidence=_evidence([remaining[i], remaining[j]])) for i, j in sorted(exact_pairs)]
        decisions.extend(_judge_pairs(remaining, [pair for pair in pairs if pair not in exact_pairs],
                                      client, issues, "concept_disambiguation", **assessment))
        groups = _groups(remaining, decisions)
    else:
        if progress:
            progress(f"整理 {len(candidates)} 个候选，按目录和相同定义归并")
        decisions, embedding_modes = [], []
        groups = _exact_draft_groups(remaining)
    groups.extend(tuple(sorted(group)) for group in catalog_groups.values())
    by_id = {item.candidate_id: item for item in candidates}
    mapping, concepts = {}, []
    for group in groups:
        identifier = _id("concept-", group)
        mapping.update({old_id: identifier for old_id in group})
        members = [by_id[item] for item in group]
        representative = members[0]
        aliases = dict.fromkeys(name for member in members for name in [member.name, *_aliases(member)]
                                 if name != representative.name)
        concepts.append(CanonicalConcept(
            canonical_concept_id=identifier, element_type=representative.element_type, name=representative.name,
            normalized_name=normalize_name(representative.name), aliases=list(aliases),
            original_candidate_ids=list(group), members=members, evidence=_evidence(members),
        ))
    for concept in concepts:
        concept.members = [_remap(item, mapping) for item in concept.members]
    catalog_concepts = {}
    for concept in concepts:
        for member in concept.members:
            ref = member.entity_catalog_id or member.type_catalog_id
            if ref in entries_by_id:
                catalog_concepts[ref] = concept.canonical_concept_id
    for entry in entries_by_id.values():
        if entry.catalog_id in catalog_concepts:
            continue
        evidence = []
        for proof in entry.evidence:
            try:
                source = processed.evidence_index.lookup(proof.ref)
            except KeyError:
                continue
            if proof.quote in source.original_text:
                evidence.append(EvidenceQuote(document_id=processed.document.document_id, block_id=source.block_id,
                                              evidence_id=proof.ref, quote=proof.quote))
        if not evidence:
            continue
        candidate_id = entry.catalog_id
        fields = {"entity_catalog_id": candidate_id} if entry.element_type == "Entity" else {"type_catalog_id": candidate_id}
        candidate = OntologyCandidate(candidate_id=candidate_id, element_type=entry.element_type,
                                      name=entry.name, definition=entry.definition, evidence=evidence,
                                      derivation_type="inferred", identification_basis="文档类型目录",
                                      semantic_details={"kind": entry.element_type}, **fields)
        identifier = _id("concept-", [candidate_id])
        concepts.append(CanonicalConcept(canonical_concept_id=identifier, element_type=entry.element_type,
                                         name=entry.name, normalized_name=normalize_name(entry.name), aliases=[],
                                         original_candidate_ids=[], members=[candidate], evidence=evidence))
        catalog_concepts[entry.catalog_id] = identifier
    links = [item for result in results for item in result.semantic_links]
    hierarchy = _hierarchy(concepts, candidates, decisions, links, mapping, issues)
    for entry in entries_by_id.values():
        if entry.parent_id and entry.catalog_id in catalog_concepts and entry.parent_id in catalog_concepts:
            child = catalog_concepts[entry.catalog_id]
            parent = catalog_concepts[entry.parent_id]
            evidence = next(c.evidence for c in concepts if c.canonical_concept_id == child)
            hierarchy.append(HierarchyEdge(child=child, parent=parent, evidence=evidence, basis="目录中粒度类型"))
    semantic_links = [_remap(link, mapping) for link in links]
    scope = processed.report.user_scope or processed.analysis.profile.ontology_scope
    concept_links = collect_links(concepts, semantic_links, scope)
    edges = [_remap(item, mapping) for result in results for item in result.hyperedge_candidates]
    edge_decisions = []
    if semantic_review:
        if progress and client and any(item.element_type in {"Action", "Rule"} for item in concepts):
            progress("检查行动和规则的类型关联")
        concept_links = supplement_links(processed, concepts, chunk_by_id, concept_links, scope, client, issues,
                                         metrics, disambiguation_context_tokens)
        if progress and client:
            progress(f"归纳上位概念，共 {len(concepts)} 个归并后的概念")
        parent_inputs = [item for item in concepts if item.element_type not in catalog_elements
                         and (not catalog_mode or item.element_type != "Entity")]
        new_concepts, new_edges = _parent_proposals(parent_inputs, client, issues)
        concepts.extend(new_concepts)
        hierarchy.extend(new_edges)
        edge_decisions = _judge_pairs(edges, _edge_pairs(edges, neighbor_limit), client, issues,
                                     "hyperedge_type_disambiguation", **assessment,
                                     concept_names={item.canonical_concept_id: item.name for item in concepts})
    edge_types = {item: _id("edge-type-", group) for group in _groups(edges, edge_decisions) for item in group}
    hyperedges = [OrganizedHyperedge(draft_type_id=edge_types[item.candidate_id], candidate=item) for item in edges]
    reference_reviews = []
    for result in results:
        for item in result.unresolved_references:
            targets = [concept.canonical_concept_id for concept in concepts
                       if normalize_name(item.original_name) in {normalize_name(value) for value in [concept.name, *concept.aliases]}]
            reference_reviews.append(ReferenceReview(
                unresolved=_remap(item, mapping), possible_targets=targets,
                status="candidate" if len(targets) == 1 else "ambiguous" if targets else "unresolved",
            ))
    report = OrganizationReport(
        document_id=processed.document.document_id, source_status=identification.report.status,
        recall_mode="lexical_and_embedding" if embedding_modes else "lexical", embedding_modes=embedding_modes,
        model_mode=client.mode if client else "unconfigured",
        concepts=len(concepts), hierarchy_edges=len(hierarchy), hyperedges=len(hyperedges),
        unresolved=len(reference_reviews), semantic_assessments=len(decisions) + len(edge_decisions),
        concept_links=len(concept_links),
        entity_catalog_enabled=any(item.element_type == "Entity" for item in entries_by_id.values()),
        catalog_elements=catalog_elements, semantic_review_enabled=semantic_review,
        semantic_model_calls=metrics.model_calls, semantic_cache_hits=metrics.cache_hits,
        semantic_failed_pairs=metrics.failed_pairs, semantic_usage=TokenUsage(**metrics.usage) if metrics.usage else None,
        upstream_failures=identification.report.failures, upstream_skipped=identification.report.skipped_chunk_ids, issues=issues,
    )
    return OrganizedOntology(
        concepts=concepts, candidate_mapping=mapping, hierarchy=hierarchy, semantic_links=semantic_links,
        concept_links=concept_links,
        hyperedges=hyperedges, references=reference_reviews, reuse_candidates=[
            _remap(item, mapping) for result in results for item in result.reuse_candidates
        ], decisions=decisions + edge_decisions, report=report,
    )


def load_identification(directory: str | Path) -> DocumentIdentification:
    path = Path(directory)
    return DocumentIdentification(
        path,
        TypeAdapter(list[ChunkOutcome]).validate_json((path / "identification_results.json").read_bytes()),
        IdentificationReport.model_validate_json((path / "identification_report.json").read_bytes()),
    )


def write_organization(result: OrganizedOntology, directory: str | Path) -> Path:
    output = Path(directory)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    values = result.model_dump(mode="json")
    artifacts = {
        "normalized_concepts.json": values["concepts"], "candidate_mapping.json": values["candidate_mapping"],
        "concept_hierarchy.json": values["hierarchy"],
        "semantic_network.json": {"links": values["semantic_links"], "reuse_candidates": values["reuse_candidates"],
                                  "concept_links": values["concept_links"]},
        "normalized_hyperedge_candidates.json": values["hyperedges"],
        "ambiguity_report.json": {"references": values["references"], "decisions": values["decisions"]},
        "organization_report.json": values["report"],
    }
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".staging-") as staging:
        for name, value in artifacts.items():
            (Path(staging) / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        Path(staging).rename(output)
    return output


def load_organization(directory: str | Path) -> OrganizedOntology:
    path = Path(directory)

    def read(name):
        return json.loads((path / f"{name}.json").read_text(encoding="utf-8"))

    network = read("semantic_network")
    ambiguous = read("ambiguity_report")
    return OrganizedOntology.model_validate({
        "concepts": read("normalized_concepts"), "candidate_mapping": read("candidate_mapping"),
        "hierarchy": read("concept_hierarchy"), "hyperedges": read("normalized_hyperedge_candidates"),
        "semantic_links": network["links"], "reuse_candidates": network["reuse_candidates"],
        "concept_links": network.get("concept_links"),
        "references": ambiguous["references"], "decisions": ambiguous["decisions"],
        "report": read("organization_report"),
    })
