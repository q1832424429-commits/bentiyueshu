"""Persisted fixed workflow for document identification and ontology construction."""

import hashlib
import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import Field, PositiveInt

from compiler.pipeline import compile_ontology, write_compilation
from construction.pipeline import build_ir
from document.pipeline import ProcessingResult, process_document
from document.parser import parse_document
from identification.identifier import IdentificationConfig, create_identifier
from identification.pipeline import DocumentIdentification, identify_document, load_processed_document
from organization.pipeline import organize_document, write_organization
from schemas.common import DataModel, Identifier
from schemas.ontology_ir import OntologyIR
from schemas.organization import OrganizedOntology
from schemas.validation import RepairPatch, ValidationCheck, ValidationReport
from services.artifacts import write_json
from services.embedding_client import Embedding
from services.llm_client import LLMClient, LLMError, OpenAICompatibleClient
from validation.ir_validator import apply_local_repairs, repair_candidate_references, validate_ir
from validation.pipeline import ValidationCase, validate_ontology


class OntologyBuildState(DataModel):
    document_id: Identifier
    run_id: Identifier
    user_scope: str | None
    inputs: dict[str, str]
    convergence: Literal["draft", "partial", "failed"]
    organization_time_seconds: float
    construction_validation_time_seconds: float
    repair_count: int
    output_files: list[str]


class BuildConfig(DataModel):
    version: Identifier = "0.1.0"
    robot_executable: str | None = None
    identification_workers: int = Field(default=2, ge=1, le=32)
    supplement_limit: int = 0
    draft_llm_definitions: bool = False
    semantic_review: bool = False
    disambiguation_context_tokens: PositiveInt = 32000


@dataclass(frozen=True)
class BuildResult:
    directory: Path
    ir: OntologyIR
    validation: ValidationReport


def save_json(path: Path, payload) -> None:
    if isinstance(payload, DataModel):
        payload = payload.model_dump(mode="json")
    write_json(path, payload)


def finish_build(
    processed: ProcessingResult, candidates: DocumentIdentification, client: LLMClient | None = None, *,
    config: BuildConfig | None = None, cases: tuple[ValidationCase, ...] = (),
    patches: tuple[RepairPatch, ...] = (), organized: OrganizedOntology | None = None,
    embedding: Embedding | None = None, progress: Callable[[str], None] | None = None,
) -> BuildResult:
    settings = config or BuildConfig()
    if candidates.report.failures and not candidates.report.ontology_candidate_count:
        raise LLMError(f"识别校验失败，暂无可用于构建本体的候选。识别检查点 {candidates.output_directory}")
    chunks = {chunk.chunk_id: chunk for chunk in processed.chunks}

    def supplement(chunk_ids):
        identifier = create_identifier(client)
        catalog_path = candidates.output_directory / "entity_catalog.json"
        if hasattr(identifier, "entity_catalog") and catalog_path.is_file():
            from schemas.entity_catalog import EntityCatalog

            identifier.entity_catalog = EntityCatalog.model_validate_json(catalog_path.read_bytes())
        results = []
        for chunk_id in chunk_ids:
            result = identifier.identify(
                chunks[chunk_id], processed.analysis.profile, processed.evidence_index,
                f"{processed.report.user_scope or '全范围'}。定向补充识别缺失的概念归属、关系端点和角色。",
            )
            if result.result is not None:
                results.append(result.result)
        return results

    root = candidates.output_directory / "builds"
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"build-{uuid4().hex}"
    with tempfile.TemporaryDirectory(dir=root, prefix=".staging-") as staging:
        directory = Path(staging)
        stage_started = perf_counter()
        run_organization = organized if organized is not None else organize_document(
            processed, candidates, client, supplement=supplement if client and settings.supplement_limit else None,
            supplement_limit=settings.supplement_limit, embedding=embedding,
            disambiguation_context_tokens=settings.disambiguation_context_tokens, progress=progress,
            checkpoint_dir=candidates.output_directory / "disambiguation-checkpoints" if client and client.mode == "api" else None,
            semantic_review=settings.semantic_review,
        )
        write_organization(run_organization, directory / "organization")
        organization_time = perf_counter() - stage_started
        stage_started = perf_counter()
        if progress:
            progress("构建本体 IR" + (" 和专业定义" if settings.draft_llm_definitions else ""))
        ir = build_ir(run_organization, processed, version=settings.version,
                      client=client if settings.draft_llm_definitions else None)
        reviewed_ir = ir
        ir, history = repair_candidate_references(ir, max_repairs=max(0, 3 - len(patches)))
        if patches:
            ir, approvals = apply_local_repairs(ir, list(patches), max_repairs=3 - len(history))
            history.extend(approvals)
        if history:
            save_json(directory / "pre_repair_ir.json", reviewed_ir)
        issues = validate_ir(ir, processed.evidence_index)
        if any(item.severity == "error" for item in issues):
            (directory / "ontology").mkdir()
            save_json(directory / "ontology" / "ontology_ir.json", ir)
            validation = ValidationReport(
                status="failed", issues=issues,
                checks=[ValidationCheck(name="IR 结构、引用与证据", status="failed", details="有未解决的 IR 错误")],
            )
        else:
            if progress:
                progress("编译本体并运行验证")
            compiled = compile_ontology(ir)
            validation = validate_ontology(ir, compiled, evidence=processed.evidence_index,
                                           cases=cases, robot_executable=settings.robot_executable)
            write_compilation(ir, compiled, directory / "ontology")
        validation_dir = directory / "validation"
        validation_dir.mkdir()
        save_json(validation_dir / "validation_report.json", validation)
        save_json(validation_dir / "repair_history.json", [item.model_dump(mode="json") for item in history])
        sample_manifest = []
        for index, case in enumerate(cases, 1):
            name = f"case-{index:03}.ttl"
            case.data.serialize(destination=validation_dir / name, format="turtle")
            sample_manifest.append({"file": name, "name": case.name, "conforms": case.conforms})
        save_json(validation_dir / "cases.json", sample_manifest)
        prompt_dir = Path(__file__).resolve().parents[1] / "prompts"
        metadata = {
            "document_id": processed.document.document_id, "document_name": processed.document.name,
            "run_id": destination.name, "preprocessing_run": str(processed.output_directory.resolve()),
            "identification_run": str(candidates.output_directory.resolve()), "version": ir.version,
            "base_spec_version": ir.base_spec_version, "source_scope": processed.report.user_scope,
            "model": client.model if client else candidates.report.model,
            "mode": client.mode if client else candidates.report.mode,
            "organization_model_mode": run_organization.report.model_mode,
            "prompt_versions": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                for path in sorted(prompt_dir.glob("*.md"))},
            "config": settings.model_dump(mode="json"), "built_at": datetime.now(timezone.utc).isoformat(),
            "review_status": ir.review_status.value,
        }
        status = ("failed" if validation.status == "failed" else
                  "partial" if (candidates.report.status != "completed" or validation.status == "partial"
                                or run_organization.report.semantic_failed_pairs) else "draft")
        save_json(directory / "metadata.json", metadata)
        save_json(directory / "build_report.json", {
            "status": status, "ontology_id": ir.ontology_id, "validation": validation.model_dump(mode="json"),
            "identification": candidates.report.model_dump(mode="json"),
            "organization": run_organization.report.model_dump(mode="json"), "repair_count": len(history),
            "preprocessing_coverage": {
                "blocks": processed.report.original_block_count, "chunks": processed.report.chunk_count,
                "excluded": processed.report.excluded_blocks, "uncovered": processed.report.uncovered_block_ids,
            },
        })
        state = OntologyBuildState(
            document_id=processed.document.document_id, run_id=destination.name, user_scope=processed.report.user_scope,
            inputs={"preprocessing_run": str(processed.output_directory.resolve()),
                    "identification_run": str(candidates.output_directory.resolve())},
            convergence=status, organization_time_seconds=organization_time,
            construction_validation_time_seconds=perf_counter() - stage_started,
            repair_count=len(history), output_files=sorted([str(item.relative_to(directory))
                    for item in directory.rglob("*") if item.is_file()] + ["workflow_state.json"]),
        )
        save_json(directory / "workflow_state.json", state)
        directory.rename(destination)
    return BuildResult(destination, ir, validation)


def build_ontology(file_path: str | Path, user_scope: str | None = None, config: BuildConfig | None = None,
                   *, client: LLMClient | None = None, output_root: str | Path = "outputs",
                   embedding: Embedding | None = None, resume_from: str | Path | None = None,
                   progress: Callable[[str], None] | None = None) -> BuildResult:
    client = client if client is not None else OpenAICompatibleClient.from_env()
    settings = config or BuildConfig()
    if resume_from is None:
        if progress:
            progress("文档解析、分块和全局理解")
        processed = process_document(file_path, user_scope, client=client, output_root=output_root)
    else:
        resume_from = Path(resume_from).resolve()
        if resume_from.parent.name != "identification":
            raise ValueError("--resume-from 需要 identification 下的运行目录")
        processed = load_processed_document(resume_from.parents[1])
        if parse_document(file_path).document_id != processed.document.document_id:
            raise ValueError("恢复目录与当前输入文档不匹配")
        if user_scope is not None and (user_scope.strip() or None) != processed.report.user_scope:
            raise ValueError("恢复时指定的业务范围与原运行不匹配")
    identified = identify_document(processed, client, config=IdentificationConfig(workers=settings.identification_workers),
                                   resume_from=resume_from, progress=progress)
    return finish_build(processed, identified, client, config=settings, embedding=embedding, progress=progress)


def recompile_ir(ir_path: str | Path, output: str | Path, *, robot_executable: str | None = None) -> ValidationReport:
    ir = OntologyIR.model_validate_json(Path(ir_path).read_bytes())
    compiled = compile_ontology(ir)
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=False)
    write_compilation(ir, compiled, directory)
    validation = validate_ontology(ir, compiled, robot_executable=robot_executable)
    save_json(directory / "validation_report.json", validation)
    return validation


def load_validation_cases(directory: str | Path) -> tuple[ValidationCase, ...]:
    from rdflib import Graph

    folder = Path(directory)
    manifest = folder / "cases.json"
    if not manifest.is_file():
        return ()
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    cases = []
    for entry in entries:
        filename = entry["file"]
        if Path(filename).name != filename or not filename.endswith(".ttl"):
            raise ValueError("样例清单包含非法文件名")
        graph = Graph().parse(folder / filename, format="turtle")
        cases.append(ValidationCase(entry["name"], graph, entry["conforms"]))
    return tuple(cases)


def revalidate_build(directory: str | Path, *, robot_executable: str | None = None) -> ValidationReport:
    folder = Path(directory)
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    processed = load_processed_document(metadata["preprocessing_run"])
    ir = OntologyIR.model_validate_json((folder / "ontology" / "ontology_ir.json").read_bytes())
    issues = validate_ir(ir, processed.evidence_index)
    if any(item.severity == "error" for item in issues):
        return ValidationReport(
            status="failed", issues=issues,
            checks=[ValidationCheck(name="IR 结构、引用与证据", status="failed", details="有未解决的 IR 错误")],
        )
    return validate_ontology(
        ir, compile_ontology(ir), evidence=processed.evidence_index, cases=load_validation_cases(folder / "validation"),
        robot_executable=robot_executable,
    )
