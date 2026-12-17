"""Execução real de sub-workflows com capacidade curta vinculada ao usuário, sessão e ferramenta."""
from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from sqlalchemy import select

from app.agents.planejamento import etapas_autorizadas, ondas_autorizadas
from app.ai.llm import estimar_custo
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import Conflito, NaoAutorizado
from app.models.inteligencia import EventoAgente, JobWorkflow, MemoriaAgente
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.services import auditoria
from app.services.telemetria import emitir
from app.tools.especializadas import REGISTRO_MTP, EntradaMTP, SaidaMTP
from app.tools.registry import ContextoFerramenta, LimiteChamadas


class DependenciaPendente(Conflito):
    codigo = "dependencia_pendente"


def _resultado_validado(codigo: str, dados) -> SaidaMTP:
    r = SaidaMTP.model_validate(dados)
    if r.servico != codigo:
        raise Conflito("O resultado não corresponde à ferramenta autorizada.")
    return r


def _validar_dependencias(db, job: JobWorkflow) -> list[uuid.UUID]:
    """O modelo não escolhe predecessores nem reutiliza resultados de outra impressão."""
    plano = job.entrada.get("_plano") or [job.ferramenta]
    etapas = {e.ferramenta: e.depende_de for e in etapas_autorizadas(plano)}
    if job.ferramenta not in etapas:
        raise NaoAutorizado("Ferramenta fora do plano autorizado.")
    try:
        ids = [uuid.UUID(x) for x in job.entrada.get("_dependencias", [])]
    except (ValueError, TypeError, AttributeError) as e:
        raise NaoAutorizado("Referência de dependência inválida.") from e
    if len(ids) != len(set(ids)) or job.id in ids or len(ids) > 4:
        raise NaoAutorizado("Dependências fora do plano autorizado.")
    dependencias = []
    for ident in ids:
        anterior = db.get(JobWorkflow, ident)
        if (anterior is None or anterior.usuario_id != job.usuario_id or anterior.sessao_id != job.sessao_id
                or anterior.solicitacao_id != job.solicitacao_id
                or anterior.entrada.get("_impressao") != job.entrada.get("_impressao")):
            raise NaoAutorizado("Dependência fora do escopo do pedido e da versão de entrada.")
        dependencias.append(anterior)
    if {d.ferramenta for d in dependencias} != set(etapas[job.ferramenta]):
        raise NaoAutorizado("Dependências não correspondem ao plano autorizado.")
    if any(d.situacao != "concluida" for d in dependencias):
        raise DependenciaPendente("A ferramenta aguarda a conclusão das etapas anteriores.")
    for d in dependencias:
        _resultado_validado(d.ferramenta, d.resultado)
    return ids


def capacidade(job: JobWorkflow) -> str:
    return jwt.encode({"sub": str(job.id), "tool": job.ferramenta, "uid": str(job.usuario_id),
        "session": str(job.sessao_id), "aud": "mtprev-ai-workflow", "exp": datetime.now(UTC) + timedelta(minutes=10)},
        get_settings().jwt_segredo, algorithm="HS256")


def validar_capacidade(job: JobWorkflow, token: str, ferramenta: str):
    try:
        c = jwt.decode(token, get_settings().jwt_segredo, algorithms=["HS256"], audience="mtprev-ai-workflow")
        if (c["sub"], c["tool"], c["uid"], c["session"]) != (str(job.id), ferramenta, str(job.usuario_id), str(job.sessao_id)):
            raise ValueError("escopo")
    except (jwt.PyJWTError, ValueError, KeyError) as e:
        raise NaoAutorizado("Capacidade de workflow inválida ou expirada.") from e


def _executar_job(job_id: uuid.UUID, *, token: str | None = None, ferramenta: str | None = None,
                 execucao_n8n: str | None = None, orquestrador_n8n: str | None = None) -> dict:
    with SessionLocal.begin() as db:
        job = db.scalar(select(JobWorkflow).where(JobWorkflow.id == job_id).with_for_update())
        if job is None:
            raise NaoAutorizado("Job não autorizado.")
        if token is not None:
            validar_capacidade(job, token, ferramenta or "")
        operacoes = {"MONITORAR", "RAG_INDEXAR", "RELATORIO", "AUDITAR", "RETOMAR", "REVISAO", "NOTIFICAR"}
        if job.ferramenta not in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"} | operacoes:
            raise NaoAutorizado("Ferramenta fora da capacidade autorizada.")
        u = db.get(Usuario, job.usuario_id)
        if u is None or not u.ativo:
            raise NaoAutorizado("Solicitante inativo.")
        if job.situacao == "concluida":
            return job.resultado if job.ferramenta in operacoes else _resultado_validado(job.ferramenta, job.resultado).model_dump(mode="json")
        if job.tentativas >= get_settings().agente_max_tentativas:
            raise Conflito("Limite de tentativas do workflow atingido.")
        dependencias = _validar_dependencias(db, job) if job.ferramenta not in operacoes else []
        if job.chave.startswith("demo:falha:"):
            from app.services.demonstracao_ai import induzir_falha_controlada
            induzir_falha_controlada(job)
        if job.situacao == "falha":
            emitir("RECOVERY_ATTEMPT", {"ferramenta": job.ferramenta, "job_id": str(job.id),
                "tentativa": job.tentativas + 1, "execucao_n8n": execucao_n8n,
                "orquestrador_n8n": orquestrador_n8n, "estado": "retomando_job"},
                execucao_id=job.execucao_id, solicitacao_id=job.solicitacao_id)
        job.tentativas += 1
        if job.ferramenta in operacoes:
            from app.services.manutencao_ai import executar_operacao
            job.resultado = executar_operacao(db, job, Ator.de(u.id, u.codigos_perfis))
            job.situacao = "concluida"
            job.workflows = [{"workflow": job.ferramenta, "execucao_n8n": execucao_n8n}] if execucao_n8n else []
            auditoria.registrar(db, "agente.workflow.concluido", "job_workflow", job.id,
                usuario_id=u.id, perfil="GESTOR", detalhes={"ferramenta": job.ferramenta,
                "tentativas": job.tentativas, "execucao_n8n": execucao_n8n, "modo": "n8n" if execucao_n8n else "python"})
            db.flush()
            db.commit()
            emitir("WORKFLOW_COMPLETED", {"workflow": job.ferramenta, "job_id": str(job.id),
                "execucao_n8n": execucao_n8n, "resultado": job.resultado})
            if job.ferramenta == "RELATORIO":
                emitir("DRAFT_GENERATED", job.resultado)
                emitir("HUMAN_REVIEW_REQUIRED", job.resultado)
            return job.resultado
        ctx = ContextoFerramenta(db, Ator.de(u.id, ["CIDADAO"]), "especialista", execucao_id=job.execucao_id,
                                solicitacao_id=job.solicitacao_id, monitorar=True)
        # A execução da ferramenta é registrada no fluxo principal; evita FK para uma transação não confirmada.
        exec_id = ctx.execucao_id
        ctx.telemetria_execucao_id = exec_id
        ctx.execucao_id = None
        try:
            entrada = {k: v for k, v in job.entrada.items() if not k.startswith("_")}
            entrada["dependencias"] = dependencias
            r = REGISTRO_MTP.executar(ctx, job.ferramenta, EntradaMTP.model_validate(entrada))
        except Exception:
            emitir("workflow.falha", {"ferramenta": job.ferramenta, "job_id": str(job.id), "erro": "execucao_falhou"},
                   execucao_id=exec_id, solicitacao_id=job.solicitacao_id)
            raise
        r = _resultado_validado(job.ferramenta, r)
        job.resultado = r.model_dump(mode="json")
        job.situacao = "concluida"
        job.workflows = ([{"workflow": job.ferramenta, "execucao_n8n": execucao_n8n,
                           "orquestrador_n8n": orquestrador_n8n}] if execucao_n8n else [])
        auditoria.registrar(db, "agente.workflow.concluido", "job_workflow", job.id,
            usuario_id=u.id, perfil="CIDADAO", detalhes={"ferramenta": job.ferramenta,
            "tentativas": job.tentativas, "execucao_n8n": execucao_n8n, "modo": "n8n" if execucao_n8n else "python"})
        db.flush()
        db.commit()
        emitir("workflow.concluido", {"ferramenta": job.ferramenta, "job_id": str(job.id),
            "modo": "n8n" if execucao_n8n else "python", "execucao_n8n": execucao_n8n,
            "orquestrador_n8n": orquestrador_n8n, "fontes": [f.model_dump() for f in r.fontes],
            "pendencias": r.pendencias, "resultado": {"servico": r.servico, "estado": r.estado,
                "calculo": r.calculo, "contradicoes": [c.model_dump() for c in r.contradicoes],
                "dependencias": [d.model_dump(mode="json") for d in r.dependencias], "interrompida": r.interrompida,
                "revisao_humana_obrigatoria": True}}, execucao_id=exec_id, solicitacao_id=job.solicitacao_id)
        return job.resultado


def executar_job(job_id: uuid.UUID, **kwargs) -> dict:
    try:
        return _executar_job(job_id, **kwargs)
    except NaoAutorizado:
        emitir("SECURITY_ALERT", {"motivo": "capacidade_ou_ferramenta_nao_autorizada"})
        raise
    except DependenciaPendente:
        with SessionLocal() as db:
            j = db.get(JobWorkflow, job_id)
            if j is not None:
                emitir("DEPENDENCY_WAITING", {"ferramenta": j.ferramenta, "job_id": str(j.id),
                    "estado": "aguardando_dependencia"}, execucao_id=j.execucao_id, solicitacao_id=j.solicitacao_id)
        raise
    except Exception as e:
        with SessionLocal.begin() as db:
            j = db.scalar(select(JobWorkflow).where(JobWorkflow.id == job_id).with_for_update())
            if j is not None and j.situacao != "concluida":
                j.tentativas = min(j.tentativas + 1, get_settings().agente_max_tentativas)
                j.situacao, j.erro = "falha", type(e).__name__
                auditoria.registrar(db, "agente.workflow.falha", "job_workflow", j.id,
                    usuario_id=j.usuario_id, resultado="falha", detalhes={"ferramenta": j.ferramenta,
                    "tentativas": j.tentativas, "erro": type(e).__name__})
                emitir("WORKFLOW_FAILED", {"ferramenta": j.ferramenta, "job_id": str(j.id),
                    "erro": type(e).__name__, "tentativa": j.tentativas,
                    "execucao_n8n": kwargs.get("execucao_n8n"), "orquestrador_n8n": kwargs.get("orquestrador_n8n")},
                    execucao_id=j.execucao_id, solicitacao_id=j.solicitacao_id)
        raise


def despachar_operacao(job_id: uuid.UUID):
    s = get_settings()
    with SessionLocal() as db:
        j = db.get(JobWorkflow, job_id)
        codigo, token = j.ferramenta, capacidade(j)
    caminhos = {"RAG_INDEXAR": "rag-indexacao", "MONITORAR": "monitoramento", "RELATORIO": "relatorio-gerencial",
                "AUDITAR": "auditoria", "RETOMAR": "falhas", "REVISAO": "revisao-humana", "NOTIFICAR": "notificacao"}
    if s.ai_workflows_n8n:
        try:
            r = httpx.post(s.n8n_webhook_base.rstrip("/") + "/mtprev-ai-" + caminhos[codigo],
                json={"job_id": str(job_id), "capability": token}, headers={"X-MTPrev-Secret": s.n8n_secret},
                timeout=s.ai_workflow_timeout_s)
            r.raise_for_status()
            with SessionLocal() as db:
                if db.get(JobWorkflow, job_id).situacao == "concluida":
                    return
            raise Conflito("Automação não confirmou a operação.")
        except Exception as e:
            emitir("WORKFLOW_FAILED", {"workflow": codigo, "erro": type(e).__name__, "job_id": str(job_id)})
            if not s.ai_fallback_local:
                raise
    executar_job(job_id)


def _contexto_publico(ctx, sol, onda: list[str], etapas: dict, resultados: dict) -> dict:
    """Contexto verificável para o Agent, sem valores pessoais, documentos ou texto livre."""
    mem = ctx.db.scalar(select(MemoriaAgente).where(MemoriaAgente.usuario_id == sol.solicitante_id,
        MemoriaAgente.sessao_id == sol.id))
    lembradas = [c for c in (mem.contexto or {}).get("ferramentas", [])
                 if c in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"}] if mem else []
    versoes = sorted({str(f["versao_id"]) for r in resultados.values() for f in r.get("fontes", [])})
    anteriores = []
    for codigo, resultado in resultados.items():
        calculo = resultado.get("calculo") or {}
        anteriores.append({"ferramenta": codigo, "estado": resultado["estado"],
            "interrompida": resultado.get("interrompida", False), "pendencias_identificadas": len(resultado.get("pendencias", [])),
            "contradicoes": [c["codigo"] for c in resultado.get("contradicoes", [])],
            "calculo": {"situacao": calculo.get("situacao"), "regras": [
                {"codigo": r.get("codigo"), "atende": r.get("atende")} for r in calculo.get("regras", [])]} if calculo else None})
    return {"protocolo": sol.protocolo, "servico_principal": sol.categoria, "etapa_atual": onda,
        "dependencias": [{"ferramenta": c, "depende_de": etapas[c]} for c in onda],
        "memoria": {"ferramentas": lembradas}, "resultados_anteriores": anteriores,
        "documentos": {"total": len(sol.documentos), "processados": sum(d.status == "processado" for d in sol.documentos),
            "com_erro": sum(d.status in ("erro", "rejeitado") for d in sol.documentos),
            "formatos": sorted({d.formato for d in sol.documentos})},
        "fontes": {"versoes_recuperadas": versoes, "quantidade_versoes": len(versoes)}}


def executar_plano(ctx: ContextoFerramenta, sol, ferramentas: list[str], fingerprint: str) -> list[dict]:
    etapas = {e.ferramenta: e.depende_de for e in etapas_autorizadas(ferramentas)}
    ferramentas = list(etapas)
    if ctx.chamadas + len(ferramentas) > ctx.max_chamadas:
        raise LimiteChamadas("Plano excede o orçamento de chamadas autorizado.")
    s = get_settings()
    if ctx.custo_usd > s.agente_orcamento_usd:
        raise LimiteChamadas("O orçamento estimado de IA conhecido pelo backend foi excedido.")
    prazo = time.monotonic() + s.agente_max_duracao_s
    jobs = []
    with SessionLocal.begin() as db:
        salvos = {}
        for codigo in ferramentas:
            chave = hashlib.sha256(f"etapas-v3:{sol.solicitante_id}:{sol.id}:{codigo}:{fingerprint}".encode()).hexdigest()
            j = db.scalar(select(JobWorkflow).where(JobWorkflow.chave == chave))
            if j is None:
                j = JobWorkflow(chave=chave, ferramenta=codigo, usuario_id=sol.solicitante_id, sessao_id=sol.id,
                    solicitacao_id=sol.id, execucao_id=ctx.execucao_id,
                    entrada={"solicitacao_id": str(sol.id), "consulta": sol.descricao})
                db.add(j)
                db.flush()
            salvos[codigo] = j
        for codigo, j in salvos.items():
            if j.situacao != "concluida":
                j.execucao_id = ctx.execucao_id
                j.entrada = {**j.entrada, "_plano": ferramentas, "_impressao": fingerprint,
                    "_dependencias": [str(salvos[c].id) for c in etapas[codigo]]}
            jobs.append({"job_id": str(j.id), "ferramenta": codigo, "capability": capacidade(j),
                         "concluida": j.situacao == "concluida"})
    resultados = {}
    por_codigo = {j["ferramenta"]: j for j in jobs}
    for onda in ondas_autorizadas(ferramentas):
        restantes = prazo - time.monotonic()
        if restantes <= 0:
            raise TimeoutError("Tempo de execução do plano excedido; interrompido com resultados preservados.")
        pendentes = [por_codigo[c] for c in onda if not por_codigo[c]["concluida"]]
        if s.ai_workflows_n8n and pendentes:
            try:
                if not s.n8n_webhook_base or not s.n8n_secret:
                    raise ValueError("Integração n8n não configurada.")
                inicio_onda = time.perf_counter()
                resposta = httpx.post(s.n8n_webhook_base.rstrip("/") + "/mtprev-ai-orquestrador",
                    json={"jobs": pendentes, "intencao": " + ".join(onda),
                          "contexto_publico": _contexto_publico(ctx, sol, onda, etapas, resultados)},
                    headers={"X-MTPrev-Secret": s.n8n_secret}, timeout=min(s.ai_workflow_timeout_s, restantes))
                resposta.raise_for_status()
                try:
                    envelope = resposta.json()
                except ValueError:
                    envelope = None
                dados_onda = {"duracao_ms": round((time.perf_counter() - inicio_onda) * 1000, 2), "modo": "n8n"}
                uso = envelope.get("uso_ia") if isinstance(envelope, dict) else None
                if isinstance(uso, dict):
                    modelo, entrada, saida = uso.get("modelo"), uso.get("tokens_entrada"), uso.get("tokens_saida")
                    if isinstance(modelo, str) and all(type(v) is int and v >= 0 for v in (entrada, saida)):
                        dados_onda.update(modelo=modelo, tokens_entrada=entrada, tokens_saida=saida,
                                          custo_estimado_usd=estimar_custo(modelo, entrada, saida))
                emitir("ORQUESTRACAO_N8N_MEDIDA", dados_onda, execucao_id=ctx.execucao_id, solicitacao_id=sol.id)
            except Exception as e:
                emitir("workflow.falha", {"workflow": "orquestrador", "erro": type(e).__name__, "modo": "n8n"},
                       execucao_id=ctx.execucao_id, solicitacao_id=sol.id)
                if not s.ai_fallback_local:
                    raise
        for codigo in onda:
            if time.monotonic() > prazo:
                raise TimeoutError("Tempo de execução do plano excedido; interrompido com resultados preservados.")
            j = por_codigo[codigo]
            with SessionLocal() as db:
                salvo = db.get(JobWorkflow, uuid.UUID(j["job_id"]))
                concluido = salvo.situacao == "concluida"
                resultado = salvo.resultado
            if not concluido:
                if s.ai_workflows_n8n and not s.ai_fallback_local:
                    raise Conflito("Workflow não concluiu a ferramenta. Retomada necessária.")
                if s.ai_workflows_n8n:
                    emitir("workflow.recuperacao_local", {"ferramenta": codigo, "job_id": j["job_id"], "modo": "python"},
                           execucao_id=ctx.execucao_id, solicitacao_id=sol.id)
                resultado = executar_job(uuid.UUID(j["job_id"]))
            r = _resultado_validado(codigo, resultado)
            ctx.chamadas += 1
            if j["concluida"]:
                emitir("TOOL_RESULT_REUSED", {"ferramenta": codigo, "job_id": j["job_id"], "estado": "reaproveitado",
                    "fontes": [f.model_dump() for f in r.fontes], "pendencias": r.pendencias,
                    "resultado": {"servico": r.servico, "estado": r.estado, "calculo": r.calculo,
                        "contradicoes": [c.model_dump() for c in r.contradicoes], "interrompida": r.interrompida,
                        "revisao_humana_obrigatoria": True}}, execucao_id=ctx.execucao_id, solicitacao_id=sol.id)
            medicao = ctx.db.scalar(select(EventoAgente).where(EventoAgente.execucao_id == ctx.execucao_id,
                EventoAgente.solicitacao_id == sol.id, EventoAgente.tipo == "TOOL_COMPLETED",
                EventoAgente.dados["ferramenta"].astext == codigo)
                .order_by(EventoAgente.seq.desc()).limit(1))
            duracao = medicao.dados.get("duracao_ms", 0) if medicao and not j["concluida"] else 0
            REGISTRO_MTP._registrar(ctx, REGISTRO_MTP.get(codigo), {"solicitacao_id": str(sol.id), "reaproveitada": j["concluida"]},
                                    r, True, None, 1, time.perf_counter() - duracao / 1000)
            resultados[codigo] = r.model_dump(mode="json")
    return [resultados[c] for c in ferramentas]
