"""Indicadores do dashboard (RF07) calculados por SQL determinístico no PostgreSQL.

Unidade de contagem: solicitação (id único) → não há dupla contagem. Solicitações sinalizadas como
possível duplicata NÃO são excluídas (podem ser legítimas), mas são reportadas em indicador próprio.
Tempos só consideram registros com ambos os marcos preenchidos (ausentes são excluídos e contados).
Aprovação de minuta ≠ concessão de benefício: "taxa de aprovação" mede decisões de revisores sobre minutas.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date, datetime, time

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.domain.estados import ROTULOS, Situacao
from app.rules import catalogo

VERSAO_FORMULAS = "1.0"

FORMULAS = {
    "total_solicitacoes": "COUNT(solicitações no filtro)",
    "recebidas": "COUNT(situação = RECEBIDA)",
    "em_processamento": "COUNT(situação = EM_PROCESSAMENTO)",
    "aguardando_revisao": "COUNT(situação = AGUARDANDO_REVISAO)",
    "com_pendencias": "COUNT(DISTINCT solicitação com ≥1 pendência aberta)",
    "minutas_aprovadas": "COUNT(decisões 'aprovar' de revisores sobre minutas das solicitações do filtro)",
    "minutas_reprovadas": "COUNT(decisões 'reprovar')",
    "correcoes_solicitadas": "COUNT(decisões 'solicitar_correcao')",
    "respondidas": "COUNT(situação = RESPONDIDA)",
    "tempo_medio_processamento_h": "AVG(processamento_concluido_em − criado_em) em horas; exclui registros sem conclusão",
    "taxa_aprovacao": "minutas_aprovadas ÷ (aprovadas + reprovadas + correções solicitadas); nulo se denominador = 0",
    "taxa_pendencias": "com_pendencias ÷ total_solicitacoes; nulo se total = 0",
    "tempo_medio_revisao_h": "AVG(data da decisão − data de criação da minuta) em horas",
    "taxa_evidencia_insuficiente": "minutas com cobertura 'insuficiente' ÷ minutas geradas pelo agente",
    "possiveis_duplicidades": "COUNT(solicitações com possível duplicata sinalizada)",
    "documentos_rejeitados": "COUNT(anexos rejeitados na validação)",
}


@dataclass
class Filtros:
    inicio: date | None = None
    fim: date | None = None
    categoria: str | None = None
    situacao: str | None = None

    def sql(self, alias: str = "s") -> tuple[str, dict]:
        cond, p = ["TRUE"], {}
        if self.inicio:
            cond.append(f"{alias}.criado_em >= :inicio")
            p["inicio"] = datetime.combine(self.inicio, time.min)
        if self.fim:
            cond.append(f"{alias}.criado_em <= :fim")
            p["fim"] = datetime.combine(self.fim, time.max)
        if self.categoria:
            cond.append(f"{alias}.categoria = ANY(:cats)")
            p["cats"] = self.categoria.split(",")
        if self.situacao:
            cond.append(f"{alias}.situacao = ANY(:sits)")
            p["sits"] = self.situacao.split(",")
        return " AND ".join(cond), p

    def to_dict(self) -> dict:
        return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in asdict(self).items()}


def _r(x, n=2):
    return None if x is None else round(float(x), n)


def calcular(db: Session, f: Filtros) -> dict:
    w, p = f.sql()
    base = f"FROM operacional.solicitacoes s WHERE {w}"
    k = db.execute(text(f"""
        SELECT COUNT(*),
          COUNT(*) FILTER (WHERE s.situacao='RECEBIDA'),
          COUNT(*) FILTER (WHERE s.situacao='EM_PROCESSAMENTO'),
          COUNT(*) FILTER (WHERE s.situacao='AGUARDANDO_REVISAO'),
          COUNT(*) FILTER (WHERE s.situacao='RESPONDIDA'),
          AVG(EXTRACT(EPOCH FROM (s.processamento_concluido_em - s.criado_em))/3600.0) FILTER (WHERE s.processamento_concluido_em IS NOT NULL),
          COUNT(*) FILTER (WHERE s.processamento_concluido_em IS NULL),
          COUNT(*) FILTER (WHERE s.possivel_duplicata_de IS NOT NULL),
          COALESCE(MAX(s.atualizado_em)::text, '-')
        {base}"""), p).one()
    total = k[0]
    com_pend = db.scalar(text(f"""SELECT COUNT(DISTINCT s.id) {base}
        AND EXISTS (SELECT 1 FROM operacional.pendencias pe WHERE pe.solicitacao_id=s.id AND pe.situacao='aberta')"""), p) or 0
    dec = db.execute(text(f"""
        SELECT r.decisao, COUNT(*), AVG(EXTRACT(EPOCH FROM (r.criado_em - m.criado_em))/3600.0)
        FROM operacional.revisoes_individuais r JOIN operacional.minutas_individuais m ON m.id=r.minuta_id
        JOIN operacional.solicitacoes s ON s.id=m.solicitacao_id WHERE {w} GROUP BY r.decisao"""), p).all()
    d = {r[0]: (r[1], r[2]) for r in dec}
    apr, rep, cor = d.get("aprovar", (0, None))[0], d.get("reprovar", (0, None))[0], d.get("solicitar_correcao", (0, None))[0]
    tot_dec = apr + rep + cor
    tempo_rev = db.scalar(text(f"""SELECT AVG(EXTRACT(EPOCH FROM (r.criado_em - m.criado_em))/3600.0)
        FROM operacional.revisoes_individuais r JOIN operacional.minutas_individuais m ON m.id=r.minuta_id
        JOIN operacional.solicitacoes s ON s.id=m.solicitacao_id WHERE {w}"""), p)
    mins = db.execute(text(f"""SELECT COUNT(*), COUNT(*) FILTER (WHERE m.cobertura_evidencias='insuficiente')
        FROM operacional.minutas_individuais m JOIN operacional.solicitacoes s ON s.id=m.solicitacao_id
        WHERE m.autoria='agente' AND {w}"""), p).one()
    rejeitados = db.scalar(text(f"""SELECT COUNT(*) FROM operacional.solicitacao_documentos dd
        JOIN operacional.solicitacoes s ON s.id=dd.solicitacao_id WHERE dd.status='rejeitado' AND {w}"""), p) or 0
    indicadores = {
        "total_solicitacoes": total, "recebidas": k[1], "em_processamento": k[2], "aguardando_revisao": k[3],
        "com_pendencias": com_pend, "minutas_aprovadas": apr, "minutas_reprovadas": rep, "correcoes_solicitadas": cor,
        "respondidas": k[4], "tempo_medio_processamento_h": _r(k[5]),
        "taxa_aprovacao": _r(apr / tot_dec, 4) if tot_dec else None,
        "taxa_pendencias": _r(com_pend / total, 4) if total else None,
        "tempo_medio_revisao_h": _r(tempo_rev),
        "taxa_evidencia_insuficiente": _r(mins[1] / mins[0], 4) if mins[0] else None,
        "possiveis_duplicidades": k[7], "documentos_rejeitados": rejeitados,
    }
    nomes = {s["codigo"]: s["nome"] for s in catalogo.servicos()}
    por_servico = db.execute(text(f"SELECT s.categoria, COUNT(*) {base} GROUP BY s.categoria ORDER BY s.categoria"), p).all()
    por_situacao = db.execute(text(f"SELECT s.situacao, COUNT(*) {base} GROUP BY s.situacao ORDER BY COUNT(*) DESC"), p).all()
    pend = db.execute(text(f"""SELECT pe.tipo, pe.descricao, COUNT(*) FILTER (WHERE pe.situacao='aberta'), COUNT(*)
        FROM operacional.pendencias pe JOIN operacional.solicitacoes s ON s.id=pe.solicitacao_id WHERE {w}
        GROUP BY pe.tipo, pe.descricao ORDER BY 3 DESC, 4 DESC LIMIT 20"""), p).all()
    apr_serv = db.execute(text(f"""SELECT s.categoria,
          COUNT(*) FILTER (WHERE r.decisao='aprovar'), COUNT(*) FILTER (WHERE r.decisao='reprovar'),
          COUNT(*) FILTER (WHERE r.decisao='solicitar_correcao')
        FROM operacional.revisoes_individuais r JOIN operacional.minutas_individuais m ON m.id=r.minuta_id
        JOIN operacional.solicitacoes s ON s.id=m.solicitacao_id WHERE {w} GROUP BY s.categoria ORDER BY s.categoria"""), p).all()
    tempos = db.execute(text(f"""SELECT s.categoria, COUNT(*) FILTER (WHERE s.processamento_concluido_em IS NOT NULL),
          AVG(EXTRACT(EPOCH FROM (s.processamento_concluido_em - s.criado_em))/3600.0),
          MIN(EXTRACT(EPOCH FROM (s.processamento_concluido_em - s.criado_em))/3600.0),
          MAX(EXTRACT(EPOCH FROM (s.processamento_concluido_em - s.criado_em))/3600.0),
          AVG(EXTRACT(EPOCH FROM (s.respondida_em - s.criado_em))/3600.0)
        {base} GROUP BY s.categoria ORDER BY s.categoria"""), p).all()
    evolucao = db.execute(text(f"""SELECT date_trunc('day', s.criado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, COUNT(*),
          COUNT(*) FILTER (WHERE s.situacao='RESPONDIDA') {base} GROUP BY dia ORDER BY dia"""), p).all()
    tabelas = {
        "por_servico": [{"codigo": c, "servico": nomes.get(c, c), "quantidade": n, "percentual": _r(n / total * 100, 1) if total else None}
                        for c, n in por_servico],
        "por_situacao": [{"situacao": sct, "rotulo": ROTULOS.get(Situacao(sct), sct), "quantidade": n,
                          "percentual": _r(n / total * 100, 1) if total else None} for sct, n in por_situacao],
        "pendencias_documentais": [{"tipo": t, "descricao": ds, "abertas": a, "total": tt} for t, ds, a, tt in pend],
        "aprovacoes_reprovacoes": [{"codigo": c, "servico": nomes.get(c, c), "aprovadas": a, "reprovadas": r,
                                    "correcoes": cc, "taxa_aprovacao": _r(a / (a + r + cc), 4) if (a + r + cc) else None}
                                   for c, a, r, cc in apr_serv],
        "tempos_por_categoria": [{"codigo": c, "servico": nomes.get(c, c), "concluidas": n, "media_h": _r(m), "min_h": _r(mi),
                                  "max_h": _r(ma), "media_ate_resposta_h": _r(rr)} for c, n, m, mi, ma, rr in tempos],
    }
    series = {
        "evolucao_temporal": [{"data": dia.isoformat(), "recebidas": n, "respondidas": rr} for dia, n, rr in evolucao],
        "distribuicao_servico": [{"codigo": x["codigo"], "nome": x["servico"], "valor": x["quantidade"]} for x in tabelas["por_servico"]],
        "distribuicao_situacao": [{"situacao": x["situacao"], "nome": x["rotulo"], "valor": x["quantidade"]} for x in tabelas["por_situacao"]],
        "aprovacoes_reprovacoes": [{"codigo": x["codigo"], "aprovadas": x["aprovadas"], "reprovadas": x["reprovadas"],
                                    "correcoes": x["correcoes"]} for x in tabelas["aprovacoes_reprovacoes"]],
        "tempo_medio_servico": [{"codigo": x["codigo"], "nome": x["servico"], "media_h": x["media_h"]} for x in tabelas["tempos_por_categoria"]],
    }
    return {
        "filtros": f.to_dict(), "indicadores": indicadores, "tabelas": tabelas, "series": series,
        "metadados": {"versao_formulas": VERSAO_FORMULAS, "formulas": FORMULAS, "versao_dados": f"{total}:{k[8]}",
                      "registros_sem_conclusao_excluidos_do_tempo": k[6], "calculado_em": datetime.now().astimezone().isoformat(),
                      "observacao": "Aprovação de minuta pelo revisor não equivale à concessão de benefício."},
    }


def hash_dados(dados: dict) -> str:
    base = {k: v for k, v in dados.items() if k != "metadados"}
    return hashlib.sha256(json.dumps(base, sort_keys=True, default=str).encode()).hexdigest()
