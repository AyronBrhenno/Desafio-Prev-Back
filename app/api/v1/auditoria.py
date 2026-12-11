"""Eventos e trilhas de auditoria."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.api.v1.agente import serializar_execucao
from app.core.database import get_db
from app.core.errors import NaoEncontrado
from app.models.auditoria import EventoAuditoria, ExecucaoAgente
from app.models.operacional import Solicitacao
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria

router = APIRouter(prefix="/auditoria", tags=["Auditoria"])


def _evento(e: EventoAuditoria) -> dict:
    return {"seq": e.seq, "id": str(e.id), "ocorrido_em": e.ocorrido_em.isoformat(), "correlation_id": e.correlation_id,
            "usuario_id": str(e.usuario_id) if e.usuario_id else None, "perfil": e.perfil, "acao": e.acao, "recurso": e.recurso,
            "recurso_id": e.recurso_id, "protocolo": e.protocolo, "etapa": e.etapa, "resultado": e.resultado,
            "versao_artefato": e.versao_artefato, "detalhes": e.detalhes, "hash": e.hash}


@router.get("/eventos")
def eventos(acao: str | None = None, protocolo: str | None = None, pagina: int = Query(default=1, ge=1),
            tamanho: int = Query(default=50, ge=1, le=200), _: Ator = Depends(exigir(P.AUDITORIA_LER)), db: Session = Depends(get_db)):
    stmt = select(EventoAuditoria)
    if acao:
        stmt = stmt.where(EventoAuditoria.acao.ilike(f"{acao}%"))
    if protocolo:
        stmt = stmt.where(EventoAuditoria.protocolo == protocolo)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    itens = db.scalars(stmt.order_by(EventoAuditoria.seq.desc()).offset((pagina - 1) * tamanho).limit(tamanho)).all()
    return {"itens": [_evento(e) for e in itens], "total": total, "pagina": pagina, "tamanho": tamanho}


@router.get("/solicitacoes/{solicitacao_id}")
def trilha(solicitacao_id: uuid.UUID, _: Ator = Depends(exigir(P.AUDITORIA_LER)), db: Session = Depends(get_db)):
    sol = db.get(Solicitacao, solicitacao_id)
    if sol is None:
        raise NaoEncontrado("Solicitação não encontrada.")
    evs = db.scalars(select(EventoAuditoria).where(EventoAuditoria.protocolo == sol.protocolo).order_by(EventoAuditoria.seq)).all()
    exes = db.scalars(select(ExecucaoAgente).where(ExecucaoAgente.solicitacao_id == sol.id).order_by(ExecucaoAgente.iniciado_em)).all()
    return {"protocolo": sol.protocolo, "eventos": [_evento(e) for e in evs],
            "execucoes_agente": [serializar_execucao(db, x, True) for x in exes]}


@router.get("/integridade", summary="Verifica a cadeia de hashes da auditoria")
def integridade(_: Ator = Depends(exigir(P.AUDITORIA_LER)), db: Session = Depends(get_db)):
    return auditoria.verificar_cadeia(db)
