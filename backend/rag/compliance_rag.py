"""ChromaDB-backed regulatory compliance RAG with offline keyword fallback."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

_DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "compliance_rules.md"
_EMBED_DIM = 128

_SYNONYM_MAP: dict[str, list[str]] = {
    "sector": ["concentration", "diversification", "technology", "idiosyncratic"],
    "concentration": ["sector", "diversification", "35%"],
    "wash": ["wash-sale", "30-day", "1091", "proxy", "harvest"],
    "sale": ["wash-sale", "30-day", "harvest"],
    "pep": ["edd", "kyc", "politically", "exposed", "aml", "prohibited"],
    "edd": ["pep", "kyc", "diligence", "aml"],
    "crypto": ["prohibited", "bito", "speculative", "digital"],
    "fee": ["expense", "ratio", "0.0075", "cost"],
    "expense": ["fee", "ratio", "0.0075", "cost"],
    "equity": ["suitability", "conservative", "moderate", "aggressive", "cap"],
}


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9_]+", text.lower())
    expanded: list[str] = list(tokens)
    for tok in tokens:
        if tok in _SYNONYM_MAP:
            expanded.extend(_SYNONYM_MAP[tok])
    return expanded


def _deterministic_embed(text: str, dim: int = _EMBED_DIM) -> list[float]:
    """Compute a deterministic normalized bag-of-tokens hash vector."""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] % 2 == 0) else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        vec = [v / norm for v in vec]
    return vec


class ComplianceRAG:
    """Regulatory knowledge-base retriever using ChromaDB with keyword fallback."""

    def __init__(
        self,
        rules_path: str | Path = _DEFAULT_RULES_PATH,
        persist_directory: str | Path | None = None,
    ) -> None:
        self.rules_path = Path(rules_path)
        self.chunks = self._load_chunks()
        self._collection: Any = None
        self._backend = "keyword"
        self._init_chromadb(persist_directory)

    def _load_chunks(self) -> list[str]:
        raw_text = self.rules_path.read_text(encoding="utf-8")
        sections = re.split(r"(?=^##\s+Rule\s+\d+)", raw_text, flags=re.MULTILINE)
        chunks = [sec.strip() for sec in sections if sec.strip().startswith("## Rule")]
        if not chunks:
            chunks = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
        return chunks

    def _init_chromadb(self, persist_directory: str | Path | None) -> None:
        try:
            import chromadb  # type: ignore[import-not-found]

            client = (
                chromadb.PersistentClient(path=str(persist_directory))
                if persist_directory
                else chromadb.EphemeralClient()
            )
            collection = client.get_or_create_collection(
                name="fiduciary_compliance_rules",
                metadata={"hnsw:space": "cosine"},
            )
            if collection.count() == 0 and self.chunks:
                ids = [f"rule_{i + 1}" for i in range(len(self.chunks))]
                embeddings = [_deterministic_embed(c) for c in self.chunks]
                collection.add(
                    ids=ids,
                    documents=self.chunks,
                    embeddings=embeddings,
                )
            self._collection = collection
            self._backend = "chromadb"
        except Exception:
            self._collection = None
            self._backend = "keyword"

    def _keyword_retrieve(self, query: str, top_k: int) -> list[str]:
        query_tokens = set(_tokenize(query))
        scored: list[tuple[float, int, str]] = []
        for idx, chunk in enumerate(self.chunks):
            chunk_tokens = _tokenize(chunk)
            chunk_set = set(chunk_tokens)
            overlap = len(query_tokens & chunk_set)
            freq_bonus = sum(chunk_tokens.count(tok) for tok in query_tokens) * 0.1
            scored.append((overlap + freq_bonus, -idx, chunk))
        scored.sort(reverse=True)
        return [item[2] for item in scored[:top_k]]

    def retrieve_rules(self, query: str, top_k: int = 3) -> list[str]:
        """Retrieve the top-k most relevant compliance rules for a query."""
        if not self.chunks or top_k <= 0:
            return []

        k = min(top_k, len(self.chunks))
        if self._collection is not None:
            try:
                query_emb = _deterministic_embed(query)
                res = self._collection.query(
                    query_embeddings=[query_emb],
                    n_results=k,
                )
                docs = res.get("documents", [[]])[0]
                if docs:
                    return list(docs)
            except Exception:
                pass

        return self._keyword_retrieve(query, k)
