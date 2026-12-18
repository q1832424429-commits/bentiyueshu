"""Load and compose model instructions from the project's prompt directory."""

import json
import sys
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parents[1] / "prompts"
DEPRECATED_MARKER = "<!-- DEPRECATED: 历史识别路径与检查点续跑使用。 -->\n"
STAGED_FILES = {
    "entities": "staged_entities.md",
    "properties_and_relations": "staged_properties_relations.md",
    "other_elements": "staged_other_elements.md",
}
SPECIFICATION_FILES = ("seven_elements.yaml", "semantic_boundaries.yaml", "hyperedge_spec.yaml")


def load_prompt(name: str, *, strip: bool = False, legacy: bool = False) -> str:
    path = Path(name)
    if (not name.endswith(".md") or path.is_absolute() or ".." in path.parts
            or (len(path.parts) != 1 and not (legacy and path.parts[0] == "deprecated" and len(path.parts) == 2))):
        raise ValueError("提示词名称必须是 prompts 目录中的 Markdown 文件名")
    content = (PROMPT_DIR / path).read_text(encoding="utf-8")
    if legacy:
        content = content.removeprefix(DEPRECATED_MARKER)
    return content.strip() if strip else content


def staged_prompt_files(phase: str, *, include_references: bool = False) -> list[str]:
    files = ["staged_common.md", STAGED_FILES[phase]]
    if include_references:
        files.append("staged_references.md")
    return files


def load_staged_prompt(phase: str, *, include_references: bool = False) -> str:
    # Keep the historical adjacent concatenation so existing checkpoints still match.
    return "".join(load_prompt(name, strip=True) for name in staged_prompt_files(
        phase, include_references=include_references
    ))


def log_prompt_request(stage: str, *, messages: list[dict], prompt_files: list[str],
                       config_files: tuple[str, ...] = (), chunk_id: str | None = None) -> None:
    details = {
        "stage": stage,
        "chunk_id": chunk_id,
        "prompt_files": prompt_files,
        "prompt_chars": sum(len(message.get("content") or "") for message in messages),
        "config_files": list(config_files),
    }
    print(json.dumps(details, ensure_ascii=False), file=sys.stderr, flush=True)
