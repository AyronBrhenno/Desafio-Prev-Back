"""Detecção e mascaramento de dados pessoais (CPF, e-mail, telefone, tokens) para logs e provedores externos."""

from __future__ import annotations

import re
from typing import Any

CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
# CPF publicado parcialmente mascarado (ex.: ***.123.456-** ou 123.***.***-45), típico de editais com listas nominais.
CPF_MASCARADO_RE = re.compile(r"(?<![\w*])(?=[\d.*-]{14}(?![\w*]))(?=[^*\s]*\*)(?:\*{3}|\d{3})\.(?:\*{3}|\d{3})\.(?:\*{3}|\d{3})-(?:\*{2}|\d{2})")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
TELEFONE_RE = re.compile(r"(?<!\d)(?:\(?\d{2}\)?\s?)?9?\d{4}-?\d{4}(?!\d)")
BEARER_RE = re.compile(r"(?i)(bearer\s+[\w.~+/=-]+|sk-[a-z0-9_-]{8,}|eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+)")
CHAVES_SENSIVEIS = {"senha", "password", "token", "access_token", "refresh_token", "authorization", "api_key", "cpf", "segredo"}


def mascarar_texto(texto: str | None) -> str:
    if not texto:
        return texto or ""
    t = BEARER_RE.sub("[CREDENCIAL]", texto)
    t = CPF_RE.sub("[CPF]", t)
    t = EMAIL_RE.sub("[EMAIL]", t)
    return t


def mascarar_estrutura(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: ("[REMOVIDO]" if str(k).lower() in CHAVES_SENSIVEIS else mascarar_estrutura(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mascarar_estrutura(v) for v in obj]
    if isinstance(obj, str):
        return mascarar_texto(obj)
    return obj


def lista_de_pessoas(texto: str, minimo: int = 3) -> bool:
    """Lista nominal (edital, convocação, relação de beneficiários) com vários CPFs parcialmente mascarados.

    O mascaramento parcial não anonimiza: nome + parte do CPF continua identificando a pessoa.
    """
    n = 0
    for _ in CPF_MASCARADO_RE.finditer(texto or ""):
        n += 1
        if n >= minimo:
            return True
    return False


def contem_cpf(texto: str) -> bool:
    """CPF com dígitos verificadores válidos (reduz falsos positivos de números quaisquer)."""
    for m in CPF_RE.finditer(texto or ""):
        if cpf_valido(m.group()):
            return True
    return False


def cpf_valido(cpf: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", cpf)]
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for i in (9, 10):
        s = sum(d[j] * ((i + 1) - j) for j in range(i))
        dv = (s * 10) % 11 % 10
        if dv != d[i]:
            return False
    return True


def minimizar_para_provedor(texto: str) -> str:
    """Remove identificadores antes de enviar conteúdo a provedores externos de IA."""
    t = mascarar_texto(texto)
    return TELEFONE_RE.sub("[TELEFONE]", t)
