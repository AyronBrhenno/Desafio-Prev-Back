"""Carrega o catálogo versionado (data/catalogo/servicos.json) e expõe regras documentais."""

from __future__ import annotations

import json
import re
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
    campo = next(c for c in servico("MTP04")["campos"] if c["nome"] == "servico_referencia")
    return ref if ref in campo["opcoes"] else None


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


def documentos_obrigatorios_faltantes(codigo: str, dados: dict, presentes: set) -> list[dict]:
    return [d for d in documentos_exigidos(codigo, dados)
            if d["obrigatorio"] and d["tipo"] not in presentes]


def classificar_tipo_documental(texto: str, nome_arquivo: str = "") -> str | None:
    """Classifica pelo conteúdo. O nome do arquivo desempata tipos com a mesma pontuação."""
    alvo = normalizar(texto[:20000])
    nome = normalizar(nome_arquivo).replace("_", " ").replace("-", " ")
    melhor, pontuacao = None, (0, False)
    for tipo, cfg in tipos_documentais().items():
        termos = [normalizar(k) for k in cfg["palavras"]]
        p = sum(len(re.findall(rf"\b{re.escape(t)}\b", alvo)) if len(t) <= 3 else alvo.count(t) for t in termos)
        candidato = (p, any(t in nome for t in termos))
        if p and candidato > pontuacao:
            melhor, pontuacao = tipo, candidato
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
