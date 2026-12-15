"""Embeddings semânticos (E5 local ou OpenAI) e vetores léxicos por hash."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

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


@lru_cache(maxsize=1)
def _carregar_e5(pasta: Path):
    from onnxruntime import InferenceSession, SessionOptions
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(pasta / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"), pad_token="<pad>")
    opcoes = SessionOptions()
    opcoes.intra_op_num_threads = 4
    sessao = InferenceSession(str(pasta / "model_quantized.onnx"), sess_options=opcoes,
                             providers=["CPUExecutionProvider"])
    return tokenizer, sessao


def _gerar_e5(textos: list[str], pasta: Path, consulta: bool) -> list[list[float]]:
    import numpy as np

    tokenizer, sessao = _carregar_e5(pasta)
    prefixo = "query: " if consulta else "passage: "
    entradas = {i.name for i in sessao.get_inputs()}
    vetores: list[list[float]] = []
    for start in range(0, len(textos), 8):
        lote = tokenizer.encode_batch([prefixo + t for t in textos[start:start + 8]])
        mascara = np.asarray([item.attention_mask for item in lote], dtype=np.int64)
        tensores = {
            "input_ids": np.asarray([item.ids for item in lote], dtype=np.int64),
            "attention_mask": mascara,
        }
        if "token_type_ids" in entradas:
            tensores["token_type_ids"] = np.asarray([item.type_ids for item in lote], dtype=np.int64)
        estados = sessao.run(["last_hidden_state"], tensores)[0]
        ativos = mascara[..., None].astype(np.float32)
        medios = (estados * ativos).sum(axis=1) / ativos.sum(axis=1).clip(min=1)
        normas = np.linalg.norm(medios, axis=1, keepdims=True).clip(min=1e-12)
        vetores.extend((medios / normas).tolist())
    return vetores


def gerar(textos: list[str], *, consulta: bool = False) -> list[list[float]]:
    s = get_settings()
    dim = s.embeddings_dimensao
    if not textos:
        return []
    if s.embeddings_provedor == "hash":
        return [embed_hash(t, dim) for t in textos]
    if s.embeddings_provedor == "local":
        if s.embeddings_modelo != "multilingual-e5-base-int8-v1" or dim != 768:
            raise ValueError("O provedor local usa o modelo multilingual-e5-base-int8-v1 e 768 dimensões.")
        return _gerar_e5(textos, s.embeddings_modelo_dir, consulta)
    if not s.openai_api_key:
        raise RuntimeError("Configure OPENAI_API_KEY para gerar embeddings pela OpenAI.")

    from openai import OpenAI

    saida: list[list[float]] = []
    with OpenAI(api_key=s.openai_api_key, timeout=60, max_retries=2) as cliente:
        for i in range(0, len(textos), 96):
            r = cliente.embeddings.create(model=s.embeddings_modelo, input=textos[i:i + 96], dimensions=dim)
            saida.extend(d.embedding for d in sorted(r.data, key=lambda d: d.index))
    return saida
