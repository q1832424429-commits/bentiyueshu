"""Local BGE-M3 and OpenAI-compatible embeddings, configured separately from chat."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

import httpx

from services.llm_client import LLMError


@dataclass(frozen=True)
class EmbeddingBatch:
    dense: list[list[float]]
    sparse: list[dict[str, float]]


Embedding = Callable[[list[str]], list[list[float]] | EmbeddingBatch]
BGE_M3_MODEL = "BAAI/bge-m3"
_local_inference_lock = Lock()


@lru_cache(maxsize=1)
def _load_bge_m3(model: str, device: str):
    from FlagEmbedding import BGEM3FlagModel

    return BGEM3FlagModel(model, devices=device, use_fp16=False, trust_remote_code=False)


@dataclass(frozen=True)
class HuggingFaceEmbeddingClient:
    model: str = BGE_M3_MODEL
    device: str = "cpu"

    def __call__(self, texts: list[str]) -> EmbeddingBatch:
        if not texts:
            return EmbeddingBatch(dense=[], sparse=[])
        try:
            # Reuse one model across CLI calls and concurrent API jobs in this process.
            with _local_inference_lock:
                model = _load_bge_m3(self.model, self.device)
                result = model.encode(
                    texts, batch_size=8, max_length=1024,
                    return_dense=True, return_sparse=True, return_colbert_vecs=False,
                )
            return EmbeddingBatch(dense=result["dense_vecs"].tolist(), sparse=result["lexical_weights"])
        except ImportError as error:
            raise LLMError("本地 BGE-M3 依赖未就绪，请检查 requirements-embedding.txt") from error
        except Exception as error:
            # Installations of FlagEmbedding may use different HTTP clients and inference backends.
            raise LLMError(f"本地 BGE-M3 加载或生成向量失败（{type(error).__name__}）") from error


@dataclass(frozen=True)
class EmbeddingClient:
    model: str
    base_url: str
    api_key: str
    timeout: float = 30
    batch_size: int = 64

    @classmethod
    def from_env(cls) -> Embedding | None:
        provider = os.getenv("ONTOLOGY_EMBEDDING_PROVIDER", "").strip().lower()
        if provider == "huggingface":
            model = os.getenv("ONTOLOGY_EMBEDDING_MODEL", "").strip() or BGE_M3_MODEL
            device = os.getenv("ONTOLOGY_EMBEDDING_DEVICE", "").strip() or "cpu"
            return HuggingFaceEmbeddingClient(model, device)
        if provider not in {"", "openai"}:
            raise LLMError("ONTOLOGY_EMBEDDING_PROVIDER 必须为 huggingface、openai 或留空")
        values = [os.getenv(f"ONTOLOGY_EMBEDDING_{suffix}", "").strip() for suffix in ("MODEL", "BASE_URL", "API_KEY")]
        if not provider and not any(values):
            return None
        if not all(values):
            raise LLMError("Embedding 环境变量需同时提供 MODEL、BASE_URL 和 API_KEY")
        return cls(*values)

    def __call__(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        with httpx.Client(timeout=self.timeout) as client:
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start:start + self.batch_size]
                try:
                    response = client.post(
                        self.base_url.rstrip("/") + "/embeddings",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json={"model": self.model, "input": batch},
                    )
                    response.raise_for_status()
                    rows = sorted(response.json()["data"], key=lambda row: row["index"])
                    if [row["index"] for row in rows] != list(range(len(batch))):
                        raise ValueError("unexpected embedding indexes")
                    vectors.extend(row["embedding"] for row in rows)
                except (httpx.HTTPError, httpx.InvalidURL, TypeError, ValueError, KeyError):
                    raise LLMError("Embedding 请求失败或响应结构无效") from None
        return vectors
