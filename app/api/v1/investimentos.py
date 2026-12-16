"""Ranking bancário, atualização dos dados do Banco Central e perguntas sobre investimentos."""

from __future__ import annotations

import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.config import get_settings
from app.core.database import get_db
from app.integracoes import n8n
from app.security import ratelimit
from app.security.contexto import Ator
from app.security.pii import minimizar_para_provedor
from app.security.rbac import P
from app.services import auditoria, robo_bancos

router = APIRouter(prefix="/investimentos", tags=["Investimentos — Banco Central Robô"])
log = logging.getLogger(__name__)


class PerguntaInvestimentos(BaseModel):
    pergunta: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class RespostaInvestimentos(BaseModel):
    resposta: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


@router.get("/bancos", summary="Último ranking de solidez bancária (IF.data/BCB) e situação da execução do robô")
def ranking_bancos(_: Ator = Depends(exigir(P.DASHBOARD_VER))):
    return {"ranking": robo_bancos.ultimo(), "execucao": robo_bancos.estado()}


@router.post("/perguntas", response_model=RespostaInvestimentos, summary="Consulta o agente de investimentos do n8n")
def perguntar(dados: PerguntaInvestimentos, ator: Ator = Depends(exigir(P.DASHBOARD_VER))) -> RespostaInvestimentos:
    s = get_settings()
    if not s.n8n_webhook_base or not s.n8n_secret:
        raise HTTPException(503, "O agente de investimentos está indisponível.")

    ratelimit.verificar(f"investimentos:{ator.usuario_id}", s.rate_limit_chat_por_minuto)
    pergunta = minimizar_para_provedor(dados.pergunta)
    ranking = robo_bancos.ultimo()
    try:
        return RespostaInvestimentos.model_validate(n8n.gerar_resposta_investimentos(pergunta, ranking))
    except httpx.ConnectError as exc:
        log.warning("falha de conexão com o n8n ao consultar o agente de investimentos")
        raise HTTPException(503, "O agente de investimentos está temporariamente indisponível. Tente novamente em instantes.") from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "O agente demorou para responder. Tente novamente.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("falha no agente de investimentos: %s", type(exc).__name__)
        raise HTTPException(502, "Não foi possível obter a resposta do agente de investimentos. Tente novamente.") from exc


@router.post("/bancos/atualizar", status_code=202, summary="Dispara o robô em segundo plano (consulta o Banco Central)")
def atualizar_bancos(ator: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    iniciou, execucao = robo_bancos.iniciar()
    if iniciou:
        auditoria.registrar(db, "investimentos.robo_bancos", "ranking_bancos", None, usuario_id=ator.usuario_id,
                            perfil=",".join(ator.perfis), detalhes={"acao": "execucao_manual"})
        db.commit()
    return {"iniciado": iniciou, "execucao": execucao}
