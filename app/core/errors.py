"""Exceções de domínio e tratamento centralizado com schema de erro consistente."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id_var

log = logging.getLogger("mtprev.erros")


class ErroAplicacao(Exception):
    status_code = status.HTTP_400_BAD_REQUEST
    codigo = "erro_aplicacao"

    def __init__(self, mensagem: str, detalhes: dict | None = None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.detalhes = detalhes or {}


class NaoEncontrado(ErroAplicacao):
    status_code = status.HTTP_404_NOT_FOUND
    codigo = "nao_encontrado"


class NaoAutorizado(ErroAplicacao):
    status_code = status.HTTP_401_UNAUTHORIZED
    codigo = "nao_autenticado"


class AcessoNegado(ErroAplicacao):
    status_code = status.HTTP_403_FORBIDDEN
    codigo = "acesso_negado"


class Conflito(ErroAplicacao):
    status_code = status.HTTP_409_CONFLICT
    codigo = "conflito"


class TransicaoInvalida(Conflito):
    codigo = "transicao_invalida"


class ArquivoInvalido(ErroAplicacao):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    codigo = "arquivo_invalido"


class LinguagemOfensiva(ErroAplicacao):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    codigo = "linguagem_ofensiva"


class LimiteExcedido(ErroAplicacao):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    codigo = "limite_excedido"


class ServicoIndisponivel(ErroAplicacao):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    codigo = "servico_indisponivel"


def _corpo(codigo: str, mensagem: str, detalhes: object | None = None) -> dict:
    return {"erro": {"codigo": codigo, "mensagem": mensagem, "detalhes": detalhes,
                     "correlation_id": correlation_id_var.get()}}


def registrar_tratadores(app: FastAPI) -> None:
    @app.exception_handler(ErroAplicacao)
    async def _app(_: Request, exc: ErroAplicacao) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_corpo(exc.codigo, exc.mensagem, exc.detalhes))

    @app.exception_handler(RequestValidationError)
    async def _validacao(_: Request, exc: RequestValidationError) -> JSONResponse:
        erros = [{"campo": ".".join(str(p) for p in e.get("loc", [])), "mensagem": e.get("msg")} for e in exc.errors()]
        return JSONResponse(status_code=422, content=_corpo("validacao", "Dados de entrada inválidos.", erros))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_corpo("http", str(exc.detail)),
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _geral(_: Request, exc: Exception) -> JSONResponse:
        log.exception("erro_nao_tratado")
        return JSONResponse(status_code=500, content=_corpo("erro_interno", "Erro interno. Informe o correlation_id ao suporte."))
