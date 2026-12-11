"""Callbacks do n8n (entrada): rotas chamadas pelos workflows AGENDADOS (cron) do n8n.

Protegidas pelo segredo compartilhado (header X-MTPrev-Secret), nunca por JWT de usuário.
Não expõem dados pessoais — apenas agregados e identificadores de negócio (protocolo).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import NaoAutorizado
from app.integracoes import n8n
from app.models.operacional import Pendencia, Solicitacao
from app.services import dashboard

router = APIRouter(prefix="/integracoes/n8n", tags=["integracoes"])


def exigir_segredo(x_mtprev_secret: str | None = Header(default=None)) -> None:
    if not n8n.secret_valido(x_mtprev_secret):
        raise NaoAutorizado("Segredo de integração inválido.")


@router.get("/pendencias-vencidas", dependencies=[Depends(exigir_segredo)],
            summary="Solicitações com pendências abertas há N dias (workflow de lembrete)")
def pendencias_vencidas(dias: int = Query(default=3, ge=0, le=365), db: Session = Depends(get_db)) -> dict:
    limite = datetime.now(UTC) - timedelta(days=dias)
    rows = db.execute(
        select(Solicitacao.protocolo, Solicitacao.categoria, func.count(Pendencia.id), func.min(Pendencia.criado_em))
        .join(Pendencia, Pendencia.solicitacao_id == Solicitacao.id)
        .where(Pendencia.situacao == "aberta", Pendencia.criado_em <= limite)
        .group_by(Solicitacao.protocolo, Solicitacao.categoria)
        .order_by(func.min(Pendencia.criado_em))
    ).all()
    itens = [{"protocolo": p, "servico": c, "pendencias_abertas": int(n),
              "aberta_desde": (d.isoformat() if d else None)} for p, c, n, d in rows]
    return {"dias": dias, "total": len(itens), "itens": itens}


@router.get("/relatorio-resumo", dependencies=[Depends(exigir_segredo)],
            summary="Resumo de indicadores do dashboard (workflow de relatório gerencial)")
def relatorio_resumo(db: Session = Depends(get_db)) -> dict:
    dados = dashboard.calcular(db, dashboard.Filtros())
    return {"gerado_em": datetime.now(UTC).isoformat(), "indicadores": dados.get("indicadores", {})}


@router.post("/sincronizar-acervo", dependencies=[Depends(exigir_segredo)],
             summary="Sinaliza reindexação do acervo RAG (workflow de sincronização)")
def sincronizar_acervo() -> dict:
    from app.workers.tasks import monitorar_institucional
    tarefa = monitorar_institucional.delay()
    return {"status": "enfileirado", "tarefa_id": str(tarefa.id),
            "detalhe": "Monitoramento de fontes cadastradas enfileirado. Nova versão requer autorização humana antes de indexar.",
            "indexacao_automatica": False}
