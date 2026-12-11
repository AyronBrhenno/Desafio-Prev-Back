"""Logs estruturados em JSON com correlation ID e mascaramento de dados pessoais."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

from app.security.pii import mascarar_texto

correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("correlation_id", default=None)


class JsonFormatter(logging.Formatter):
    CAMPOS_EXTRAS = ("protocolo", "usuario_id", "etapa", "ferramenta", "duracao_ms", "modelo", "tentativa")

    def format(self, record: logging.LogRecord) -> str:
        dados = {
            "timestamp": datetime.now(UTC).isoformat(),
            "nivel": record.levelname,
            "logger": record.name,
            "mensagem": mascarar_texto(record.getMessage()),
            "correlation_id": correlation_id_var.get(),
        }
        for campo in self.CAMPOS_EXTRAS:
            if hasattr(record, campo):
                dados[campo] = getattr(record, campo)
        if record.exc_info:
            dados["erro"] = mascarar_texto(self.formatException(record.exc_info))[-2000:]
        return json.dumps(dados, ensure_ascii=False, default=str)


def configurar_logs(nivel: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    raiz = logging.getLogger()
    raiz.handlers[:] = [handler]
    raiz.setLevel(nivel)
    for ruidoso in ("httpx", "httpcore", "openai", "multipart"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
