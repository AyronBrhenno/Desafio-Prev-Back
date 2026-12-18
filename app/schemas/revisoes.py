from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints


class DecisaoIn(BaseModel):
    justificativa: str = Field(min_length=5, max_length=3000)
    versao: int = Field(ge=1)
    hash_conteudo: str = Field(min_length=64, max_length=64)


class SugestaoMinutaIn(BaseModel):
    orientacoes: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=4000)]
    versao_base: int = Field(ge=1)


class SugestaoMinutaOut(BaseModel):
    texto: str


class EdicaoMinutaIn(BaseModel):
    minuta_texto: str = Field(min_length=20, max_length=20000)
    versao_base: int = Field(ge=1)
    justificativa: str = Field(min_length=5, max_length=1000)
    dados_corrigidos: dict | None = None


class CorrecaoDadoIn(BaseModel):
    valor: str = Field(max_length=2000)
    justificativa: str = Field(min_length=5, max_length=500)
