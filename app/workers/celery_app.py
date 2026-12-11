from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

s = get_settings()
celery = Celery("mtprev", broker=s.redis_url, backend=s.redis_url, include=["app.workers.tasks"])
celery.conf.update(
    task_acks_late=True,  # a tarefa só é confirmada após concluir → reentrega se o worker cair
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=900,
    task_soft_time_limit=840,
    timezone="America/Cuiaba",
    task_always_eager=s.celery_eager,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "retomar-tarefas": {"task": "mtprev.retomar_tarefas", "schedule": 60.0},
        "retomar-operacoes-ai": {"task": "mtprev.retomar_operacoes_ai", "schedule": 60.0},
        "monitorar-institucional": {"task": "mtprev.monitorar_institucional", "schedule": 3600.0},
        "aplicar-retencao": {"task": "mtprev.aplicar_retencao", "schedule": 3600.0},
        # IF.data é trimestral; rodar 1x/dia basta para pegar a nova data-base logo que o BCB publicar.
        "robo-bancos": {"task": "mtprev.robo_bancos", "schedule": crontab(hour=6, minute=30)},
    },
)
app = celery
