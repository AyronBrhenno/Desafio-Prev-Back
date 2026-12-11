from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select

from app.core.database import sessao
from app.models.chat import Conversa
from app.services import auditoria
from app.workers import fila
from app.workers.celery_app import celery

log = logging.getLogger("mtprev.tasks")


@celery.task(name="mtprev.processar", bind=True, max_retries=3, default_retry_delay=5)
def processar(self, tarefa_id: str) -> dict:
    try:
        return fila.executar(uuid.UUID(tarefa_id))
    except Exception as e:  # backoff exponencial; a tabela de tarefas registra tentativas
        raise self.retry(exc=e, countdown=5 * (2 ** self.request.retries)) from e


@celery.task(name="mtprev.retomar_tarefas")
def retomar_tarefas() -> list[str]:
    return fila.retomar()


@celery.task(name="mtprev.aplicar_retencao")
def aplicar_retencao() -> int:
    """Política de retenção: conversas expiradas são excluídas (mensagens em cascata)."""
    with sessao() as db:
        ids = db.scalars(select(Conversa.id).where(Conversa.expira_em < datetime.now(UTC))).all()
        if ids:
            from app.models.inteligencia import MemoriaAgente
            db.execute(delete(MemoriaAgente).where(MemoriaAgente.sessao_id.in_(ids)))
            db.execute(delete(Conversa).where(Conversa.id.in_(ids)))
            auditoria.registrar(db, "retencao.conversas_excluidas", "conversa", None, detalhes={"quantidade": len(ids)})
        return len(ids)


@celery.task(name="mtprev.robo_bancos", bind=True, max_retries=3, default_retry_delay=600)
def robo_bancos(self) -> dict:
    from app.services import robo_bancos as robo

    try:
        r = robo.atualizar()
    except Exception as e:  # API do BCB fora do ar: tenta de novo em 10, 20, 40 min
        raise self.retry(exc=e, countdown=600 * (2 ** self.request.retries)) from e
    return {"data_base": r["data_base"], "bancos": r["total_bancos"]}
@celery.task(name="mtprev.operacao_ai")
def operacao_ai(job_id: str):
    from app.services.workflows_ai import despachar_operacao
    return despachar_operacao(uuid.UUID(job_id))


@celery.task(name="mtprev.retomar_operacoes_ai")
def retomar_operacoes_ai():
    from app.core.config import get_settings
    from app.models.inteligencia import JobWorkflow
    with sessao() as db:
        ids = list(db.scalars(select(JobWorkflow.id).where(
            JobWorkflow.ferramenta.in_(["MONITORAR", "RAG_INDEXAR", "RELATORIO", "AUDITAR", "RETOMAR", "REVISAO", "NOTIFICAR"]),
            JobWorkflow.situacao.in_(["pendente", "falha"]), JobWorkflow.tentativas < get_settings().agente_max_tentativas).limit(10)))
    for ident in ids:
        operacao_ai.delay(str(ident))
    return [str(i) for i in ids]


@celery.task(name="mtprev.monitorar_institucional")
def monitorar_institucional():
    """Somente fontes cadastradas pelo gestor; autorização de indexação permanece manual."""
    from app.models.inteligencia import JobWorkflow, MonitorInstitucional
    from app.models.usuarios import Usuario
    with sessao() as db:
        if db.scalar(select(MonitorInstitucional.id).limit(1)) is None:
            return {"estado": "sem_fontes_cadastradas"}
        gestor = next((u for u in db.scalars(select(Usuario).where(Usuario.ativo.is_(True)))
                       if "GESTOR" in u.codigos_perfis), None)
        if gestor is None:
            return {"estado": "sem_gestor_ativo"}
        chave = "monitor-hora:" + datetime.now(UTC).strftime("%Y%m%d%H")
        j = db.scalar(select(JobWorkflow).where(JobWorkflow.chave == chave))
        if j is None:
            j = JobWorkflow(chave=chave, ferramenta="MONITORAR", usuario_id=gestor.id,
                sessao_id=uuid.uuid4(), entrada={"origem": "agendamento_horario"})
            db.add(j)
            db.flush()
            auditoria.registrar(db, "agente.monitoramento_agendado", "job_workflow", j.id,
                detalhes={"fontes": "cadastradas_pelo_gestor", "publicacao_automatica": False})
        ident = str(j.id)
    operacao_ai.delay(ident)
    return {"job_id": ident}


@celery.task(name="mtprev.demonstracao_ai")
def demonstracao_ai(ident: str, complementar=False):
    from app.services.demonstracao_ai import executar
    return executar(uuid.UUID(ident), complementar=complementar)
