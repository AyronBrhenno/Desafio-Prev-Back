from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.comum import Orm


class ConversaOut(Orm):
    id: uuid.UUID
    titulo: str
    ativa: bool
    criado_em: datetime
    expira_em: datetime


class MensagemIn(BaseModel):
    conteudo: str = Field(min_length=1, max_length=4000)
    origem: Literal["texto", "audio"] = "texto"


class NarracaoIn(BaseModel):
    texto: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class MensagemPublicaIn(BaseModel):
    """Chat sem login: nada é gravado; o navegador envia as últimas perguntas para dar contexto."""
    conteudo: str = Field(min_length=1, max_length=4000)
    origem: Literal["texto", "audio"] = "texto"
    anteriores: list[Annotated[str, Field(max_length=4000)]] = Field(default_factory=list, max_length=6)


class RespostaChatPublicaOut(BaseModel):
    conteudo: str
    transcricao: str | None = None
    intencao: str
    servico_codigo: str | None
    fontes: list = []
    encaminhada_humano: bool
    alerta_seguranca: bool
    modo_geracao: str | None
    sugestoes: list[str] = []
    acoes: list[dict] = []


class MensagemOut(Orm):
    id: uuid.UUID
    papel: str
    conteudo: str
    origem: str
    intencao: str | None
    servico_codigo: str | None
    fontes: list | None
    encaminhada_humano: bool
    alerta_seguranca: bool
    modo_geracao: str | None
    criado_em: datetime


class TrocaOut(BaseModel):
    mensagem_usuario: MensagemOut
    resposta: MensagemOut
    sugestoes: list[str] = []
    acoes: list[dict] = []
    perfil: list[dict] = []  # memória do atendimento (rótulo + valor) para a interface exibir
