"""Extração de texto, tabelas e registros por formato, com rastreabilidade (página/linha/trecho).

Bibliotecas: PyMuPDF (texto PDF), pdfplumber (tabelas PDF), python-docx, pandas/openpyxl (XLSX/CSV)
e json (stdlib). O OCR e a transcrição de áudio usam a API da OpenAI.
Falhas de leitura geram `erro` no resultado e nunca interrompem o serviço.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass, field

from app.ai import ocr

log = logging.getLogger("mtprev.extracao")
MIN_TEXTO_PAGINA = 25  # abaixo disso a página é considerada digitalizada → OCR


@dataclass
class Trecho:
    tipo: str  # texto | tabela | registro | transcricao
    texto: str
    pagina: int | None = None
    linha: int | None = None
    metodo: str = ""
    campo: str | None = None


@dataclass
class ResultadoExtracao:
    metodo: str
    trechos: list[Trecho] = field(default_factory=list)
    paginas: int | None = None
    erro: str | None = None
    avisos: list[str] = field(default_factory=list)

    @property
    def texto(self) -> str:
        return "\n".join(t.texto for t in self.trechos if t.tipo in ("texto", "transcricao", "registro"))


def extrair_pdf(conteudo: bytes, idioma_ocr: str = "por") -> ResultadoExtracao:
    import pdfplumber
    import pymupdf

    res = ResultadoExtracao(metodo="pymupdf")
    usou_ocr = False
    with pymupdf.open(stream=conteudo, filetype="pdf") as doc:
        res.paginas = doc.page_count
        for i, page in enumerate(doc, start=1):
            texto = page.get_text("text").strip()
            if len(texto) >= MIN_TEXTO_PAGINA:
                res.trechos.append(Trecho("texto", texto, pagina=i, metodo="pymupdf"))
                continue
            if not ocr.disponivel():
                res.avisos.append(f"Página {i} sem camada de texto e OCR indisponível (OpenAI não configurada).")
                continue
            try:
                pix = page.get_pixmap(dpi=300)
                texto_ocr = ocr.ler_imagem(pix.tobytes("png"), idioma_ocr)
                usou_ocr = True
                if texto_ocr:
                    res.trechos.append(Trecho("texto", texto_ocr, pagina=i, metodo=ocr.METODO))
                else:
                    res.avisos.append(f"OCR não reconheceu texto na página {i}.")
            except Exception as e:  # pragma: no cover - depende do ambiente
                res.avisos.append(f"Falha de OCR na página {i}: {type(e).__name__}.")
    try:
        with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
            for i, pg in enumerate(pdf.pages[:50], start=1):
                for t in pg.extract_tables() or []:
                    linhas = [" | ".join((c or "").strip() for c in linha) for linha in t if any(linha)]
                    if linhas:
                        res.trechos.append(Trecho("tabela", "\n".join(linhas), pagina=i, metodo="pdfplumber"))
    except Exception as e:
        res.avisos.append(f"Extração de tabelas falhou: {type(e).__name__}.")
    if usou_ocr:
        res.metodo = f"pymupdf+{ocr.METODO}" if any(t.metodo == "pymupdf" for t in res.trechos) else ocr.METODO
    if not any(t.tipo == "texto" for t in res.trechos):
        res.erro = "Nenhum texto legível foi extraído do PDF."
    return res


def extrair_imagem(conteudo: bytes, idioma_ocr: str = "por") -> ResultadoExtracao:
    res = ResultadoExtracao(metodo=ocr.METODO, paginas=1)
    if not ocr.disponivel():
        res.erro = "OCR indisponível (OpenAI não configurada)."
        return res
    texto = ocr.ler_imagem(conteudo, idioma_ocr)
    if texto:
        res.trechos.append(Trecho("texto", texto, pagina=1, metodo=ocr.METODO))
    else:
        res.erro = "OCR não reconheceu texto na imagem."
    return res


def extrair_docx(conteudo: bytes) -> ResultadoExtracao:
    import docx

    res = ResultadoExtracao(metodo="python-docx")
    d = docx.Document(io.BytesIO(conteudo))
    for i, p in enumerate(d.paragraphs, start=1):
        if p.text.strip():
            res.trechos.append(Trecho("texto", p.text.strip(), linha=i, metodo="python-docx"))
    for ti, tabela in enumerate(d.tables, start=1):
        linhas = [" | ".join(c.text.strip() for c in row.cells) for row in tabela.rows]
        res.trechos.append(Trecho("tabela", "\n".join(linhas), linha=ti, metodo="python-docx"))
        for row in tabela.rows:  # tabelas chave | valor viram campos
            cel = [c.text.strip() for c in row.cells]
            if len(cel) == 2 and cel[0] and cel[1]:
                res.trechos.append(Trecho("registro", f"{cel[0]}: {cel[1]}", linha=ti, metodo="python-docx", campo=cel[0]))
    if not res.trechos:
        res.erro = "Documento DOCX sem conteúdo textual."
    return res


def _achatar(obj, prefixo: str = "") -> list[tuple[str, str]]:
    itens: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            itens += _achatar(v, f"{prefixo}.{k}" if prefixo else str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            itens += _achatar(v, f"{prefixo}[{i}]")
    else:
        itens.append((prefixo, "" if obj is None else str(obj)))
    return itens


def extrair_json(conteudo: bytes) -> ResultadoExtracao:
    res = ResultadoExtracao(metodo="json")
    dados = json.loads(conteudo.decode("utf-8-sig"))
    for i, (k, v) in enumerate(_achatar(dados)[:2000], start=1):
        res.trechos.append(Trecho("registro", f"{k}: {v}", linha=i, metodo="json", campo=k))
    if not res.trechos:
        res.erro = "JSON sem dados."
    return res


def _decodificar(conteudo: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return conteudo.decode(enc)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("utf-8", errors="replace")


def extrair_csv(conteudo: bytes) -> ResultadoExtracao:
    res = ResultadoExtracao(metodo="csv")
    texto = _decodificar(conteudo)
    try:
        dialeto = csv.Sniffer().sniff(texto[:4096], delimiters=",;\t|")
    except csv.Error:
        dialeto = csv.excel
    leitor = csv.DictReader(io.StringIO(texto), dialect=dialeto)
    vistos: set[tuple] = set()
    for i, linha in enumerate(leitor, start=2):  # linha 1 = cabeçalho
        if i > 5000:
            res.avisos.append("CSV truncado em 5000 linhas.")
            break
        chave = tuple(sorted((k or "", v or "") for k, v in linha.items()))
        if chave in vistos:
            res.avisos.append(f"Linha {i} duplicada ignorada.")
            continue
        vistos.add(chave)
        vazios = [k for k, v in linha.items() if k and not (v or "").strip()]
        if vazios:
            res.avisos.append(f"Linha {i}: campos ausentes {vazios}.")
        res.trechos.append(Trecho("registro", "; ".join(f"{k}: {v}" for k, v in linha.items() if k), linha=i, metodo="csv"))
        for k, v in linha.items():
            if k and (v or "").strip():
                res.trechos.append(Trecho("registro", f"{k}: {v}", linha=i, metodo="csv", campo=k.strip()))
    if not res.trechos:
        res.erro = "CSV sem registros."
    return res


def extrair_xlsx(conteudo: bytes) -> ResultadoExtracao:
    import pandas as pd

    res = ResultadoExtracao(metodo="pandas+openpyxl")
    planilhas = pd.read_excel(io.BytesIO(conteudo), sheet_name=None, engine="openpyxl", dtype=str)
    for nome, df in planilhas.items():
        antes = len(df)
        df = df.dropna(how="all").drop_duplicates()
        if len(df) < antes:
            res.avisos.append(f"Planilha '{nome}': {antes - len(df)} linha(s) vazia(s)/duplicada(s) removida(s).")
        res.trechos.append(Trecho("tabela", df.head(200).to_csv(index=False, sep="|"), metodo="pandas", campo=f"planilha:{nome}"))
        for idx, row in df.head(2000).iterrows():
            linha = int(idx) + 2
            pares = [(str(k), str(v)) for k, v in row.items() if isinstance(v, str) and v.strip()]
            if pares:
                res.trechos.append(Trecho("registro", "; ".join(f"{k}: {v}" for k, v in pares), linha=linha, metodo="pandas"))
                for k, v in pares:
                    res.trechos.append(Trecho("registro", f"{k}: {v}", linha=linha, metodo="pandas", campo=k))
    if not res.trechos:
        res.erro = "Planilha sem dados."
    return res


def extrair_texto_puro(conteudo: bytes) -> ResultadoExtracao:
    res = ResultadoExtracao(metodo="texto")
    for i, linha in enumerate(_decodificar(conteudo).splitlines(), start=1):
        if linha.strip():
            res.trechos.append(Trecho("texto", linha.strip(), linha=i, metodo="texto"))
    if not res.trechos:
        res.erro = "Arquivo de texto vazio."
    return res


def extrair(formato: str, conteudo: bytes, idioma_ocr: str = "por", nome: str = "") -> ResultadoExtracao:
    """Despacha por formato. Exceções viram `erro` (o serviço continua)."""
    try:
        if formato == "pdf":
            return extrair_pdf(conteudo, idioma_ocr)
        if formato == "imagem":
            return extrair_imagem(conteudo, idioma_ocr)
        if formato == "docx":
            return extrair_docx(conteudo)
        if formato == "json":
            return extrair_json(conteudo)
        if formato == "csv":
            return extrair_csv(conteudo)
        if formato == "xlsx":
            return extrair_xlsx(conteudo)
        if formato == "texto":
            return extrair_texto_puro(conteudo)
        if formato == "audio":
            from app.ai.transcricao import transcrever

            return transcrever(conteudo, nome)
        return ResultadoExtracao(metodo="nenhum", erro=f"Formato não suportado: {formato}")
    except Exception as e:
        log.warning("falha_extracao formato=%s erro=%s", formato, type(e).__name__)
        return ResultadoExtracao(metodo=formato, erro=f"Falha de leitura ({type(e).__name__}).")
