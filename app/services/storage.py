"""Armazenamento de originais em volume persistente, endereçado por conteúdo (SHA-256). Somente leitura após gravação."""

from __future__ import annotations

import os
from pathlib import Path

from app.core.config import get_settings


def _raiz() -> Path:
    r = Path(get_settings().storage_dir).resolve()
    r.mkdir(parents=True, exist_ok=True)
    return r


def salvar(sha256: str, extensao: str, conteudo: bytes) -> str:
    rel = Path("originais") / sha256[:2] / f"{sha256}.{extensao}"
    destino = _raiz() / rel
    if not destino.exists():
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_suffix(".tmp")
        tmp.write_bytes(conteudo)
        os.replace(tmp, destino)  # gravação atômica
        try:
            os.chmod(destino, 0o440)
        except OSError:
            pass
    return rel.as_posix()


def ler(caminho_relativo: str) -> bytes:
    raiz = _raiz()
    alvo = (raiz / caminho_relativo).resolve()
    if raiz not in alvo.parents:
        raise PermissionError("Caminho fora do armazenamento.")
    return alvo.read_bytes()
