"""Command-line entry for the ontology workflow and independently saved stages."""

import argparse
import json
import sys
from pathlib import Path

from document.pipeline import process_document
from identification.identifier import IdentificationConfig
from identification.pipeline import identify_document, load_processed_document
from organization.pipeline import load_identification, load_organization, organize_document, write_organization
from services.embedding_client import EmbeddingClient
from services.llm_client import LLMError, OpenAICompatibleClient
from workflow.pipeline import BuildConfig, build_ontology, finish_build, load_validation_cases, recompile_ir, revalidate_build
from workflow.release import prepare_turtle_release


def _progress(message: str):
    print(message, file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description="工业领域本体构建")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("build", "preprocess", "identify", "organize", "finish", "recompile", "prepare-release", "revalidate", "report"):
        option = commands.add_parser(command)
        option.add_argument("path", type=Path)
        if command in {"build", "preprocess"}:
            option.add_argument("--scope")
        if command in {"build", "preprocess", "organize", "recompile", "prepare-release"}:
            option.add_argument("--output", type=Path, required=command == "prepare-release")
        if command in {"organize", "finish"}:
            option.add_argument("--identification-run", required=True, type=Path)
            option.add_argument("--lexical-only", action="store_true")
        if command in {"identify", "build"}:
            option.add_argument("--resume-from", type=Path, help="已有候选识别运行目录")
            option.add_argument("--workers", type=int, default=2, help="同时识别的分块数，默认 2")
        if command in {"build", "organize", "finish"}:
            option.add_argument("--semantic-review", action="store_true", help="启用模型消歧和关联精修")
            option.add_argument("--disambiguation-context-tokens", type=int, default=32000,
                                help="消歧每次调用的估算上下文 Token 预算")
        if command == "finish":
            option.add_argument("--organization-run", type=Path)
            option.add_argument("--cases", type=Path)
        if command in {"build", "finish", "recompile", "prepare-release", "revalidate"}:
            option.add_argument("--robot")
    args = parser.parse_args()
    try:
        if args.command == "build":
            config = BuildConfig(robot_executable=args.robot, identification_workers=args.workers,
                                 disambiguation_context_tokens=args.disambiguation_context_tokens,
                                 semantic_review=args.semantic_review, draft_llm_definitions=args.semantic_review)
            embed = EmbeddingClient.from_env() if args.semantic_review else None
            print(build_ontology(args.path, args.scope, config, output_root=args.output or "outputs",
                                 embedding=embed, resume_from=args.resume_from, progress=_progress).directory)
        elif args.command == "preprocess":
            print(process_document(args.path, args.scope, output_root=args.output or "outputs").output_directory)
        elif args.command == "identify":
            print(identify_document(load_processed_document(args.path), config=IdentificationConfig(workers=args.workers),
                                    resume_from=args.resume_from,
                                    progress=_progress).output_directory)
        elif args.command in {"organize", "finish"}:
            processed = load_processed_document(args.path)
            identified = load_identification(args.identification_run)
            saved = load_organization(args.organization_run) if args.command == "finish" and args.organization_run else None
            if args.lexical_only and args.semantic_review:
                parser.error("--lexical-only 和 --semantic-review 只能选择一个")
            semantic_review = args.semantic_review and saved is None
            client = OpenAICompatibleClient.from_env() if semantic_review else None
            embed = EmbeddingClient.from_env() if semantic_review else None
            if args.command == "organize":
                if args.output is None:
                    parser.error("organize 需要 --output")
                result = organize_document(processed, identified, client, embedding=embed, progress=_progress,
                                           checkpoint_dir=identified.output_directory / "disambiguation-checkpoints",
                                           disambiguation_context_tokens=args.disambiguation_context_tokens,
                                           semantic_review=semantic_review)
                print(write_organization(result, args.output))
            else:
                config = BuildConfig(robot_executable=args.robot, disambiguation_context_tokens=args.disambiguation_context_tokens,
                                     semantic_review=semantic_review, draft_llm_definitions=semantic_review)
                print(finish_build(processed, identified, client, config=config,
                                   organized=saved, embedding=embed, progress=_progress,
                                   cases=load_validation_cases(args.cases) if args.cases else ()).directory)
        elif args.command == "recompile":
            if args.output is None:
                parser.error("recompile 需要 --output")
            print(recompile_ir(args.path, args.output, robot_executable=args.robot).model_dump_json())
        elif args.command == "prepare-release":
            print(json.dumps(prepare_turtle_release(args.path, args.output, robot_executable=args.robot), ensure_ascii=False))
        elif args.command == "revalidate":
            print(revalidate_build(args.path, robot_executable=args.robot).model_dump_json())
        else:
            print((args.path / "build_report.json").read_text(encoding="utf-8"))
    except (ValueError, LLMError, OSError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
