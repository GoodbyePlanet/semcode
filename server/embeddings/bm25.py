from __future__ import annotations

import asyncio

from fastembed.sparse.bm25 import Bm25
from fastembed.sparse.sparse_embedding_base import SparseEmbedding

from server.embeddings.code_tokenizer import split_code_identifiers
from server.store.base import SparseVector

_provider: BM25SparseProvider | None = None


def _to_sparse_vector(embedding: SparseEmbedding) -> SparseVector:
    # fastembed's query weights are integers, which not every vector store accepts.
    return SparseVector(
        indices=embedding.indices.tolist(),
        values=[float(v) for v in embedding.values],
    )


class BM25SparseProvider:
    def __init__(self) -> None:
        self._model = Bm25("Qdrant/bm25")

    async def embed_batch(self, texts: list[str]) -> list[SparseVector]:
        prepared = [split_code_identifiers(t) for t in texts]
        loop = asyncio.get_running_loop()
        embeddings = await loop.run_in_executor(
            None, lambda: list(self._model.passage_embed(prepared))
        )
        return [_to_sparse_vector(e) for e in embeddings]

    async def embed_query(self, text: str) -> SparseVector:
        prepared = split_code_identifiers(text)
        loop = asyncio.get_running_loop()
        [embedding] = await loop.run_in_executor(
            None, lambda: list(self._model.query_embed(prepared))
        )
        return _to_sparse_vector(embedding)


def get_sparse_embedding_provider() -> BM25SparseProvider:
    global _provider
    if _provider is None:
        _provider = BM25SparseProvider()
    return _provider


async def close_sparse_embedding_provider() -> None:
    global _provider
    _provider = None
