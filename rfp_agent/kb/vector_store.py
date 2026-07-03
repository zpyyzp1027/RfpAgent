"""ChromaDB-based vector store for semantic matching."""

from pathlib import Path
from typing import Optional

import chromadb
from chromadb.config import Settings

from rfp_agent.config import CHROMA_DIR


class VectorStore:
    """Vector storage using ChromaDB for semantic similarity search."""

    COLLECTION_NAME = "rfp_cases"

    def __init__(self, persist_dir: Optional[Path] = None):
        self.persist_dir = persist_dir or CHROMA_DIR
        self._client = None
        self._collection = None

    def open(self):
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(
            path=str(self.persist_dir),
            settings=Settings(anonymized_telemetry=False),
        )
        self._collection = self._client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *args):
        pass

    @property
    def collection(self):
        if self._collection is None:
            self.open()
        return self._collection

    def add(
        self,
        case_id: str,
        text: str,
        metadata: Optional[dict] = None,
    ):
        """Add a single case to the vector store."""
        self.collection.upsert(
            ids=[case_id],
            documents=[text],
            metadatas=[metadata or {}],
        )

    def add_batch(
        self,
        ids: list[str],
        texts: list[str],
        metadatas: Optional[list[dict]] = None,
    ):
        """Add multiple cases to the vector store."""
        if not ids:
            return
        batch_size = 500
        for i in range(0, len(ids), batch_size):
            batch_ids = ids[i:i + batch_size]
            batch_texts = texts[i:i + batch_size]
            batch_meta = metadatas[i:i + batch_size] if metadatas else None
            self.collection.upsert(
                ids=batch_ids,
                documents=batch_texts,
                metadatas=batch_meta,
            )

    def search(
        self,
        query_text: str,
        n_results: int = 5,
        where: Optional[dict] = None,
    ) -> list[tuple[str, float]]:
        """Search for similar cases.

        Returns list of (case_id, similarity_score) tuples.
        ChromaDB returns cosine distance; we convert to similarity.
        """
        kwargs = {
            "query_texts": [query_text],
            "n_results": min(n_results, self.collection.count() or 1),
        }
        if where:
            kwargs["where"] = where

        results = self.collection.query(**kwargs)

        if not results["ids"] or not results["ids"][0]:
            return []

        pairs = []
        for case_id, distance in zip(results["ids"][0], results["distances"][0]):
            similarity = 1.0 - distance
            pairs.append((case_id, similarity))
        return pairs

    def search_batch(
        self,
        query_texts: list[str],
        n_results: int = 3,
    ) -> list[list[tuple[str, float]]]:
        """Batch semantic search — one query per input text.

        Returns a list (one per query) of (case_id, similarity) lists.
        ChromaDB supports multi-query natively, much faster than N single calls.
        """
        if not query_texts:
            return []
        cap = self.collection.count() or 1
        n = min(n_results, cap)
        batch_size = 200
        all_results: list[list[tuple[str, float]]] = []
        for start in range(0, len(query_texts), batch_size):
            batch = query_texts[start:start + batch_size]
            raw = self.collection.query(query_texts=batch, n_results=n)
            for ids, dists in zip(raw["ids"], raw["distances"]):
                pairs = [(cid, 1.0 - d) for cid, d in zip(ids, dists)]
                all_results.append(pairs)
        return all_results

    def count(self) -> int:
        return self.collection.count()

    def delete_by_ids(self, ids: list[str]):
        if ids:
            self.collection.delete(ids=ids)
