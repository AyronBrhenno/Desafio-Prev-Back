from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.comum import Orm


class ServicoOut(Orm):
    codigo: str
    nome: str
    descricao: str
    categoria: str
    publico_alvo: list
    campos: list
    documentos_exigidos: list
    regras: list
    fontes: list
    limitacoes: str | None
    versao: str
    disponibilidade: str
    gera_protocolo: bool = True


class ServicoUpdate(BaseModel):
    disponibilidade: str | None = Field(default=None, pattern="^(disponivel|orientativo|indisponivel)$")
    descricao: str | None = Field(default=None, min_length=10, max_length=2000)
