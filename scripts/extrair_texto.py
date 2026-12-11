"""Extrai texto dos documentos baixados (documentos_originais/) para dados/texto/*.txt.

Suporta PDF (PyMuPDF, com pypdf como alternativa), DOCX/XLSX/PPTX/ODT (lendo o XML interno) e CSV/TXT.
PDFs escaneados (sem camada de texto) são listados em dados/texto/_sem_texto.txt para OCR posterior.
Uso:  python -I scripts/extrair_texto.py
"""
import re
import sys
import zipfile
from pathlib import Path

try:
    import pymupdf  # muito mais rápido em PDFs grandes
except ImportError:
    pymupdf = None
from pypdf import PdfReader

PROJ = Path(__file__).resolve().parent.parent
ROOT = PROJ / "dados"
SRC, OUT = PROJ / "documentos_originais", ROOT / "texto"


def xml_text(zf: zipfile.ZipFile, pattern: str) -> str:
    parts = []
    for name in sorted(n for n in zf.namelist() if re.fullmatch(pattern, n)):
        xml = zf.read(name).decode("utf-8", "ignore")
        xml = re.sub(r"</(w:p|a:p|text:p|row)>", "\n", xml)
        xml = re.sub(r"</(c|w:tab)>|<w:tab/>", "\t", xml)
        parts.append(re.sub(r"<[^>]+>", "", xml))
    return "\n".join(parts)


def extract(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        if pymupdf:
            with pymupdf.open(path) as doc:
                return "\n\n".join(f"[página {i + 1}]\n{page.get_text()}" for i, page in enumerate(doc))
        reader = PdfReader(path)
        return "\n\n".join(f"[página {i + 1}]\n{p.extract_text() or ''}" for i, p in enumerate(reader.pages))
    if ext in (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".xlsm"):
        with zipfile.ZipFile(path) as zf:
            if ext == ".docx":
                return xml_text(zf, r"word/document\.xml")
            if ext == ".pptx":
                return xml_text(zf, r"ppt/slides/slide\d+\.xml")
            if ext in (".odt", ".ods"):
                return xml_text(zf, r"content\.xml")
            return xml_text(zf, r"xl/sharedStrings\.xml") + "\n" + xml_text(zf, r"xl/worksheets/sheet\d+\.xml")
    if ext in (".csv", ".txt", ".json", ".xml"):
        return path.read_text(encoding="utf-8", errors="ignore")
    return ""


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    sem_texto, ok = [], 0
    for f in sorted(SRC.rglob("*")):
        if not f.is_file() or f.suffix == ".part":
            continue
        dest = OUT / (f.relative_to(SRC).as_posix().replace("/", "__") + ".txt")
        if dest.exists():
            ok += 1
            continue
        try:
            text = extract(f)
        except Exception as e:  # arquivos corrompidos/protegidos
            print(f"[erro] {f.name}: {e}")
            continue
        if len(re.sub(r"\[página \d+\]|\s", "", text)) < 50:
            sem_texto.append(f.relative_to(PROJ).as_posix())
            continue
        tmp = dest.with_suffix(".tmp")  # escrita atômica: interrupção não deixa texto pela metade
        tmp.write_text(f"arquivo: {f.relative_to(PROJ).as_posix()}\n\n{text}", encoding="utf-8")
        tmp.replace(dest)
        ok += 1
        if ok % 100 == 0:
            print(f"{ok} extraídos...", flush=True)
    (OUT / "_sem_texto.txt").write_text("\n".join(sem_texto), encoding="utf-8")
    print(f"{ok} documentos com texto; {len(sem_texto)} sem texto (provável escaneado/imagem)")


if __name__ == "__main__":
    sys.exit(main())
