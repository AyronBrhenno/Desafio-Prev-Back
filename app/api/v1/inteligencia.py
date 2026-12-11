"""Command Center: snapshot e SSE autenticados, sem prompts nem dados pessoais extraídos."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Integer, and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.api.v1.integracoes import exigir_segredo
from app.core.config import get_settings
from app.core.database import SessionLocal, get_db
from app.models.auditoria import EventoAuditoria, ExecucaoAgente, ExecucaoFerramenta
from app.models.inteligencia import EventoAgente, JobWorkflow, MonitorInstitucional
from app.models.operacional import Pendencia, Solicitacao, SolicitacaoDocumento
from app.models.revisao import RespostaAprovada
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.security.rbac import P

router = APIRouter(prefix="/agente/command-center", tags=["MTPREV.AI Intelligence Command Center"])
callbacks = APIRouter(prefix="/integracoes/n8n/ai", tags=["MTPREV.AI workflows"], dependencies=[Depends(exigir_segredo)])


def serializar(ev: EventoAgente) -> dict:
    from app.services.telemetria import envelope
    return {"id": str(ev.seq), "execucao_id": str(ev.execucao_id) if ev.execucao_id else None,
        "solicitacao_id": str(ev.solicitacao_id) if ev.solicitacao_id else None,
        "tipo": ev.tipo, "horario": ev.ocorrido_em.isoformat(), **envelope(ev.tipo, ev.dados)}


@router.get("")
def snapshot(solicitacao_id: uuid.UUID | None = None,
             _: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    exes = db.scalars(select(ExecucaoAgente).order_by(ExecucaoAgente.iniciado_em.desc()).limit(30)).all()
    if solicitacao_id:
        focadas = db.scalars(select(ExecucaoAgente).where(ExecucaoAgente.solicitacao_id == solicitacao_id)
                            .order_by(ExecucaoAgente.iniciado_em.desc()).limit(30)).all()
        exes = sorted({e.id: e for e in [*exes, *focadas]}.values(), key=lambda e: e.iniciado_em, reverse=True)
    tools = db.execute(select(ExecucaoFerramenta.ferramenta, func.count(),
        func.sum(func.cast(ExecucaoFerramenta.sucesso, Integer)), func.avg(ExecucaoFerramenta.duracao_ms))
        .where(func.coalesce(ExecucaoFerramenta.entrada_resumo["reaproveitada"].astext, "false") != "true")
        .where(ExecucaoFerramenta.ferramenta.not_in(["MTP01", "MTP02", "MTP03", "MTP04", "MTP05"]))
        .group_by(ExecucaoFerramenta.ferramenta)).all()
    metricas = [{"ferramenta": f, "execucoes": n, "sucessos": int(ok or 0), "falhas": n-int(ok or 0),
        "tempo_medio_ms": round(float(ms), 2) if ms is not None else None,
        "taxa_sucesso": int(ok or 0)/n, "taxa_falhas": (n-int(ok or 0))/n} for f, n, ok, ms in tools]
    mtp = db.execute(select(EventoAgente.dados["ferramenta"].astext.label("codigo_tool"),
        func.sum(case((EventoAgente.tipo == "TOOL_STARTED", 1), else_=0)),
        func.sum(case((EventoAgente.tipo == "TOOL_COMPLETED", 1), else_=0)),
        func.sum(case((EventoAgente.tipo == "TOOL_FAILED", 1), else_=0)),
        func.avg(case((EventoAgente.tipo == "TOOL_COMPLETED", func.cast(EventoAgente.dados["duracao_ms"].astext, Integer)), else_=None)))
        .where(EventoAgente.dados["ferramenta"].astext.in_(["MTP01", "MTP02", "MTP03", "MTP04", "MTP05"]),
               EventoAgente.tipo.in_(["TOOL_STARTED", "TOOL_COMPLETED", "TOOL_FAILED"]))
        .group_by("codigo_tool")).all()
    for f, n, ok, falha, ms in mtp:
        metricas.append({"ferramenta": f, "execucoes": int(n), "sucessos": int(ok), "falhas": int(falha),
            "tempo_medio_ms": round(float(ms), 2) if ms is not None else None,
            "taxa_sucesso": ok/n if n else None, "taxa_falhas": falha/n if n else None})
    evs = db.scalars(select(EventoAgente).order_by(EventoAgente.seq.desc()).limit(150)).all()
    falhas = db.scalars(select(EventoAuditoria).where(EventoAuditoria.resultado == "falha")
        .order_by(EventoAuditoria.seq.desc()).limit(20)).all()
    jobs = db.scalars(select(JobWorkflow).order_by(JobWorkflow.criado_em.desc()).limit(50)).all()
    total_chamadas = sum(m["execucoes"] for m in metricas)
    total_falhas = sum(m["falhas"] for m in metricas)
    categorias = dict(db.execute(select(EventoAgente.dados["categoria"].astext.label("categoria_incidente"), func.count())
        .where(EventoAgente.tipo == "SECURITY_ALERT").group_by("categoria_incidente")).all())
    return {"agente": "MTPREV.AI", "gerado_em": datetime.now(UTC).isoformat(),
        "eventos": [serializar(e) for e in reversed(evs)], "cursor": str(max((e.seq for e in evs), default=0)),
        "execucoes": [{"id": str(e.id), "solicitacao_id": str(e.solicitacao_id) if e.solicitacao_id else None,
            "protocolo": e.protocolo, "situacao": e.situacao, "tarefa": e.tarefa, "plano": e.plano,
            "inicio": e.iniciado_em.isoformat(), "fim": e.finalizado_em.isoformat() if e.finalizado_em else None,
            "duracao_ms": e.duracao_ms, "tentativa": e.tentativa, "modelo": e.modelo,
            "tokens_entrada": e.tokens_entrada or None, "tokens_saida": e.tokens_saida or None,
            "custo_estimado_usd": e.custo_estimado_usd if e.tokens_entrada else None,
            "erro": "Falha registrada; consulte a operação autorizada." if e.erro else None} for e in exes],
        "metricas": metricas,
        "indicadores": {"pendencias_abertas": db.scalar(select(func.count()).select_from(Pendencia).where(Pendencia.situacao == "aberta")),
            "aguardando_revisao": db.scalar(select(func.count()).select_from(Solicitacao).where(Solicitacao.situacao == "AGUARDANDO_REVISAO")),
            "respostas_aprovadas": db.scalar(select(func.count()).select_from(RespostaAprovada).where(RespostaAprovada.invalidada_em.is_(None))),
            "taxa_falhas": total_falhas / total_chamadas if total_chamadas else None},
        "seguranca_categorias": {**{k or "outros": v for k, v in categorias.items()},
            "autenticacao": db.scalar(select(func.count()).select_from(EventoAuditoria).where(
                EventoAuditoria.acao.in_(["auth.login_falhou", "auth.refresh_reutilizado"]))) +
                db.scalar(select(func.count()).select_from(EventoAgente).where(EventoAgente.tipo == "SECURITY_ALERT",
                    EventoAgente.dados["motivo"].astext == "token_invalido")),
            "documentos_rejeitados": db.scalar(select(func.count()).select_from(SolicitacaoDocumento).where(SolicitacaoDocumento.status == "rejeitado")),
            "processamento": db.scalar(select(func.count()).select_from(ExecucaoAgente).where(ExecucaoAgente.situacao == "falha"))},
        "documentos_processados": db.scalar(select(func.count()).select_from(SolicitacaoDocumento).where(SolicitacaoDocumento.status == "processado")),
        "documentos_rejeitados": db.scalar(select(func.count()).select_from(SolicitacaoDocumento).where(SolicitacaoDocumento.status == "rejeitado")),
        "workflows": [{"id": str(j.id), "ferramenta": j.ferramenta, "situacao": j.situacao,
            "solicitacao_id": str(j.solicitacao_id) if j.solicitacao_id else None,
            "execucao_id": str(j.execucao_id) if j.execucao_id else None,
            "tentativas": j.tentativas, "workflows": j.workflows or [], "resultado": j.resultado or {}} for j in jobs],
        "monitorados": [{"documento_id": str(m.documento_id), "estado": m.estado,
            "verificado_em": m.verificado_em.isoformat() if m.verificado_em else None}
            for m in db.scalars(select(MonitorInstitucional).limit(100))],
        "seguranca": [{"id": str(e.seq), "acao": e.acao, "horario": e.ocorrido_em.isoformat(), "resultado": e.resultado} for e in falhas],
        "disponibilidade": {"postgresql": "conectado", "sse": "disponivel",
            **disponibilidade_integracoes()}}


_probes: dict = {}


def disponibilidade_integracoes():
    """Sondas reais, com cache curto; não converte configuração em disponibilidade."""
    import time

    import httpx
    from redis import Redis
    if _probes and time.monotonic() - _probes["instante"] < 15:
        return _probes["resultado"]
    s = get_settings()
    resultado = {"n8n": "execucao_python", "redis": "indisponivel", "verificado_em": datetime.now(UTC).isoformat()}
    try:
        with Redis.from_url(s.redis_url, socket_connect_timeout=1, socket_timeout=1) as r:
            resultado["redis"] = "disponivel" if r.ping() else "indisponivel"
    except Exception:
        resultado["redis"] = "indisponivel"
    if s.ai_workflows_n8n:
        try:
            base = (s.n8n_webhook_base or "").split("/webhook", 1)[0]
            resposta = httpx.get(base + "/healthz", timeout=2)
            resultado["n8n"] = "disponivel" if resposta.is_success else "indisponivel"
        except Exception:
            resultado["n8n"] = "indisponivel"
    _probes.update(instante=time.monotonic(), resultado=resultado)
    return resultado


@router.get("/eventos")
async def eventos(request: Request, after: int = Query(default=0, ge=0), solicitacao_id: uuid.UUID | None = None,
                  execucao_id: uuid.UUID | None = None,
                  once: bool = False, last_event_id: str | None = Header(default=None),
                  ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR))):
    cursor = max(after, int(last_event_id) if last_event_id and last_event_id.isdigit() else 0)
    async def transmitir():
        nonlocal cursor
        for _ in range(240):
            if await request.is_disconnected():
                break
            with SessionLocal() as db:
                u = db.get(Usuario, ator.usuario_id)
                if u is None or not u.ativo or not Ator.de(u.id, u.codigos_perfis).tem(P.PROCESSAMENTO_MONITORAR):
                    break
                stmt = select(EventoAgente).where(EventoAgente.seq > cursor)
                if solicitacao_id:
                    stmt = stmt.where(EventoAgente.solicitacao_id == solicitacao_id)
                if execucao_id:
                    exe = db.get(ExecucaoAgente, execucao_id)
                    if exe is None or (solicitacao_id and exe.solicitacao_id != solicitacao_id):
                        break
                    filtro = EventoAgente.execucao_id == execucao_id
                    if exe.solicitacao_id:
                        proxima = db.scalar(select(func.min(ExecucaoAgente.iniciado_em)).where(
                            ExecucaoAgente.solicitacao_id == exe.solicitacao_id, ExecucaoAgente.iniciado_em > exe.iniciado_em))
                        comuns = and_(EventoAgente.execucao_id.is_(None), EventoAgente.solicitacao_id == exe.solicitacao_id,
                                      EventoAgente.ocorrido_em >= exe.iniciado_em)
                        if proxima:
                            comuns = and_(comuns, EventoAgente.ocorrido_em < proxima)
                        filtro = or_(filtro, comuns)
                    stmt = stmt.where(filtro)
                itens = [serializar(e) for e in db.scalars(stmt.order_by(EventoAgente.seq).limit(200))]
            for item in itens:
                cursor = int(item["id"])
                yield f"id: {cursor}\nevent: agente\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            if once:
                break
            yield ": heartbeat\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(transmitir(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class CallbackMTP(BaseModel):
    job_id: uuid.UUID
    capability: str = Field(max_length=3000)
    execucao_n8n: str = Field(pattern=r"^[\w-]{1,100}$")
    orquestrador_n8n: str | None = Field(default=None, max_length=100)


@callbacks.post("/ferramentas/{codigo}")
def executar_ferramenta(codigo: str, dados: CallbackMTP):
    from app.services.workflows_ai import executar_job
    return executar_job(dados.job_id, token=dados.capability, ferramenta=codigo,
        execucao_n8n=dados.execucao_n8n, orquestrador_n8n=dados.orquestrador_n8n)


class OperacaoIn(BaseModel):
    tipo: Literal["MONITORAR", "RAG_INDEXAR", "RELATORIO", "AUDITAR", "RETOMAR", "REVISAO", "NOTIFICAR"]
    documento_id: uuid.UUID | None = None
    solicitacao_id: uuid.UUID | None = None
    chave_idempotencia: str = Field(min_length=8, max_length=80)

    @model_validator(mode="after")
    def validar_referencias(self):
        if self.tipo == "RAG_INDEXAR" and self.documento_id is None:
            raise ValueError("Informe o documento autorizado para indexar.")
        if self.tipo in ("REVISAO", "NOTIFICAR") and self.solicitacao_id is None:
            raise ValueError("Informe a solicitação para verificar a aprovação.")
        return self


@router.post("/operacoes", status_code=202)
def operacao(dados: OperacaoIn, ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    j = db.scalar(select(JobWorkflow).where(JobWorkflow.chave == f"op:{ator.usuario_id}:{dados.chave_idempotencia}"))
    if j is not None and j.entrada != dados.model_dump(mode="json"):
        from app.core.errors import Conflito
        raise Conflito("Esta chave de idempotência já identifica outra operação.")
    if j is None:
        j = JobWorkflow(chave=f"op:{ator.usuario_id}:{dados.chave_idempotencia}", ferramenta=dados.tipo,
            usuario_id=ator.usuario_id, sessao_id=uuid.uuid4(), solicitacao_id=dados.solicitacao_id,
            entrada=dados.model_dump(mode="json"))
        db.add(j)
        db.commit()
    from app.workers.tasks import operacao_ai
    try:
        operacao_ai.delay(str(j.id))
    except Exception:
        logging.getLogger("mtprev.jobs").warning("Operação %s persistida para retomada pelo agendador", j.id)
    return {"job_id": str(j.id), "estado": j.situacao}


@router.post("/monitorados/{documento_id}", status_code=201)
def registrar_monitor(documento_id: uuid.UUID, _: Ator = Depends(exigir(P.ACERVO_GERENCIAR)), db: Session = Depends(get_db)):
    from app.core.errors import NaoEncontrado
    from app.models.acervo import DocumentoAcervo
    from app.services.manutencao_ai import url_oficial
    doc = db.get(DocumentoAcervo, documento_id)
    if doc is None:
        raise NaoEncontrado("Documento não encontrado.")
    url_oficial(doc.url or "")
    m = db.scalar(select(MonitorInstitucional).where(MonitorInstitucional.documento_id == doc.id))
    if m is None:
        m = MonitorInstitucional(documento_id=doc.id)
        db.add(m)
        db.commit()
    return {"documento_id": str(doc.id), "estado": m.estado}
