"""Eventos de operações reais; transação independente permite SSE durante o processamento."""
from __future__ import annotations

import logging
import uuid

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.inteligencia import EventoAgente
from app.models.operacional import Solicitacao
from app.security.pii import mascarar_estrutura

log = logging.getLogger("mtprev.eventos")
PRIVADOS = {"prompt", "system_prompt", "raciocinio", "chain_of_thought", "senha", "password", "capability", "authorization", "api_key", "secret"}


def sanitizar(valor):
    if isinstance(valor, dict):
        return {k: sanitizar(v) for k, v in valor.items() if k.lower() not in PRIVADOS}
    if isinstance(valor, list):
        return [sanitizar(x) for x in valor[:100]]
    return valor

PERMITIDOS = {"protocolo", "ferramenta", "ferramentas", "estado", "intencao", "planejador", "tentativa", "tentativas",
    "duracao_ms", "resultado", "pendencias", "fontes", "versao", "minuta_id", "erro", "workflow", "execucao_n8n",
    "orquestrador_n8n", "tokens_entrada", "tokens_saida", "custo_estimado_usd", "documento_id", "versao_id", "hash",
    "quantidade", "decisao", "relatorio_id", "job_id", "total", "modo", "motivo"}
PERMITIDOS |= {"categoria", "situacao", "dependencias", "contradicoes", "interrompida", "cenario", "demonstracao_id", "modelo"}


def envelope(tipo: str, dados: dict) -> dict:
    estado = dados.get("estado") or dados.get("situacao")
    if not estado:
        estado = "executando" if tipo.endswith("STARTED") or tipo == "REQUEST_RECEIVED" else (
            "falha" if tipo.endswith("FAILED") else "bloqueado" if tipo == "SECURITY_ALERT" else "registrado")
    return {"protocolo": None, "workflow": "backend", "ferramenta": None, "duracao_ms": None,
            "resultado": {}, **dados, "situacao": estado, "estado": estado}


def emitir(tipo: str, dados: dict, *, execucao_id: uuid.UUID | None = None, solicitacao_id: uuid.UUID | None = None):
    # Não armazena prompts, raciocínio privado, credenciais, documentos nem valores pessoais extraídos.
    seguros = {k: v for k, v in dados.items() if k in PERMITIDOS}
    aliases = {"ferramenta.iniciada": "TOOL_STARTED", "ferramenta.concluida": "TOOL_COMPLETED",
        "ferramenta.falha": "TOOL_FAILED", "ferramenta.recuperacao": "RECOVERY_ATTEMPT",
        "workflow.concluido": "WORKFLOW_COMPLETED", "workflow.falha": "WORKFLOW_FAILED",
        "workflow.recuperacao_local": "RECOVERY_ATTEMPT"}
    tipo = aliases.get(tipo, tipo.upper().replace(".", "_"))
    with SessionLocal.begin() as db:
        if solicitacao_id and "protocolo" not in seguros:
            seguros["protocolo"] = db.scalar(select(Solicitacao.protocolo).where(Solicitacao.id == solicitacao_id))
        ev = EventoAgente(tipo=tipo, dados=mascarar_estrutura(sanitizar(envelope(tipo, seguros))), execucao_id=execucao_id, solicitacao_id=solicitacao_id)
        db.add(ev)
        db.flush()
        return ev.seq


def resultado_publicavel(saida) -> dict:
    dados = saida.model_dump(mode="json") if hasattr(saida, "model_dump") else saida
    if not isinstance(dados, dict):
        return {}
    chaves = {"servico", "estado", "situacao", "versao", "cobertura", "suficiente", "bloqueantes", "fontes",
              "reaproveitada", "resultado_proposto", "minuta_id", "documento_id", "metodo", "trechos", "status"}
    # Conteúdo detalhado permanece no registro autorizado da solicitação; o stream contém metadados.
    return {k: v for k, v in dados.items() if k in chaves and isinstance(v, (str, int, float, bool, type(None)))}
