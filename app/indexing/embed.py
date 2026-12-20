"""Embedding (chunking-embedding-architecture, section 6). Shared with query time.

`Embedder` is the interface the rest of the code uses, so tests pass a fake.
"""
import hashlib
import math
import re
from typing import Protocol

import numpy as np

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIM = 384
BATCH = 64
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    model_name: str
    model_version: str
    dim: int

    def embed_passages(self, texts: list[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...
    def count_tokens(self, text: str) -> int: ...


def unit(matrix: np.ndarray) -> np.ndarray:
    matrix = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    return matrix / np.where(norms == 0, 1, norms)


class FastEmbedder:
    """bge-small through fastembed: CPU only, no PyTorch."""

    model_name = MODEL_NAME
    dim = DIM

    def __init__(self, cache_dir: str | None = None):
        import fastembed
        from fastembed import TextEmbedding
        self._model = TextEmbedding(MODEL_NAME, cache_dir=cache_dir)
        self._tokenizer = self._model.model.tokenizer
        self.model_version = f"fastembed-{fastembed.__version__}"

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, DIM), dtype=np.float32)
        return unit(np.array(list(self._model.embed(texts, batch_size=BATCH))))

    def embed_query(self, text: str) -> np.ndarray:
        return unit(np.array(list(self._model.embed([QUERY_PREFIX + text]))))[0]

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text).ids)


class FakeEmbedder:
    """Deterministic bag-of-words vectors for tests: same words, similar vectors."""

    model_name = "fake"
    model_version = "1"
    dim = DIM

    def __init__(self):
        self.calls = 0  # number of passages embedded

    def _vector(self, text: str) -> np.ndarray:
        vec = np.zeros(DIM, dtype=np.float32)
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIM] += 1.0
        return vec

    def embed_passages(self, texts):
        self.calls += len(texts)
        return unit(np.array([self._vector(t) for t in texts])) if texts else np.zeros((0, DIM), np.float32)

    def embed_query(self, text):
        return unit(self._vector(text))

    def count_tokens(self, text):
        return approx_tokens(text)


def approx_tokens(text: str) -> int:
    """Rough WordPiece count: words and punctuation, with a margin for sub-words."""
    return math.ceil(len(re.findall(r"\w+|[^\w\s]", text)) * 1.3)


def to_blob(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def embed_with_reuse(texts_by_hash: dict[str, str], previous: dict[str, bytes],
                     embedder: Embedder) -> tuple[dict[str, bytes], int]:
    """Vectors for each content hash. A hash seen in the previous build is not embedded again.

    Returns the vectors and the number of passages that were newly embedded.
    """
    vectors = {h: previous[h] for h in texts_by_hash if h in previous}
    todo = [h for h in texts_by_hash if h not in vectors]
    if todo:
        embedded = embedder.embed_passages([texts_by_hash[h] for h in todo])
        for h, vec in zip(todo, embedded):
            vectors[h] = to_blob(vec)
    return vectors, len(todo)
