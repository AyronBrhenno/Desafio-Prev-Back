"""MTPREV.AI — agente coordenador contextual (RF11).

Percepção: gatilho (tarefa), estado da solicitação, anexos e resultados das ferramentas.
Decisão: plano contextual estruturado e ferramentas especializadas com alternativa determinística.
Ação: somente via ferramentas dos registros (contratos, permissões, auditoria).
O modelo de linguagem seleciona ferramentas e atua na geração; transições de
estado, cálculos, permissões e liberação de respostas são decididos por código.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.agents.planejamento import memoria, ondas_autorizadas, planejar
from app.ai import llm
from app.core.config import get_settings
from app.core.logging import correlation_id_var
from app.domain.estados import Situacao
from app.models.auditoria import ExecucaoAgente
from app.models.operacional import Solicitacao
from app.rules import catalogo
from app.security.contexto import Ator
from app.services import auditoria, telemetria
from app.services import solicitacoes as svc
from app.tools import ferramentas  # noqa: F401 (registra ferramentas)
from app.tools.registry import REGISTRO, ContextoFerramenta

log = logging.getLogger("mtprev.agente")
NOME = "MTPREV.AI"

PEAS = {
    "desempenho": ["precisão da classificação", "fundamentação (fontes válidas citadas)", "cobertura de evidências",
                   "segurança (zero aprovação automática)", "rastreabilidade", "latência", "taxa de falhas"],
    "ambiente": ["portal do cidadão", "solicitações", "documentos anexados", "acervo institucional", "PostgreSQL",
                 "cidadão e gestor", "memória contextual por usuário e sessão", "workflows n8n autorizados"],
    "atuadores": ["MTP01", "MTP02", "MTP03", "MTP04", "MTP05", *[f.nome for f in REGISTRO.listar()]],
    "sensores": ["mensagens do cidadão", "arquivos enviados", "registros e estados no banco", "resultados das ferramentas"],
}
LIMITES_AUTONOMIA = [
    "Não aprova, reprova nem publica respostas (não há ferramenta para isso).",
    "Só muda o estado para AGUARDANDO_REVISAO ou AGUARDANDO_COMPLEMENTACAO (ou ERRO_PROCESSAMENTO em falha).",
    "Não executa SQL arbitrário: acessa dados apenas por ferramentas com parâmetros validados.",
    "Consultas a protocolos respeitam o escopo do usuário autenticado.",
    "Limite de chamadas, timeout e novas tentativas configuráveis (AGENTE_*).",
]



def _bloquear(db: Session, solicitacao_id: uuid.UUID) -> Solicitacao | None:
    """SELECT ... FOR UPDATE OF solicitacoes (os relacionamentos carregados por LEFT JOIN não podem ser bloqueados)."""
    return db.scalar(select(Solicitacao).where(Solicitacao.id == solicitacao_id)
                     .with_for_update(of=Solicitacao).execution_options(populate_existing=True))

def _plano(sol: Solicitacao) -> list[str]:
    plano = ["classificar_solicitacao"]
    for d in sol.documentos:
        if d.status in ("recebido", "processando", "erro"):
            plano.append(f"{'transcrever_audio' if d.formato == 'audio' else 'extrair_documento'}:{d.id}")
    plano += ["validar_dados", "verificar_duplicidade", "identificar_pendencias", "consultar_regras", "buscar_acervo"]
    plano += ["gerar_minuta_individual", "encaminhar_revisao"]
    return plano


def _processar_solicitacao(db: Session, solicitacao_id: uuid.UUID, tarefa: str = "processar_solicitacao",
                          tentativa: int = 1) -> dict:
    """Executa (ou retoma) o processamento. Idempotente: etapas concluídas são reaproveitadas."""
    s = get_settings()
    ator = Ator.sistema("agente")
    sol = _bloquear(db, solicitacao_id)
    if sol is None:
        raise ValueError("Solicitação inexistente.")
    if sol.situacao in (Situacao.RECEBIDA.value, Situacao.AGUARDANDO_COMPLEMENTACAO.value, Situacao.ERRO_PROCESSAMENTO.value,
                        Situacao.REPROVADA.value, Situacao.EM_CORRECAO.value):
        svc.transitar(db, sol, Situacao.EM_PROCESSAMENTO, "processamento_iniciado",
                      "Sua solicitação está sendo analisada.", ator, detalhes={"tarefa": tarefa})
    elif sol.situacao != Situacao.EM_PROCESSAMENTO.value:
        return {"ignorada": True, "motivo": f"situação {sol.situacao} não requer processamento"}
    db.commit()  # ponto de retomada: estado EM_PROCESSAMENTO persistido

    plano = _plano(sol)
    exe = ExecucaoAgente(correlation_id=correlation_id_var.get() or uuid.uuid4().hex, tarefa=tarefa, solicitacao_id=sol.id,
                         protocolo=sol.protocolo, plano=plano, modelo=llm.nome_modelo(), versao_prompt=s.versao_prompt,
                         tentativa=tentativa)
    db.add(exe)
    db.flush()
    ctx = ContextoFerramenta(db=db, ator=ator, papel="orquestrador", execucao_id=exe.id)
    ctx.solicitacao_id, ctx.monitorar = sol.id, True
    db.commit()
    telemetria.emitir("REQUEST_RECEIVED", {"protocolo": sol.protocolo, "estado": sol.situacao,
        "tentativa": tentativa}, execucao_id=exe.id, solicitacao_id=sol.id)
    inicio = time.perf_counter()
    try:
        cls = REGISTRO.executar(ctx, "classificar_solicitacao", {"texto": sol.descricao, "servico_informado": sol.categoria})
        for etapa in plano:
            if ":" in etapa:
                nome, doc_id = etapa.split(":", 1)
                REGISTRO.executar(ctx, nome, {"documento_id": doc_id})
                db.commit()  # cada documento concluído é preservado em caso de falha posterior
        from app.models.operacional import DadoExtraido, Pendencia
        from app.security import injecao
        transcricoes = db.scalars(select(DadoExtraido.trecho).where(DadoExtraido.solicitacao_id == sol.id,
            DadoExtraido.tipo == "transcricao")).all()
        texto_contextual = sol.descricao + " " + " ".join(t or "" for t in transcricoes)[:5000]
        if injecao.suspeito(texto_contextual):
            telemetria.emitir("SECURITY_ALERT", {"protocolo": sol.protocolo, "motivo": "instrucoes_nao_confiaveis",
                "categoria": "prompt_injection", "estado": "conteudo_isolado"}, execucao_id=exe.id, solicitacao_id=sol.id)
            texto_contextual = catalogo.servico(sol.categoria)["nome"]
        mem = memoria(db, Ator.de(sol.solicitante_id, ["CIDADAO"]), sol.id, solicitacao_id=sol.id)
        inicio_plano = time.perf_counter()
        p, planejador, met = planejar(texto_contextual, sol.categoria,
            anteriores=[catalogo.servico(c)["nome"] for c in (mem.contexto or {}).get("ferramentas", [])
                        if c in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"}],
            adicionais=(sol.dados_informados or {}).get("servicos_adicionais", []))
        mem.contexto = {"intencao": p.intencao, "ferramentas": p.ferramentas, "protocolo": sol.protocolo}
        sol.dados_informados = {**(sol.dados_informados or {}), "servicos_adicionais": [c for c in p.ferramentas if c != sol.categoria]}
        exe.plano = [*plano[:-2], *[c for onda in ondas_autorizadas(p.ferramentas) for c in onda], *plano[-2:]]
        ctx.tokens_entrada += met.get("tokens_entrada", 0)
        ctx.tokens_saida += met.get("tokens_saida", 0)
        ctx.custo_usd += met.get("custo_estimado_usd", 0)
        telemetria.emitir("INTENT_CLASSIFIED", {"protocolo": sol.protocolo, "intencao": p.intencao,
            "ferramentas": p.ferramentas, "planejador": planejador, "duracao_ms": round((time.perf_counter() - inicio_plano) * 1000, 2),
            **met}, execucao_id=exe.id, solicitacao_id=sol.id)
        REGISTRO.executar(ctx, "validar_dados", {"solicitacao_id": sol.id})
        dup = REGISTRO.executar(ctx, "verificar_duplicidade", {"solicitacao_id": sol.id})
        pend = REGISTRO.executar(ctx, "identificar_pendencias", {"solicitacao_id": sol.id})
        cfg = REGISTRO.executar(ctx, "consultar_regras", {"servico": sol.categoria, "dados": sol.dados_informados or {}})
        evid = REGISTRO.executar(ctx, "buscar_acervo", {"consulta": f"{cfg.nome}: {sol.descricao[:400]}", "servico": sol.categoria})
        db.commit()
        from app.services.workflows_ai import executar_plano
        correcoes = db.execute(select(DadoExtraido.id, DadoExtraido.valor, DadoExtraido.corrigido_em)
            .where(DadoExtraido.solicitacao_id == sol.id, DadoExtraido.corrigido_por_id.is_not(None))).all()
        fingerprint = hashlib.sha256(json.dumps({"dados": sol.dados_informados,
            "documentos": sorted(d.sha256 for d in sol.documentos), "correcoes": [tuple(x) for x in correcoes]},
            sort_keys=True, default=str).encode()).hexdigest()
        from app.models.acervo import DocumentoAcervo, VersaoDocumento
        versoes_rag = db.scalars(select(VersaoDocumento.hash).join(DocumentoAcervo)
            .where(VersaoDocumento.atual, DocumentoAcervo.ativo, DocumentoAcervo.status_autorizacao == "autorizado")
            .order_by(VersaoDocumento.hash)).all()
        fingerprint = hashlib.sha256((fingerprint + "".join(versoes_rag)).encode()).hexdigest()
        analises = executar_plano(ctx, sol, p.ferramentas, fingerprint)
        db.execute(delete(Pendencia).where(Pendencia.solicitacao_id == sol.id, Pendencia.chave.like("agente:%")))
        adicionais_pendentes = 0
        for analise in analises:
            if analise["servico"] == sol.categoria and not (analise.get("interrompida") or analise.get("contradicoes")):
                continue
            for descricao in analise["pendencias"]:
                chave = "agente:" + hashlib.sha256(descricao.encode()).hexdigest()[:30]
                db.add(Pendencia(solicitacao_id=sol.id, chave=chave, tipo="documento_ausente" if "envie " in descricao else "dado_ausente",
                    descricao=descricao, fonte=analise["servico"], visivel_cidadao=True))
                adicionais_pendentes += 1
        db.flush()
        simulacao = None
        # O cálculo vem exclusivamente da tool MTP02 validada, que pode interrompê-lo
        # por contradição, evidência insegura ou dependência incompleta.
        simulacao = next((a["calculo"] for a in analises if a["servico"] == "MTP02" and a["calculo"]), simulacao)
        if time.perf_counter() - inicio > s.agente_max_duracao_s:
            raise TimeoutError("Orçamento de tempo do agente excedido.")
        if ctx.custo_usd > s.agente_orcamento_usd:
            raise TimeoutError("Orçamento estimado de IA excedido; revisão humana necessária.")
        minuta = REGISTRO.executar(ctx, "gerar_minuta_individual", {"solicitacao_id": sol.id, "simulacao": simulacao, "analises": analises})
        if pend.bloqueantes + adicionais_pendentes > 0:
            destino, motivo = "complementacao", f"{pend.bloqueantes + adicionais_pendentes} pendência(s) bloqueante(s)"
        else:
            destino, motivo = "revisao", f"minuta v{minuta.versao} ({minuta.resultado_proposto}); evidências: {minuta.cobertura}"
        enc = REGISTRO.executar(ctx, "encaminhar_revisao", {"solicitacao_id": sol.id, "destino": destino, "motivo": motivo})
        exe.situacao = "concluida"
        exe.encaminhado_humano = True
        exe.fontes = [{"identificador": e.identificador, "pagina": e.pagina} for e in evid.evidencias]
        resultado = {"situacao": enc.situacao, "minuta_versao": minuta.versao, "pendencias": pend.bloqueantes,
                     "classificacao": cls.servico_sugerido, "duplicidades": dup.solicitacoes_abertas_mesmo_servico,
                     "evidencia_suficiente": evid.suficiente}
    except Exception as e:
        db.rollback()
        log.exception("falha_processamento protocolo=%s", sol.protocolo)
        sol = _bloquear(db, solicitacao_id)
        if sol.situacao == Situacao.EM_PROCESSAMENTO.value:
            svc.transitar(db, sol, Situacao.ERRO_PROCESSAMENTO, "erro_processamento",
                          "Ocorreu uma falha técnica no processamento. A equipe foi notificada e o processamento será retomado.",
                          ator, detalhes={"erro": type(e).__name__})
        exe = db.get(ExecucaoAgente, ctx.execucao_id)
        exe.situacao, exe.erro = "falha", type(e).__name__
        exe.chamadas_ferramentas, exe.encaminhado_humano = ctx.chamadas, True
        exe.finalizado_em = datetime.now(UTC)
        exe.duracao_ms = int((time.perf_counter() - inicio) * 1000)
        auditoria.registrar(db, "agente.falha", "solicitacao", sol.id, protocolo=sol.protocolo, etapa="ERRO_PROCESSAMENTO",
                            resultado="falha", detalhes={"erro": type(e).__name__, "tentativa": tentativa})
        db.commit()
        telemetria.emitir("TOOL_FAILED", {"protocolo": sol.protocolo, "erro": type(e).__name__,
            "estado": "ERRO_PROCESSAMENTO", "tentativa": tentativa}, execucao_id=exe.id, solicitacao_id=sol.id)
        raise
    exe.chamadas_ferramentas = ctx.chamadas
    exe.tokens_entrada, exe.tokens_saida, exe.custo_estimado_usd = ctx.tokens_entrada, ctx.tokens_saida, ctx.custo_usd
    exe.finalizado_em = datetime.now(UTC)
    exe.duracao_ms = int((time.perf_counter() - inicio) * 1000)
    auditoria.registrar(db, "agente.processamento_concluido", "solicitacao", sol.id, protocolo=sol.protocolo,
                        etapa=sol.situacao, versao_artefato=resultado["minuta_versao"],
                        detalhes={**resultado, "modelo": exe.modelo, "versao_prompt": exe.versao_prompt,
                                  "chamadas": ctx.chamadas, "fontes": exe.fontes})
    db.commit()
    telemetria.emitir("MISSING_INFORMATION" if destino == "complementacao" else "HUMAN_REVIEW_REQUIRED",
        {"protocolo": sol.protocolo, "estado": sol.situacao, "versao": minuta.versao, "minuta_id": minuta.minuta_id,
         "pendencias": pend.bloqueantes + adicionais_pendentes, "duracao_ms": exe.duracao_ms,
         "tokens_entrada": exe.tokens_entrada, "tokens_saida": exe.tokens_saida, "custo_estimado_usd": exe.custo_estimado_usd},
        execucao_id=exe.id, solicitacao_id=sol.id)
    return resultado


def processar_solicitacao(db: Session, solicitacao_id: uuid.UUID, tarefa: str = "processar_solicitacao", tentativa: int = 1) -> dict:
    from app.core.database import engine
    chave = int.from_bytes(solicitacao_id.bytes[:8], "big", signed=True)
    # O lock de sessão permanece durante commits e chamadas externas, sem bloquear callbacks n8n de leitura.
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(:chave)"), {"chave": chave}):
            return {"ignorada": True, "motivo": "solicitação em execução por outro worker"}
        try:
            return _processar_solicitacao(db, solicitacao_id, tarefa, tentativa)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:chave)"), {"chave": chave})
            lock.commit()
