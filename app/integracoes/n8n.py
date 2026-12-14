"""Integração com n8n — automações de atendimento (RF).

Dois sentidos:
- Saída (backend → n8n): `emitir(evento, payload)` dispara um webhook do n8n em thread separada
  (best-effort, não bloqueia a requisição; falhas só são logadas). Os payloads usam apenas
  identificadores de negócio (protocolo, serviço, situação) — NUNCA dados pessoais.
- Geração do chat: `gerar_resposta_chat()` aguarda a resposta do workflow com a pergunta
  e os trechos já tratados pelo gerador RAG.
- Entrada (n8n → backend): `secret_valido()` valida o segredo compartilhado (comparação em tempo
  constante) nas rotas de callback usadas pelos workflows agendados (cron).

Quando desabilitado (N8N_HABILITADO=false ou sem URL), `emitir` é no-op e o sistema segue normal.
"""

from __future__ import annotations

import hmac
import logging
import threading
from typing import Any

import httpx

from app.core.config import get_settings

log = logging.getLogger("mtprev.n8n")

HEADER_SECRET = "X-MTPrev-Secret"


def habilitado() -> bool:
    s = get_settings()
    return bool(s.n8n_habilitado and s.n8n_webhook_base)


def _enviar(url: str, payload: dict, secret: str | None, timeout: float) -> None:
    try:
        httpx.post(url, json=payload, headers={HEADER_SECRET: secret or ""}, timeout=timeout)
    except Exception as e:  # automação é best-effort: nunca derruba o fluxo principal
        log.warning("falha ao emitir evento n8n (%s): %s", url, type(e).__name__)


def emitir(evento: str, payload: dict) -> None:
    """Dispara o webhook `{N8N_WEBHOOK_BASE}/{evento}` sem bloquear a requisição."""
    if not habilitado():
        return
    s = get_settings()
    url = f"{s.n8n_webhook_base.rstrip('/')}/{evento}"  # type: ignore[union-attr]
    corpo = {"evento": evento, **payload}
    threading.Thread(target=_enviar, args=(url, corpo, s.n8n_secret, s.n8n_timeout_s), daemon=True).start()


def gerar_resposta_chat(instrucoes: list[str], entrada: str) -> Any:
    s = get_settings()
    if not s.n8n_webhook_base or not s.n8n_secret:
        raise ValueError("Configure N8N_WEBHOOK_BASE e N8N_SECRET para a geração do chat.")
    resposta = httpx.post(
        f"{s.n8n_webhook_base.rstrip('/')}/mtprev-chat-resposta",
        json={"instrucoes": instrucoes, "entrada": entrada},
        headers={HEADER_SECRET: s.n8n_secret},
        timeout=s.ai_workflow_timeout_s,
    )
    resposta.raise_for_status()
    return resposta.json()


def secret_valido(valor: str | None) -> bool:
    """Compara o segredo recebido com o configurado, em tempo constante."""
    esperado = get_settings().n8n_secret
    if not esperado or not valor:
        return False
    return hmac.compare_digest(valor, esperado)
