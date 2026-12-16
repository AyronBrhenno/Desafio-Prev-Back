"""Validação e extração de todos os formatos aceitos (RF02/RF03)."""

import io
import json
import math
import struct
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock

import openai
import pytest

from app.ai import ocr
from app.core.config import Settings
from app.core.errors import ArquivoInvalido
from app.processors import extracao, normalizacao, validacao
from app.rag.chunking import segmentar
from app.rules import catalogo


def test_nome_do_arquivo_nao_satisfaz_requisito_sem_conteudo_correspondente():
    assert catalogo.classificar_tipo_documental("Arquivo de teste com conteúdo genérico.", "vida_funcional.txt") is None
    assert catalogo.classificar_tipo_documental("Vida Funcional emitida pelo órgão de origem.", "anexo.txt") == "vida_funcional"


def _pdf(texto: str | None = "Certidão de óbito do segurado. Data do óbito: 10/01/2025.", senha: str | None = None) -> bytes:
    import pymupdf

    d = pymupdf.open()
    p = d.new_page()
    if texto:
        p.insert_text((72, 72), texto, fontsize=11)
    else:  # página "digitalizada": somente imagem com texto rasterizado (sem camada de texto)
        from PIL import Image, ImageDraw, ImageFont

        img = Image.new("RGB", (1400, 300), "white")
        ImageDraw.Draw(img).text((40, 100), "CERTIDAO DE OBITO 10/01/2025", fill="black", font=ImageFont.load_default(size=56))
        b = io.BytesIO()
        img.save(b, "PNG")
        p.insert_image(pymupdf.Rect(36, 72, 576, 188), stream=b.getvalue())
    kw = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": senha, "owner_pw": senha} if senha else {}
    return d.tobytes(**kw)


def _docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph("Requerimento de averbação de tempo de contribuição")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Campo", "Valor"
    t.cell(1, 0).text, t.cell(1, 1).text = "Data de início", "10/01/2025"
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def _xlsx() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["nome", "data_obito"])
    ws.append(["Fulano Fictício", "10/01/2025"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _wav() -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 10))) for i in range(16000)))
    return b.getvalue()


def _png() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (60, 30), "white").save(b, "PNG")
    return b.getvalue()


@pytest.mark.parametrize("nome,gerador,formato", [
    ("a.pdf", _pdf, "pdf"), ("a.docx", _docx, "docx"), ("a.xlsx", _xlsx, "xlsx"), ("a.wav", _wav, "audio"),
    ("a.png", _png, "imagem"), ("a.json", lambda: b'{"a": 1}', "json"), ("a.csv", lambda: b"a;b\n1;2\n", "csv"),
    ("a.txt", lambda: "texto válido".encode(), "texto"),
])
def test_formatos_aceitos(nome, gerador, formato):
    arq = validacao.validar(nome, gerador())
    assert arq.formato == formato and len(arq.sha256) == 64


@pytest.mark.parametrize("nome,conteudo", [
    ("a.exe", b"MZ\x90\x00"), ("a.pdf", b"isto nao e pdf"), ("a.pdf", b""), ("a.png", b"%PDF-1.4 falso"),
    ("a.txt", b"\x00\x01\x02binario"), ("a.json", b"{invalido"),
])
def test_arquivos_invalidos_rejeitados(nome, conteudo):
    with pytest.raises(ArquivoInvalido):
        validacao.validar(nome, conteudo)


def test_pdf_protegido_por_senha_rejeitado():
    with pytest.raises(ArquivoInvalido):
        validacao.validar("p.pdf", _pdf(senha="segredo123"))


def test_nome_de_arquivo_sanitizado():
    arq = validacao.validar("../../etc/passwd.txt", b"conteudo")
    assert "/" not in arq.nome and ".." not in arq.nome.replace("..txt", "")


def test_extracao_pdf_textual_com_pagina():
    r = extracao.extrair("pdf", _pdf())
    assert "óbito" in r.texto and r.trechos[0].pagina == 1 and not r.erro


def test_pdf_digitalizado_usa_ocr_da_openai(monkeypatch):
    settings = Settings(ocr_provedor="openai", openai_api_key="chave-de-teste")
    monkeypatch.setattr(ocr, "get_settings", lambda: settings)
    cliente = MagicMock()
    resposta = SimpleNamespace(status="completed", output_parsed=ocr.LeituraImagem(texto="CERTIDAO DE OBITO"))
    parse = cliente.__enter__.return_value.responses.parse
    parse.return_value = resposta
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: cliente)

    r = extracao.extrair("pdf", _pdf(texto=None))

    assert not r.erro and r.texto == "CERTIDAO DE OBITO"
    assert r.trechos[0].pagina == 1 and r.trechos[0].metodo == ocr.METODO
    parse.assert_called_once()
    argumentos = parse.call_args.kwargs
    assert argumentos["model"] == settings.ocr_modelo
    assert argumentos["store"] is False
    assert argumentos["input"][0]["content"][1]["image_url"].startswith("data:image/png;base64,")


def test_pdf_digitalizado_sinaliza_ocr_indisponivel(monkeypatch):
    settings = Settings(ocr_provedor="openai", openai_api_key=None)
    monkeypatch.setattr(ocr, "get_settings", lambda: settings)
    r = extracao.extrair("pdf", _pdf(texto=None))
    assert r.erro and not r.trechos
    assert any("OCR indisponível" in aviso for aviso in r.avisos)


def test_extracao_docx_inclui_tabela():
    r = extracao.extrair("docx", _docx())
    assert "averbação" in r.texto.lower() and "10/01/2025" in r.texto


def test_extracao_xlsx_csv_json():
    assert "Fulano" in extracao.extrair("xlsx", _xlsx()).texto
    r = extracao.extrair("csv", b"nome;data\nA;01/01/2020\nA;01/01/2020\nB;\n")
    assert r.avisos  # duplicidade e campo ausente sinalizados
    j = extracao.extrair("json", json.dumps({"segurado": {"nome": "X", "obito": "2025-01-10"}}).encode())
    assert "segurado.obito" in j.texto


def test_extracao_nunca_lanca_excecao():
    r = extracao.extrair("pdf", b"lixo")
    assert r.erro


def test_normalizacao_e_validacao_de_campos():
    assert normalizacao.normalizar_data("10/01/2025") == "2025-01-10"
    assert normalizacao.validar_campo("data", "31/02/2025") == "data inválida"
    assert normalizacao.validar_campo("data", "01/01/2999") == "data no futuro"
    assert normalizacao.validar_campo("email", "x@") == "e-mail inválido"
    assert normalizacao.validar_campo("texto", "") == "ausente"
    assert normalizacao.validar_campo("numero", "30,5") is None


def test_chunking_preserva_pagina_e_sobreposicao():
    texto = "[página 1]\n" + ("Frase sobre aposentadoria. " * 80) + "\n[página 2]\n" + ("Outra frase sobre averbação. " * 80)
    cs = segmentar(texto, tamanho=600, sobreposicao=100)
    assert len(cs) > 3 and {c.pagina for c in cs} == {1, 2}
    assert all(len(c.texto) <= 800 for c in cs)
