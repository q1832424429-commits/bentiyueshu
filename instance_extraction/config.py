"""Read project LLM settings for the standalone command."""

import os
import shlex
from pathlib import Path


def load_project_llm_config(path: Path | None = None) -> None:
    path = path or Path(__file__).resolve().parents[1] / ".env"
    if not path.is_file():
        return
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key.startswith("ONTOLOGY_LLM_") or key in os.environ:
            continue
        try:
            parts = shlex.split(value, comments=True, posix=True)
        except ValueError:
            raise ValueError(f".env 第 {line_number} 行的模型配置引号不完整") from None
        if len(parts) > 1:
            raise ValueError(f".env 第 {line_number} 行的模型配置包含未引用的空格")
        os.environ[key] = parts[0] if parts else ""
