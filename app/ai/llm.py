"""Execução de agentes Agno com a API da OpenAI, saída estruturada, limites e métricas.

Quando LLM_PROVEDOR=nenhum, `disponivel()` é False e os chamadores usam o modo extrativo
determinístico (sem geração livre) — o sistema continua funcional e isso é registrado na auditoria.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.core.config import get_settings

log = logging.getLogger("mtprev.llm")

# Preços de referência (USD por 1M tokens) apenas para ESTIMATIVA de custo; conferir tabela oficial vigente.
PRECOS_REF = {
    "gpt-6.2-astra": (8.00, 40.00),
    "gpt-5.6-luna": (0.20, 1.20),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
}


def estimar_custo(modelo: str | None, entrada: int | None, saida: int | None) -> float | None:
    if not modelo or entrada is None or saida is None:
        return None
    nome = modelo.removeprefix("openai:")
    tarifa = PRECOS_REF.get(nome)
    if tarifa is None:
        # A API pode retornar o snapshot datado do modelo solicitado.
        tarifa = next((v for k, v in reversed(PRECOS_REF.items()) if nome.startswith(k + "-")
                       and nome[len(k) + 1:len(k) + 5].isdigit()), None)
    if tarifa is None:
        return None
    return round((entrada * tarifa[0] + saida * tarifa[1]) / 1_000_000, 8)


@dataclass
class SaidaLLM:
    conteudo: Any
    modelo: str
    tokens_entrada: int
    tokens_saida: int
    custo_estimado_usd: float
    duracao_ms: int


def disponivel() -> bool:
    s = get_settings()
    return s.llm_provedor == "openai" and bool(s.openai_api_key)


def nome_modelo() -> str:
    s = get_settings()
    return "extrativo-deterministico-v1" if not disponivel() else f"{s.llm_provedor}:{s.llm_modelo}"


def criar_modelo():
    from agno.models.openai import OpenAIChat, OpenAIResponses

    if not disponivel():
        raise RuntimeError("Geração de texto pela OpenAI indisponível. Configure LLM_PROVEDOR e OPENAI_API_KEY.")
    s = get_settings()
    if s.llm_modelo.startswith("gpt-6.2-"):
        return OpenAIResponses(id=s.llm_modelo, api_key=s.openai_api_key, reasoning_effort="low",
                               timeout=s.agente_timeout_ferramenta_s, max_retries=1, max_output_tokens=2500,
                               store=False)
    return OpenAIChat(id=s.llm_modelo, api_key=s.openai_api_key, temperature=0.1, max_retries=1,
                      timeout=s.agente_timeout_ferramenta_s, max_tokens=2500)


def executar_agente(nome: str, instrucoes: list[str], entrada: str, schema: type[BaseModel] | None = None,
                    tools: list | None = None, session_id: str | None = None, user_id: str | None = None,
                    tool_call_limit: int | None = None) -> SaidaLLM:
    """Executa um Agent Agno isolado (sem memória compartilhada entre usuários)."""
    from agno.agent import Agent

    s = get_settings()
    agente = Agent(name=nome, model=criar_modelo(), instructions=instrucoes, tools=tools or [],
                   output_schema=schema, tool_call_limit=tool_call_limit or s.agente_max_chamadas,
                   markdown=False, telemetry=False, add_datetime_to_context=True, timezone_identifier="America/Cuiaba")
    inicio = time.perf_counter()
    r = agente.run(entrada, session_id=session_id, user_id=user_id)
    ms = int((time.perf_counter() - inicio) * 1000)
    m = getattr(r, "metrics", None)
    te, ts = int(getattr(m, "input_tokens", 0) or 0), int(getattr(m, "output_tokens", 0) or 0)
    pe, ps = PRECOS_REF.get(s.llm_modelo, (0.0, 0.0))
    status = str(getattr(r, "status", ""))
    if "error" in status.lower():
        raise RuntimeError(f"Execução do modelo falhou: {status}")
    return SaidaLLM(conteudo=r.content, modelo=nome_modelo(), tokens_entrada=te, tokens_saida=ts,
                    custo_estimado_usd=round(te / 1e6 * pe + ts / 1e6 * ps, 6), duracao_ms=ms)
