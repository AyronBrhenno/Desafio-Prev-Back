"""Transcrição de áudio pela API da OpenAI."""

from __future__ import annotations

import io

from app.core.config import get_settings
from app.processors.extracao import ResultadoExtracao, Trecho


def provedor_disponivel() -> bool:
    s = get_settings()
    return s.transcricao_provedor == "openai" and bool(s.openai_api_key)


def transcrever(conteudo: bytes, nome: str = "audio") -> ResultadoExtracao:
    s = get_settings()
    if not provedor_disponivel():
        return ResultadoExtracao(metodo="transcricao_indisponivel",
                                 erro="Transcrição de áudio indisponível neste ambiente (provedor não configurado).")
    from openai import OpenAI

    arquivo = io.BytesIO(conteudo)
    arquivo.name = nome
    with OpenAI(api_key=s.openai_api_key, timeout=s.agente_timeout_ferramenta_s, max_retries=1) as cliente:
        texto = cliente.audio.transcriptions.create(model="whisper-1", file=arquivo, language="pt").text
    res = ResultadoExtracao(metodo="openai:whisper-1")
    if texto.strip():
        res.trechos.append(Trecho("transcricao", texto.strip(), linha=1, metodo=res.metodo))
    else:
        res.erro = "Nenhuma fala reconhecida no áudio."
    return res
