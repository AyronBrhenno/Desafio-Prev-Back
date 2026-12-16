"""Normalização de campos e extração determinística de dados estruturados de textos."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from math import isfinite

from app.security.pii import cpf_valido

DATA_RE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b")
DATA_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")

SINONIMOS = {  # chaves de arquivos estruturados → campos canônicos do catálogo
    "nascimento": "data_nascimento", "data_de_nascimento": "data_nascimento", "dt_nascimento": "data_nascimento",
    "obito": "data_obito", "data_do_obito": "data_obito", "data_de_obito": "data_obito",
    "inicio": "periodo_inicio", "data_inicio": "periodo_inicio", "periodo_inicial": "periodo_inicio",
    "fim": "periodo_fim", "data_fim": "periodo_fim", "periodo_final": "periodo_fim",
    "email": "email_contato", "e_mail": "email_contato", "telefone": "telefone_contato", "celular": "telefone_contato",
    "orgao": "orgao_origem", "lotacao": "orgao_origem",
}


def chave_canonica(chave: str) -> str:
    t = unicodedata.normalize("NFKD", chave.split(".")[-1].split("[")[0].lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return SINONIMOS.get(t, t)


def normalizar_data(valor: str) -> str | None:
    v = (valor or "").strip()
    m = DATA_ISO_RE.search(v)
    try:
        if m:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        m = DATA_RE.search(v)
        if m:
            return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
    except ValueError:
        return None
    return None


def normalizar_valor(campo: str, valor: str) -> str:
    v = re.sub(r"\s+", " ", (valor or "").strip())
    if campo.startswith("data") or campo.startswith("periodo"):
        return normalizar_data(v) or v
    if campo in ("email_contato",):
        return v.lower()
    if campo in ("telefone_contato",):
        return re.sub(r"\D", "", v)
    return v


def datas_no_texto(texto: str) -> list[str]:
    out = []
    for m in DATA_RE.finditer(texto):
        d = normalizar_data(m.group())
        if d:
            out.append(d)
    return out


def cpfs_validos(texto: str) -> list[str]:
    return [m.group() for m in CPF_RE.finditer(texto) if cpf_valido(m.group())]


def validar_campo(tipo: str, valor, opcoes: list[str] | None = None) -> str | None:
    """Retorna mensagem de erro ou None. Não completa valores ausentes."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return "ausente"
    s = str(valor)
    if tipo == "data":
        d = normalizar_data(s)
        if not d:
            return "data inválida"
        if datetime.fromisoformat(d).date() > date.today():
            return "data no futuro"
    elif tipo == "email" and not EMAIL_RE.fullmatch(s.strip()):
        return "e-mail inválido"
    elif tipo == "telefone" and not (10 <= len(re.sub(r"\D", "", s)) <= 13):
        return "telefone inválido"
    elif tipo == "numero":
        try:
            if not isfinite(float(s.replace(",", "."))):
                return "número inválido"
        except ValueError:
            return "número inválido"
    elif tipo == "opcao" and opcoes is not None and valor not in opcoes:
        return "opção inválida"
    return None
