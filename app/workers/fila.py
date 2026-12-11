"""Fila persistente: cada evento gera uma TarefaProcessamento com chave de idempotência única.

O despacho para o Celery ocorre após o commit. Se o broker estiver indisponível, a tarefa fica
'pendente' e é retomada pelo agendador (beat). Reentregas e retomadas não duplicam resultados porque
(1) a tarefa concluída é ignorada e (2) as etapas do orquestrador são idempotentes.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import correlation_id_var
from app.models.operacional import TarefaProcessamento

log = logging.getLogger("mtprev.fila")


def enfileirar(db: Session, tipo: str, solicitacao_id: uuid.UUID, evento_id: uuid.UUID | str) -> TarefaProcessamento:
    chave = f"{tipo}:{evento_id}"
    existente = db.scalar(select(TarefaProcessamento).where(TarefaProcessamento.chave_idempotencia == chave))
    if existente:
        return existente
    t = TarefaProcessamento(tipo=tipo, chave_idempotencia=chave, solicitacao_id=solicitacao_id,
                            max_tentativas=get_settings().agente_max_tentativas, correlation_id=correlation_id_var.get())
    db.add(t)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        return db.scalar(select(TarefaProcessamento).where(TarefaProcessamento.chave_idempotencia == chave))
    return t


def despachar(tarefa_id: uuid.UUID) -> None:
    s = get_settings()
    if s.celery_eager:
        executar(tarefa_id)
        return
    try:
        from app.workers.tasks import processar

        processar.delay(str(tarefa_id))
    except Exception:
        log.warning("broker indisponível; tarefa %s ficará pendente para retomada", tarefa_id)


def executar(tarefa_id: uuid.UUID) -> dict:
    """Executa a tarefa com bloqueio (SKIP LOCKED) — dois workers nunca processam a mesma tarefa."""
    from app.agents.orquestrador import processar_solicitacao

    db = SessionLocal()
    try:
        t = db.scalar(select(TarefaProcessamento).where(TarefaProcessamento.id == tarefa_id).with_for_update(skip_locked=True))
        if t is None:
            return {"ignorada": True, "motivo": "em execução por outro worker ou inexistente"}
        if t.situacao in ("concluida", "cancelada"):
            return {"ignorada": True, "motivo": f"tarefa {t.situacao}"}
        if t.situacao == "executando" and t.iniciada_em and t.iniciada_em > datetime.now(UTC) - timedelta(minutes=15):
            return {"ignorada": True, "motivo": "tarefa com lease de execução vigente"}
        if t.tentativas >= t.max_tentativas:
            t.situacao = "falha"
            db.commit()
            return {"ignorada": True, "motivo": "limite de tentativas"}
        t.situacao, t.tentativas, t.iniciada_em, t.etapa_atual = "executando", t.tentativas + 1, datetime.now(UTC), "orquestrador"
        if t.correlation_id:
            correlation_id_var.set(t.correlation_id)
        db.commit()
        tentativa = t.tentativas
        try:
            r = processar_solicitacao(db, t.solicitacao_id, tarefa=t.tipo, tentativa=tentativa)
        except Exception as e:
            db.rollback()
            t = db.get(TarefaProcessamento, tarefa_id)
            t.situacao = "falha" if t.tentativas >= t.max_tentativas else "pendente"
            t.ultimo_erro = f"{type(e).__name__}: {str(e)[:500]}"
            db.commit()
            raise
        t = db.get(TarefaProcessamento, tarefa_id)
        t.situacao, t.concluida_em, t.ultimo_erro, t.etapa_atual = "concluida", datetime.now(UTC), None, "concluida"
        db.commit()
        return r
    finally:
        db.close()


def retomar(limite: int = 20) -> list[str]:
    """Reenfileira tarefas pendentes, com falha retentável ou travadas em 'executando' (worker caiu)."""
    db = SessionLocal()
    try:
        travadas = datetime.now(UTC) - timedelta(minutes=15)
        ts = db.scalars(select(TarefaProcessamento).where(or_(
            TarefaProcessamento.situacao == "pendente",
            (TarefaProcessamento.situacao == "executando") & (TarefaProcessamento.iniciada_em < travadas)),
            TarefaProcessamento.tentativas < TarefaProcessamento.max_tentativas).limit(limite)).all()
        ids = [t.id for t in ts]
        for t in ts:
            if t.situacao == "executando":
                t.situacao = "pendente"
        db.commit()
    finally:
        db.close()
    for i in ids:
        despachar(i)
    return [str(i) for i in ids]
