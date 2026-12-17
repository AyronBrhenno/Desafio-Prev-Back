"""Filtro local de linguagem ofensiva para mensagens e formulários."""

from __future__ import annotations

import re
import unicodedata

AVISO = (
    "A mensagem contém linguagem ofensiva. Por favor, reformule o texto com respeito e tente novamente. "
    "Nenhum protocolo foi criado."
)

_OFENSAS = re.compile(
    r"\b(?:arrombad[oa]s?|babacas?|caralhos?|desgracad[oa]s?|fdps?|foder|fodase|idiotas?|imbeci[ls]"
    r"|merdas?|porras?|putarias?|vtnc|vsf|filh[oa]s?\W+d[ae]\W+putas?|fod[ae]\W+se"
    r"|vai\W+tomar\W+n[ou]\W+cu)\b"
)
_INSULTOS_DIRETOS = re.compile(
    r"\b(?:(?:voce\W+e|voces\W+sao)\W+(?:(?:um|uma|uns|umas)\W+)?|seu\W+|sua\W+)"
    r"(?:burr[oa]s?|inute(?:l|is)|lixo|bestas?)\b"
)


def _ofensivo(texto: str) -> bool:
    normalizado = "".join(
        caractere for caractere in unicodedata.normalize("NFKD", texto.casefold())
        if unicodedata.category(caractere) not in {"Mn", "Cf"}
    )
    return bool(_OFENSAS.search(normalizado) or _INSULTOS_DIRETOS.search(normalizado))


def contem_ofensa(*conteudos: object) -> bool:
    """Verifica textos e valores de estruturas JSON sem alterar o conteúdo."""
    pendentes = list(conteudos)
    while pendentes:
        atual = pendentes.pop()
        if isinstance(atual, str) and _ofensivo(atual):
            return True
        if isinstance(atual, dict):
            pendentes.extend(atual.values())
        elif isinstance(atual, list):
            pendentes.extend(atual)
    return False
