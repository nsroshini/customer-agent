"""Local sentence embeddings: all-MiniLM-L6-v2 through ONNX Runtime on the CPU (no PyTorch).

The model is stored inside the project (data/models/) and downloaded only by the explicit
setup command below. At runtime a missing model is an error, never a silent download, so the
app does not reach the internet once it has been set up.

Setup (one time, needs internet):
    .venv\\Scripts\\python -m app.rag.embeddings --download
"""

import argparse
import sys
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2

from app.core.config import get_settings

REQUIRED_FILES = (
    "config.json",
    "model.onnx",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.txt",
)
EMBEDDING_DIM = 384


class EmbeddingModelMissingError(RuntimeError):
    pass


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def model_files_present(model_dir: Path) -> bool:
    folder = model_dir / ONNXMiniLM_L6_V2.EXTRACTED_FOLDER_NAME
    return all((folder / name).is_file() for name in REQUIRED_FILES)


def _make_onnx_function(model_dir: Path) -> ONNXMiniLM_L6_V2:
    # Subclass only to redirect Chroma's download location into the project.
    local_cls = type("LocalONNXMiniLM", (ONNXMiniLM_L6_V2,), {"DOWNLOAD_PATH": model_dir})
    return local_cls(preferred_providers=["CPUExecutionProvider"])


class OnnxMiniLMEmbedder:
    name = "all-MiniLM-L6-v2 (onnx, cpu)"

    def __init__(self, model_dir: Path) -> None:
        if not model_files_present(model_dir):
            raise EmbeddingModelMissingError(
                f"Embedding model not found in {model_dir}. "
                "Run once with internet access: python -m app.rag.embeddings --download"
            )
        self._fn = _make_onnx_function(model_dir)

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return [vector.tolist() for vector in self._fn(texts)]


def download_model(model_dir: Path) -> None:
    """Download (with Chroma's built-in SHA-256 check) and extract the model."""
    model_dir.mkdir(parents=True, exist_ok=True)
    fn = _make_onnx_function(model_dir)
    fn._download_model_if_not_exists()  # noqa: SLF001  (Chroma's own verified downloader)
    archive = model_dir / ONNXMiniLM_L6_V2.ARCHIVE_FILENAME
    if archive.exists():
        archive.unlink()  # keep only the extracted files


@lru_cache
def get_embedder() -> Embedder:
    return OnnxMiniLMEmbedder(get_settings().embedding_model_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage the local embedding model.")
    parser.add_argument("--download", action="store_true", help="download the model (one time)")
    args = parser.parse_args()
    model_dir = get_settings().embedding_model_dir

    if args.download and not model_files_present(model_dir):
        print(f"Downloading all-MiniLM-L6-v2 (ONNX) to {model_dir} ...")
        download_model(model_dir)
    if not model_files_present(model_dir):
        print("Model missing. Run with --download (needs internet once).")
        return 1
    size_mb = sum(f.stat().st_size for f in model_dir.rglob("*") if f.is_file()) / 2**20
    vector = OnnxMiniLMEmbedder(model_dir).embed(["test"])[0]
    print(f"Model ready at {model_dir} ({size_mb:.1f} MB), embedding dim = {len(vector)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
