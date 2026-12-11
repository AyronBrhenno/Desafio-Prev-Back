from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict

T = TypeVar("T")


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Pagina(BaseModel, Generic[T]):
    itens: list[T]
    total: int
    pagina: int
    tamanho: int


class Erro(BaseModel):
    codigo: str
    mensagem: str
    detalhes: object | None = None
    correlation_id: str | None = None


class RespostaErro(BaseModel):
    erro: Erro
