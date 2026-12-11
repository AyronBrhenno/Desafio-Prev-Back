from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.comum import Orm


class AcervoOut(Orm):
    id: uuid.UUID
    identificador: str
    titulo: str
    orgao: str
    tipo_documental: str
    formato: str
    url: str | None
    data_publicacao: date | None
    data_acesso: date | None
    versao_rotulo: str | None
    situacao_vigencia: str
    servicos_relacionados: list[str]
    finalidade: str | None
    status_autorizacao: str
    contem_dados_pessoais: bool
    ativo: bool
    motivo_desativacao: str | None
    criado_em: datetime


class AcervoUpdate(BaseModel):
    situacao_vigencia: str | None = Field(default=None, pattern="^(vigente|revogado|substituido|historico|indeterminada)$")
    status_autorizacao: str | None = Field(default=None, pattern="^(autorizado|pendente|nao_autorizado)$")
    servicos_relacionados: list[str] | None = None
    finalidade: str | None = None


class DesativarIn(BaseModel):
    motivo: str = Field(min_length=5, max_length=500)
    excluir: bool = False
