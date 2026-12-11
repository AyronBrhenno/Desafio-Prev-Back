"""Contratos de ferramentas e monitoramento das execuções do agente."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.orquestrador import LIMITES_AUTONOMIA, NOME, PEAS
from app.api.deps import exigir
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import NaoEncontrado
from app.models.auditoria import ExecucaoAgente, ExecucaoFerramenta
from app.models.operacional import TarefaProcessamento
from app.security.contexto import Ator
from app.security.rbac import P
from app.tools.registry import REGISTRO

router = APIRouter(prefix="/agente", tags=["Agente TchapIA Orchestrator"])


def serializar_execucao(db: Session, x: ExecucaoAgente, ferramentas: bool = False) -> dict:
    d = {"id": str(x.id), "correlation_id": x.correlation_id, "tarefa": x.tarefa, "protocolo": x.protocolo, "situacao": x.situacao,
         "modelo": x.modelo, "versao_prompt": x.versao_prompt, "chamadas_ferramentas": x.chamadas_ferramentas, "tentativa": x.tentativa,
         "tokens_entrada": x.tokens_entrada, "tokens_saida": x.tokens_saida, "custo_estimado_usd": x.custo_estimado_usd,
         "fontes": x.fontes, "erro": x.erro, "iniciado_em": x.iniciado_em.isoformat(), "duracao_ms": x.duracao_ms, "plano": x.plano}
    if ferramentas:
        d["ferramentas"] = [{"ordem": f.ordem, "ferramenta": f.ferramenta, "sucesso": f.sucesso, "erro": f.erro, "tentativas": f.tentativas,
                             "duracao_ms": f.duracao_ms, "entrada": f.entrada_resumo, "saida": f.saida_resumo}
                            for f in db.scalars(select(ExecucaoFerramenta).where(ExecucaoFerramenta.execucao_id == x.id)
                                                .order_by(ExecucaoFerramenta.ordem))]
    return d


@router.get("/especificacao", summary="Quadro PEAS, limites de autonomia e contratos das ferramentas")
def especificacao(_: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR))):
    from app.tools.especializadas import REGISTRO_MTP
    return {"nome": NOME, "peas": PEAS, "limites_autonomia": LIMITES_AUTONOMIA,
            "ferramentas_especializadas": [{"nome": f.nome, "descricao": f.descricao,
                "entrada": f.entrada.model_json_schema(), "saida": f.saida.model_json_schema()} for f in REGISTRO_MTP.listar()],
            "ferramentas": [{"nome": f.nome, "descricao": f.descricao, "papeis": sorted(f.papeis),
                             "entrada": f.entrada.model_json_schema(), "saida": f.saida.model_json_schema()} for f in REGISTRO.listar()]}


@router.get("/monitoramento", summary="Execuções, falhas, latência, tokens e custo estimado")
def monitoramento(_: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    agg = db.execute(select(func.count(), func.count().filter(ExecucaoAgente.situacao == "falha"), func.avg(ExecucaoAgente.duracao_ms),
                            func.percentile_cont(0.95).within_group(ExecucaoAgente.duracao_ms), func.sum(ExecucaoAgente.tokens_entrada),
                            func.sum(ExecucaoAgente.tokens_saida), func.sum(ExecucaoAgente.custo_estimado_usd))).one()
    ferr = db.execute(select(ExecucaoFerramenta.ferramenta, func.count(), func.count().filter(~ExecucaoFerramenta.sucesso),
                             func.avg(ExecucaoFerramenta.duracao_ms)).group_by(ExecucaoFerramenta.ferramenta)
                      .order_by(ExecucaoFerramenta.ferramenta)).all()
    tarefas = dict(db.execute(select(TarefaProcessamento.situacao, func.count()).group_by(TarefaProcessamento.situacao)).all())
    ultimas = db.scalars(select(ExecucaoAgente).order_by(ExecucaoAgente.iniciado_em.desc()).limit(25)).all()
    s = get_settings()
    return {"resumo": {"execucoes": agg[0], "falhas": agg[1], "taxa_falhas": round(agg[1] / agg[0], 4) if agg[0] else None,
                       "latencia_media_ms": round(agg[2] or 0), "latencia_p95_ms": round(agg[3] or 0), "tokens_entrada": agg[4] or 0,
                       "tokens_saida": agg[5] or 0, "custo_estimado_usd": round(agg[6] or 0, 6)},
            "ferramentas": [{"ferramenta": n, "chamadas": c, "falhas": fl, "latencia_media_ms": round(m or 0)} for n, c, fl, m in ferr],
            "tarefas": tarefas, "ultimas_execucoes": [serializar_execucao(db, x) for x in ultimas],
            "configuracao": {"llm_provedor": s.llm_provedor, "llm_modelo": s.llm_modelo if s.llm_provedor != "nenhum" else None,
                             "embeddings": f"{s.embeddings_provedor}:{s.embeddings_modelo}", "transcricao": s.transcricao_provedor,
                             "max_chamadas": s.agente_max_chamadas, "timeout_s": s.agente_timeout_ferramenta_s,
                             "max_tentativas": s.agente_max_tentativas, "versao_prompt": s.versao_prompt}}


@router.get("/execucoes/{execucao_id}")
def execucao(execucao_id: uuid.UUID, _: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    x = db.get(ExecucaoAgente, execucao_id)
    if x is None:
        raise NaoEncontrado("Execução não encontrada.")
    return serializar_execucao(db, x, True)
