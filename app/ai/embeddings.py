"""Vetores semânticos da OpenAI e vetores léxicos por hash determinístico."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata

from app.core.config import get_settings

_TOKEN = re.compile(r"[a-z0-9]{2,}")
STOP = set("de da do das dos a o as os e em no na nos nas um uma para por com que se ao aos ou sua seu suas seus "
           "como mais ser foi sao pelo pela pelos pelas este esta isso essa esse qual quais meu minha".split())


def _tokens(texto: str) -> list[str]:
    t = unicodedata.normalize("NFKD", texto.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in _TOKEN.findall(t) if w not in STOP]


def _radical(w: str) -> str:
    for suf in ("coes", "cao", "mente", "idade", "s"):
        if len(w) > 5 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def embed_hash(texto: str, dim: int) -> list[float]:
    v = [0.0] * dim
    toks = [_radical(w) for w in _tokens(texto)]
    feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:], strict=False)]
    for f in feats:
        h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
        v[h % dim] += 1.0 if (h >> 63) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def nome_modelo() -> str:
    s = get_settings()
    return f"{s.embeddings_provedor}:{s.embeddings_modelo}:{s.embeddings_dimensao}"


def gerar(textos: list[str]) -> list[list[float]]:
    s = get_settings()
    dim = s.embeddings_dimensao
    if s.embeddings_provedor == "hash":
        return [embed_hash(t, dim) for t in textos]
    if not textos:
        return []
    if not s.openai_api_key:
        raise RuntimeError("Configure OPENAI_API_KEY para gerar embeddings pela OpenAI.")

    from openai import OpenAI

    saida: list[list[float]] = []
    with OpenAI(api_key=s.openai_api_key, timeout=60, max_retries=2) as cliente:
        for i in range(0, len(textos), 96):
            r = cliente.embeddings.create(model=s.embeddings_modelo, input=textos[i:i + 96], dimensions=dim)
            saida.extend(d.embedding for d in sorted(r.data, key=lambda d: d.index))
    return saida
