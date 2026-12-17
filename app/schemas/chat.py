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


class FormularioChat(BaseModel):
    servico: Literal["MTP01", "MTP02", "MTP03", "MTP04"]
    jornada_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    campos: dict[str, Annotated[str, Field(max_length=200)]] = Field(default_factory=dict, max_length=12)
    descricao: str = Field(default="", max_length=2000)
    adiados: list[Annotated[str, Field(max_length=50)]] = Field(default_factory=list, max_length=12)


class NarracaoIn(BaseModel):
    texto: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class MensagemPublicaIn(BaseModel):
    """Chat sem login: nada é gravado; o navegador envia as últimas perguntas para dar contexto."""

    conteudo: str = Field(min_length=1, max_length=4000)
    origem: Literal["texto", "audio"] = "texto"
    anteriores: list[Annotated[str, Field(max_length=4000)]] = Field(default_factory=list, max_length=6)
    formulario: FormularioChat | None = None


class RascunhoSolicitacaoChat(BaseModel):
    servico: str
    campos: dict[str, str]
    descricao: str
    jornada_id: uuid.UUID | None = None


class NavegacaoChat(BaseModel):
    destino: str
    rascunho: RascunhoSolicitacaoChat | None = None


class RetomadaEncaminhamentoIn(BaseModel):
    token: str = Field(min_length=1, max_length=100000)


class EncaminhamentoOut(BaseModel):
    conversa_id: uuid.UUID
    solicitacao_id: uuid.UUID
    protocolo: str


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
    navegacao: NavegacaoChat | None = None
    formulario: FormularioChat | None = None
    retomada_encaminhamento: str | None = None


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
    navegacao: NavegacaoChat | None = None
