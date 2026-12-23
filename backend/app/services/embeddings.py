"""Embedding providers. `hash` is a deterministic, dependency-free feature-hashing embedder (good enough
for lexical-semantic retrieval in dev/CI); `openai` uses a real embedding model."""
from __future__ import annotations

import hashlib
import math

import httpx

from ..config import settings
from .nlp import content_tokens


def _hash_embed(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    toks = content_tokens(text)
    feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
    for f in feats:
        h = hashlib.blake2b(f.encode(), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % dim
        sign = 1.0 if h[4] & 1 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


async def embed_texts(texts: list[str]) -> list[list[float]]:
    dim = settings.embedding_dim
    if settings.embedding_provider == "openai" and settings.openai_api_key:
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=30) as client:
            for i in range(0, len(texts), 96):
                batch = texts[i : i + 96]
                r = await client.post(
                    "https://api.openai.com/v1/embeddings",
                    headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                    json={"model": settings.openai_embedding_model, "input": batch, "dimensions": dim},
                )
                r.raise_for_status()
                out.extend(d["embedding"] for d in r.json()["data"])
        return out
    return [_hash_embed(t, dim) for t in texts]


async def embed_one(text: str) -> list[float]:
    return (await embed_texts([text]))[0]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)
