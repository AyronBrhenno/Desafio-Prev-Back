from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.comum import Orm


class RelatorioIn(BaseModel):
    titulo: str | None = Field(default=None, max_length=200)
    inicio: date | None = None
    fim: date | None = None
    categoria: str | None = None
    situacao: str | None = None


class RevisaoRelatorioIn(BaseModel):
    decisao: str = Field(pattern="^(aprovar|reprovar|solicitar_correcao|editar)$")
    justificativa: str = Field(min_length=5, max_length=3000)
    versao: int = Field(ge=1)
    texto_editado: str | None = Field(default=None, max_length=30000)


class RelatorioOut(Orm):
    id: uuid.UUID
    grupo_id: uuid.UUID
    versao: int
    titulo: str
    periodo_inicio: date | None
    periodo_fim: date | None
    filtros: dict
    texto: str
    indicadores_utilizados: list
    limitacoes: str
    situacao: str
    modelo: str
    versao_prompt: str
    hash_conteudo: str
    solicitado_por_id: uuid.UUID
    editado_por_id: uuid.UUID | None
    criado_em: datetime
    publicado_em: datetime | None
    snapshot_id: uuid.UUID
