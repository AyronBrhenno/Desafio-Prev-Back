"""Carrega o catálogo versionado (data/catalogo/servicos.json) e expõe regras documentais."""

from __future__ import annotations

import json
import unicodedata
from functools import lru_cache
from pathlib import Path

CATALOGO = Path(__file__).resolve().parents[2] / "data" / "catalogo" / "servicos.json"


@lru_cache
def carregar() -> dict:
    return json.loads(CATALOGO.read_text(encoding="utf-8"))


def servicos() -> list[dict]:
    return carregar()["servicos"]


def servico(codigo: str) -> dict | None:
    return next((s for s in servicos() if s["codigo"] == codigo), None)


def tipos_documentais() -> dict:
    return carregar()["tipos_documentais"]


def rotulo_tipo(tipo: str) -> str:
    return tipos_documentais().get(tipo, {}).get("rotulo", tipo)


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def referencia_analise_documental(dados: dict) -> str | None:
    ref = dados.get("servico_referencia")
    return ref if isinstance(ref, str) and ref != "MTP04" and servico(ref) else None


def documentos_exigidos(codigo: str, dados: dict) -> list[dict]:
    """Lista documental aplicável, avaliando condições (ex.: ex-cônjuge exige comprovante de pensão alimentícia)."""
    s = servico(codigo)
    if not s:
        return []
    if codigo == "MTP04":  # Análise documental: confere contra a lista do serviço de referência
        ref = referencia_analise_documental(dados)
        return documentos_exigidos(ref, dados) if ref else []
    saida = []
    for d in s["documentos_exigidos"]:
        cond = d.get("condicao")
        if cond and str(dados.get(cond["campo"])) != str(cond["igual"]):
            continue
        saida.append(d)
    return saida


def classificar_tipo_documental(texto: str, nome_arquivo: str = "") -> str | None:
    """Classificação determinística por palavras-chave (texto + nome do arquivo). Maior número de ocorrências vence."""
    alvo = normalizar(f"{nome_arquivo} {texto[:20000]}")
    melhor, pontos = None, 0
    for tipo, cfg in tipos_documentais().items():
        p = sum(alvo.count(normalizar(k)) for k in cfg["palavras"])
        if normalizar(nome_arquivo) and any(normalizar(k) in normalizar(nome_arquivo) for k in cfg["palavras"]):
            p += 3
        if p > pontos:
            melhor, pontos = tipo, p
    return melhor


def classificar_servico(texto: str) -> tuple[str | None, list[tuple[str, int]]]:
    """Classificação de intenção por palavras-chave do catálogo. Retorna (melhor, ranking)."""
    alvo = normalizar(texto)
    ranking = []
    for s in servicos():
        pts = sum(3 if " " in k else 1 for k in s["palavras_chave"] if normalizar(k) in alvo)
        if pts:
            ranking.append((s["codigo"], pts))
    ranking.sort(key=lambda x: -x[1])
    return (ranking[0][0] if ranking else None), ranking
