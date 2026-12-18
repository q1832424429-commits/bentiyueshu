#!/usr/bin/env bash
set -e

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_path="$project_dir/.venv/bin/python"

if [[ ! -x "$python_path" ]]; then
    printf '%s\n' '请在项目目录先用 uv venv .venv 创建环境，再用 uv pip install -r requirements.txt 安装依赖。' >&2
    exit 1
fi

if [[ -f "$project_dir/.env" ]]; then
    set -a
    source "$project_dir/.env"
    set +a
fi

local_model="$project_dir/.models/bge-m3"
embedding_provider="${ONTOLOGY_EMBEDDING_PROVIDER:-}"
embedding_settings="$embedding_provider${ONTOLOGY_EMBEDDING_MODEL:-}${ONTOLOGY_EMBEDDING_BASE_URL:-}${ONTOLOGY_EMBEDDING_API_KEY:-}"
if [[ -d "$local_model" && -z "$embedding_settings" ]]; then
    export ONTOLOGY_EMBEDDING_PROVIDER=huggingface
    export ONTOLOGY_EMBEDDING_MODEL="$local_model"
elif [[ -d "$local_model" && "${embedding_provider,,}" == huggingface &&
        "${ONTOLOGY_EMBEDDING_MODEL:-BAAI/bge-m3}" == BAAI/bge-m3 ]]; then
    export ONTOLOGY_EMBEDDING_MODEL="$local_model"
fi

options=(--output "$project_dir/outputs")
if [[ -n "${ONTOLOGY_ROBOT:-}" ]]; then
    options+=(--robot "$ONTOLOGY_ROBOT")
fi

exec "$python_path" -E -B "$project_dir/main.py" build "${options[@]}" "$@"
