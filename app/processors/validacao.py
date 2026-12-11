"""Validação de uploads: extensão permitida, tipo real (assinatura binária), tamanho, integridade e SHA-256."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass

import filetype

from app.core.config import get_settings
from app.core.errors import ArquivoInvalido

# extensão → (formato lógico, MIMEs reais aceitos; None = formato textual sem assinatura binária)
PERMITIDOS: dict[str, tuple[str, set[str] | None]] = {
    "pdf": ("pdf", {"application/pdf"}),
    "docx": ("docx", {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip"}),
    "xlsx": ("xlsx", {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/zip"}),
    "json": ("json", None),
    "csv": ("csv", None),
    "txt": ("texto", None),
    "mp3": ("audio", {"audio/mpeg"}),
    "wav": ("audio", {"audio/x-wav", "audio/wav"}),
    "ogg": ("audio", {"audio/ogg", "video/ogg"}),
    "oga": ("audio", {"audio/ogg"}),
    "webm": ("audio", {"video/webm", "audio/webm"}),
    "m4a": ("audio", {"audio/mp4", "video/mp4", "audio/m4a", "audio/x-m4a"}),
    "png": ("imagem", {"image/png"}),
    "jpg": ("imagem", {"image/jpeg"}),
    "jpeg": ("imagem", {"image/jpeg"}),
}


@dataclass(frozen=True)
class ArquivoValidado:
    nome: str
    extensao: str
    formato: str
    mime: str
    tamanho: int
    sha256: str


def _nome_seguro(nome: str) -> str:
    base = nome.replace("\\", "/").split("/")[-1].strip()
    base = "".join(c for c in base if c.isalnum() or c in " ._-()")
    return (base or "arquivo")[:200]


def _texto_valido(conteudo: bytes) -> str:
    if b"\x00" in conteudo[:8192]:
        raise ArquivoInvalido("O arquivo de texto contém conteúdo binário.")
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return conteudo.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ArquivoInvalido("Codificação de texto não reconhecida.")


def validar(nome: str, conteudo: bytes) -> ArquivoValidado:
    s = get_settings()
    nome = _nome_seguro(nome)
    ext = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    if ext not in PERMITIDOS:
        raise ArquivoInvalido(f"Extensão '.{ext}' não permitida.", {"permitidas": sorted(PERMITIDOS)})
    if not conteudo:
        raise ArquivoInvalido("Arquivo vazio.")
    limite = s.upload_max_mb * 1024 * 1024
    if len(conteudo) > limite:
        raise ArquivoInvalido(f"Arquivo excede o limite de {s.upload_max_mb} MB.")
    formato, mimes = PERMITIDOS[ext]
    tipo = filetype.guess(conteudo)
    if mimes is None:
        if tipo is not None:
            raise ArquivoInvalido(f"Conteúdo real ({tipo.mime}) não corresponde à extensão .{ext}.")
        texto = _texto_valido(conteudo)
        if ext == "json":
            try:
                json.loads(texto)
            except json.JSONDecodeError as e:
                raise ArquivoInvalido(f"JSON inválido: {e.msg} (linha {e.lineno}).") from e
        mime = {"json": "application/json", "csv": "text/csv", "txt": "text/plain"}[ext]
    else:
        if tipo is None or tipo.mime not in mimes:
            raise ArquivoInvalido(f"Conteúdo real ({tipo.mime if tipo else 'desconhecido'}) não corresponde à extensão .{ext}.")
        mime = tipo.mime
        _integridade(ext, conteudo)
    return ArquivoValidado(nome=nome, extensao=ext, formato=formato, mime=mime, tamanho=len(conteudo),
                           sha256=hashlib.sha256(conteudo).hexdigest())


def _integridade(ext: str, conteudo: bytes) -> None:
    try:
        if ext == "pdf":
            import pymupdf

            with pymupdf.open(stream=conteudo, filetype="pdf") as d:
                if d.needs_pass:
                    raise ArquivoInvalido("PDF protegido por senha não é aceito.")
                if d.page_count == 0:
                    raise ArquivoInvalido("PDF sem páginas.")
        elif ext in ("docx", "xlsx"):
            with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
                nomes = set(z.namelist())
                esperado = "word/document.xml" if ext == "docx" else "xl/workbook.xml"
                if esperado not in nomes:
                    raise ArquivoInvalido(f"Estrutura interna de .{ext} inválida.")
                if any(n.endswith("vbaProject.bin") for n in nomes):
                    raise ArquivoInvalido("Documentos com macros não são aceitos.")
                if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
                    raise ArquivoInvalido("Arquivo compactado excede o tamanho descompactado permitido.")
        elif ext in ("png", "jpg", "jpeg"):
            from PIL import Image

            Image.MAX_IMAGE_PIXELS = 60_000_000
            with Image.open(io.BytesIO(conteudo)) as im:
                im.verify()
    except ArquivoInvalido:
        raise
    except Exception as e:
        raise ArquivoInvalido(f"Arquivo corrompido ou ilegível: {type(e).__name__}.") from e
