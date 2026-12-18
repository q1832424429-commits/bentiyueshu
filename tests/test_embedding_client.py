import sys
from types import SimpleNamespace

from organization.pipeline import _retrieval
from schemas.candidate import EntityCandidateDetails, OntologyCandidate
from services.embedding_client import EmbeddingBatch, EmbeddingClient, _load_bge_m3


def test_huggingface_returns_both_vector_types_and_reuses_model(monkeypatch):
    class DenseRows(list):
        def tolist(self):
            return list(self)

    class FakeBGE:
        def __init__(self, model, *, devices, use_fp16, trust_remote_code):
            assert (model, devices, use_fp16, trust_remote_code) == ("BAAI/bge-m3", "cpu", False, False)
            loads.append(model)

        def encode(self, texts, **options):
            assert options["return_dense"] and options["return_sparse"] and not options["return_colbert_vecs"]
            return {"dense_vecs": DenseRows([[0.2, 0.8]] * len(texts)),
                    "lexical_weights": [{"1": 0.7}] * len(texts)}

    loads = []
    monkeypatch.setitem(sys.modules, "FlagEmbedding", SimpleNamespace(BGEM3FlagModel=FakeBGE))
    monkeypatch.setenv("ONTOLOGY_EMBEDDING_PROVIDER", "huggingface")
    monkeypatch.delenv("ONTOLOGY_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("ONTOLOGY_EMBEDDING_DEVICE", raising=False)
    _load_bge_m3.cache_clear()
    try:
        assert EmbeddingClient.from_env()(["电子水泵"]) == EmbeddingBatch([[0.2, 0.8]], [{"1": 0.7}])
        assert EmbeddingClient.from_env()(["冷却液泵"]).sparse
        assert loads == ["BAAI/bge-m3"]
    finally:
        _load_bge_m3.cache_clear()


def test_cloud_style_configuration_remains_compatible(monkeypatch):
    monkeypatch.delenv("ONTOLOGY_EMBEDDING_PROVIDER", raising=False)
    for key, value in {"MODEL": "model", "BASE_URL": "https://api.example/v1", "API_KEY": "test"}.items():
        monkeypatch.setenv("ONTOLOGY_EMBEDDING_" + key, value)
    assert EmbeddingClient.from_env() == EmbeddingClient("model", "https://api.example/v1", "test")


def test_sparse_weights_add_candidate_pair_even_without_dense_similarity():
    def candidate(ref, name):
        return OntologyCandidate(
            candidate_id=ref, element_type="Entity", name=name, definition=name,
            semantic_details=EntityCandidateDetails(kind="Entity"), identification_basis="fixture", derivation_type="explicit",
            evidence=[{"document_id": "doc", "block_id": "block", "evidence_id": "ev", "quote": name}],
        )

    concepts = [candidate("a", "水泵"), candidate("b", "冷却循环装置")]
    dense = [[1.0, 0.0], [0.0, 1.0]]
    issues = []
    assert _retrieval(concepts, lambda _: dense, 6, issues) == ([], ["dense"])
    assert _retrieval(concepts, lambda _: EmbeddingBatch(dense, [{"7": 0.7}, {"7": 0.15}]), 6, issues) == (
        [(0, 1)], ["dense", "sparse"],
    )
    assert not issues
    assert _retrieval(concepts, lambda _: EmbeddingBatch(dense, [{"7": float("nan")}, {}]), 6, issues) == ([], [])
    assert issues[-1].code == "embedding_fallback"
