"""Recuperação híbrida: similaridade vetorial (pgvector/HNSW) + busca textual (tsvector 'portuguese'),
combinadas por Reciprocal Rank Fusion. Filtros de autorização/vigência são aplicados no SQL —
documentos excluídos, desautorizados, inativos, com dados pessoais ou não vigentes nunca retornam.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ai import embeddings
from app.ai.embeddings import _radical, _tokens
from app.core.config import get_settings

K_RRF = 60
VIGENCIAS_ATUAIS = ("vigente", "indeterminada")
VIGENCIAS_HISTORICAS = ("vigente", "indeterminada", "revogado", "substituido", "historico")


@dataclass
class Evidencia:
    chunk_id: str
    documento_id: str
    identificador: str
    titulo: str
    url: str | None
    pagina: int | None
    trecho: str
    situacao_vigencia: str
    tipo_documental: str
    servicos: list[str]
    pontuacao: float
    rank_vetorial: int | None
    rank_textual: int | None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ResultadoBusca:
    consulta: str
    evidencias: list[Evidencia]
    suficiente: bool
    cobertura_termos: float
    motivo: str | None
    modo: str
    modelo_embeddings: str

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


_FILTRO = """
  d.ativo AND d.status_autorizacao = 'autorizado' AND NOT d.contem_dados_pessoais
  AND v.atual AND NOT c.suspeito_injecao AND d.situacao_vigencia = ANY(:vigencias)
"""


def _tsquery(consulta: str) -> str | None:
    termos = sorted({re.sub(r"[^a-z0-9]", "", t) for t in _tokens(consulta)} - {""})
    termos = [t for t in termos if len(t) >= 3][:24]
    return " | ".join(f"{t}:*" for t in termos) if termos else None


def buscar(db: Session, consulta: str, servico: str | None = None, k: int | None = None,
           historico: bool = False) -> ResultadoBusca:
    s = get_settings()
    k = k or s.rag_top_k
    modelo = embeddings.nome_modelo()
    vigencias = list(VIGENCIAS_HISTORICAS if historico else VIGENCIAS_ATUAIS)
    vetor = embeddings.gerar([consulta])[0]
    db.execute(text("SET LOCAL hnsw.ef_search = 200"))
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    vet_rows = db.execute(text(f"""
        SELECT c.id FROM acervo.embeddings e
        JOIN acervo.chunks_documentos c ON c.id = e.chunk_id
        JOIN acervo.versoes_documentos v ON v.id = c.versao_id
        JOIN acervo.documentos_acervo d ON d.id = c.documento_id
        WHERE e.modelo = :modelo AND {_FILTRO}
        ORDER BY e.vetor <=> CAST(:vetor AS vector) LIMIT 40"""),
        {"modelo": modelo, "vetor": str(vetor), "vigencias": vigencias}).all()
    rank_v = {r[0]: i + 1 for i, r in enumerate(vet_rows)}
    rank_t: dict = {}
    q = _tsquery(consulta)
    if q:
        txt_rows = db.execute(text(f"""
            SELECT c.id FROM acervo.chunks_documentos c
            JOIN acervo.versoes_documentos v ON v.id = c.versao_id
            JOIN acervo.documentos_acervo d ON d.id = c.documento_id
            WHERE c.tsv @@ to_tsquery('portuguese', :q) AND {_FILTRO}
            ORDER BY ts_rank_cd(c.tsv, to_tsquery('portuguese', :q)) DESC LIMIT 40"""),
            {"q": q, "vigencias": vigencias}).all()
        rank_t = {r[0]: i + 1 for i, r in enumerate(txt_rows)}
    ids = set(rank_v) | set(rank_t)
    if not ids:
        return ResultadoBusca(consulta, [], False, 0.0, "Nenhum trecho autorizado encontrado.", "historico" if historico else "atual", modelo)
    det = db.execute(text("""
        SELECT c.id, c.documento_id, d.identificador, d.titulo, d.url, c.pagina, c.texto, d.situacao_vigencia,
               d.tipo_documental, d.servicos_relacionados
        FROM acervo.chunks_documentos c JOIN acervo.documentos_acervo d ON d.id = c.documento_id
        WHERE c.id = ANY(:ids)"""), {"ids": list(ids)}).all()
    evs = []
    for r in det:
        rv, rt = rank_v.get(r[0]), rank_t.get(r[0])
        score = (1 / (K_RRF + rv) if rv else 0) + (1 / (K_RRF + rt) if rt else 0)
        if servico and servico in (r[9] or []):
            score *= 1.25  # reforço para documentos vinculados ao serviço (metadado curado)
        evs.append(Evidencia(str(r[0]), str(r[1]), r[2], r[3], r[4], r[5], r[6], r[7], r[8], list(r[9] or []),
                             round(score, 5), rv, rt))
    evs.sort(key=lambda e: -e.pontuacao)
    # diversidade: no máximo 2 trechos por documento
    por_doc: dict[str, int] = {}
    selecionadas = []
    for e in evs:
        if por_doc.get(e.documento_id, 0) < 2:
            selecionadas.append(e)
            por_doc[e.documento_id] = por_doc.get(e.documento_id, 0) + 1
        if len(selecionadas) >= k:
            break
    cobertura = cobertura_termos(consulta, [e.trecho for e in selecionadas[:5]])
    suficiente, motivo = True, None
    if selecionadas[0].pontuacao < s.rag_score_minimo:
        suficiente, motivo = False, "Pontuação de recuperação abaixo do mínimo configurado."
    elif cobertura < 0.2:
        # Piso léxico (sobreposição de termos) mantido BAIXO de propósito: a busca semântica recupera
        # trechos relevantes que usam sinônimos/paráfrases (pouca sobreposição literal). A suficiência
        # real é reavaliada pelo LLM (evidencia_suficiente) e pela pontuação de recuperação acima.
        suficiente, motivo = False, f"Os trechos recuperados cobrem apenas {cobertura:.0%} dos termos da pergunta."
    return ResultadoBusca(consulta, selecionadas, suficiente, round(cobertura, 3), motivo,
                          "historico" if historico else "atual", modelo)


def cobertura_termos(consulta: str, trechos: list[str]) -> float:
    """Fração dos termos de conteúdo da pergunta presentes nos trechos (métrica determinística, não é 'confiança')."""
    termos = {_radical(t) for t in _tokens(consulta) if len(t) >= 4}
    if not termos:
        return 0.0
    corpo = {_radical(t) for t in _tokens(" ".join(trechos))}
    return len(termos & corpo) / len(termos)
