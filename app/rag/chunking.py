"""Segmentação em chunks preservando página. Reconhece marcadores '[página N]' gerados na extração."""

from __future__ import annotations

import re
from dataclasses import dataclass

MARCADOR = re.compile(r"^\[p[áa]gina (\d+)\]\s*$", re.MULTILINE | re.IGNORECASE)


@dataclass
class Chunk:
    ordem: int
    texto: str
    pagina: int | None
    secao: str | None


def _paginas(texto: str) -> list[tuple[int | None, str]]:
    partes = MARCADOR.split(texto)
    if len(partes) == 1:
        return [(None, texto)]
    saida: list[tuple[int | None, str]] = []
    if partes[0].strip():
        saida.append((None, partes[0]))
    for i in range(1, len(partes), 2):
        saida.append((int(partes[i]), partes[i + 1]))
    return saida


def _limpar(t: str) -> str:
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    # junta linhas quebradas no meio de frases (comum em PDFs diagramados)
    t = re.sub(r"(?<![.:;!?\n])\n(?=[a-záéíóúâêôãõç0-9(])", " ", t)
    return t.strip()


def segmentar(texto: str, tamanho: int = 1100, sobreposicao: int = 180) -> list[Chunk]:
    chunks: list[Chunk] = []
    secao = None
    for pagina, conteudo in _paginas(texto):
        conteudo = _limpar(conteudo)
        if not conteudo:
            continue
        paragrafos = [p.strip() for p in re.split(r"\n\s*\n|\n(?=#)", conteudo) if p.strip()]
        buffer = ""
        for p in paragrafos:
            if p.startswith("#"):
                secao = p.lstrip("# ").strip()[:300]
            if len(buffer) + len(p) + 1 <= tamanho:
                buffer = f"{buffer}\n{p}" if buffer else p
                continue
            if buffer:
                chunks.append(Chunk(len(chunks), buffer, pagina, secao))
                buffer = buffer[-sobreposicao:] + "\n" + p if sobreposicao else p
            else:
                buffer = p
            while len(buffer) > tamanho:
                corte = buffer.rfind(" ", 0, tamanho)
                corte = corte if corte > tamanho // 2 else tamanho
                chunks.append(Chunk(len(chunks), buffer[:corte].strip(), pagina, secao))
                buffer = buffer[max(0, corte - sobreposicao):].strip()
        if buffer.strip() and len(buffer.strip()) >= 20:
            chunks.append(Chunk(len(chunks), buffer.strip(), pagina, secao))
    return chunks
