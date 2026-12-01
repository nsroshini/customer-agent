"""Tests with the real ONNX MiniLM model. Skipped if the model has not been downloaded."""

import socket
import uuid

import chromadb
import pytest

from app.core.config import get_settings
from app.rag.embeddings import EMBEDDING_DIM, OnnxMiniLMEmbedder, model_files_present
from app.rag.ingest import ingest_directory
from app.rag.retriever import retrieve
from app.rag.store import KnowledgeStore, chroma_settings

MODEL_DIR = get_settings().embedding_model_dir
pytestmark = pytest.mark.skipif(
    not model_files_present(MODEL_DIR), reason="run: python -m app.rag.embeddings --download"
)


@pytest.fixture(scope="module")
def embedder() -> OnnxMiniLMEmbedder:
    return OnnxMiniLMEmbedder(MODEL_DIR)


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # vectors are L2-normalised


def test_embeddings_have_expected_shape_and_semantics(embedder) -> None:
    refund, money_back, weather = embedder.embed(
        ["How long does a refund take?", "When will I get my money back?", "Is it raining today?"]
    )
    assert len(refund) == EMBEDDING_DIM
    assert _cos(refund, money_back) > _cos(refund, weather) + 0.2


def test_missing_model_raises_instead_of_downloading(tmp_path) -> None:
    from app.rag.embeddings import EmbeddingModelMissingError

    with pytest.raises(EmbeddingModelMissingError):
        OnnxMiniLMEmbedder(tmp_path / "nowhere")


@pytest.fixture
def block_internet(monkeypatch):
    """Any attempt to open a non-loopback network connection fails the test."""
    real_connect = socket.socket.connect

    def guarded_connect(self, address):  # noqa: ANN001, ANN202
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"Network access attempted: {address}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(
        socket,
        "create_connection",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError(f"Network access attempted: {a}")),
    )


def test_ingest_and_semantic_retrieval_work_offline(db, embedder, block_internet) -> None:
    client = chromadb.EphemeralClient(settings=chroma_settings())
    store = KnowledgeStore(client, embedder, f"offline_{uuid.uuid4().hex[:8]}")
    results = ingest_directory(db, store, get_settings().kb_docs_dir)
    assert all(r.status == "indexed" for r in results)

    # Paraphrased questions (little word overlap with the documents) still find the right file.
    cases = {
        "Can I send back a hoodie I bought on clearance?": "returns_and_refunds.md",
        "Is the watch fine to wear in a pool?": "product_care.md",
        "Do you deliver to America?": "shipping_and_delivery.md",
        "Can someone at your company see my password?": "privacy_and_account.md",
    }
    for question, expected in cases.items():
        hits = retrieve(store, question, k=4, min_score=0.2)
        assert hits and hits[0].source == expected, (question, [(h.source, h.score) for h in hits])
