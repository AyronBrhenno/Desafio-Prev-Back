"""Aplicação FastAPI — MTPrev Digital (protótipo acadêmico, não oficial)."""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.rotas import ROTEADORES
from app.core.config import get_settings
from app.core.errors import registrar_tratadores
from app.core.logging import configurar_logs, correlation_id_var

log = logging.getLogger("mtprev.http")

DESCRICAO = (
    "API da **MTPrev Digital — Plataforma Inteligente de Atendimento Previdenciário** (assistente TchapIA).\n\n"
    "Protótipo acadêmico **não oficial**: não integra sistemas governamentais, usa somente dados fictícios e "
    "nenhuma decisão individual é publicada sem aprovação humana."
)


def criar_app() -> FastAPI:
    s = get_settings()
    configurar_logs()
    docs = s.ambiente != "producao"
    app = FastAPI(title=s.app_nome, version=s.app_versao, description=DESCRICAO,
                  openapi_url=f"{s.api_prefixo}/openapi.json" if docs else None,
                  docs_url=f"{s.api_prefixo}/docs" if docs else None, redoc_url=None)
    registrar_tratadores(app)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origens, allow_credentials=True,
                       allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "X-Requested-With", "Idempotency-Key", "X-Correlation-Id"],
                       expose_headers=["X-Correlation-Id", "Content-Disposition"])

    @app.middleware("http")
    async def correlacao_e_seguranca(request: Request, call_next):
        cid = request.headers.get("X-Correlation-Id", "")
        if not (8 <= len(cid) <= 64 and cid.replace("-", "").isalnum()):
            cid = uuid.uuid4().hex
        token = correlation_id_var.set(cid)
        inicio = time.perf_counter()
        try:
            resp = await call_next(request)
        finally:
            correlation_id_var.reset(token)
        resp.headers["X-Correlation-Id"] = cid
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cache-Control", "no-store")
        if not request.url.path.endswith("/docs"):
            resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        log.info("http", extra={"metodo": request.method, "rota": request.url.path, "status": resp.status_code,
                                "duracao_ms": round((time.perf_counter() - inicio) * 1000), "correlation_id": cid})
        return resp

    for router in ROTEADORES:
        app.include_router(router, prefix=s.api_prefixo)
    return app


app = criar_app()
