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
from app.services.metricas_chat import medir

K_RRF = 60
VIGENCIAS_ATUAIS = ("vigente", "indeterminada")
VIGENCIAS_HISTORICAS = ("vigente", "indeterminada", "revogado", "substituido", "historico")
MARCADORES_TEMPO = {"agora", "amanha", "hoje", "ontem"}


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


@medir("busca_rag")
def buscar(db: Session, consulta: str, servico: str | None = None, k: int | None = None,
           historico: bool = False, *, restringir_servico: bool = False,
           fontes_prioritarias: tuple[str, ...] = (),
           recorte_fonte: tuple[str, tuple[int, ...]] | None = None,
           urls_fontes: tuple[str, ...] = ()) -> ResultadoBusca:
    s = get_settings()
    k = k or s.rag_top_k
    modelo = embeddings.nome_modelo()
    modo = "historico" if historico else "atual"
    if restringir_servico and servico is None:
        return ResultadoBusca(consulta, [], False, 0.0, "Serviço de referência ausente ou inválido.", modo, modelo)

    vigencias = list(VIGENCIAS_HISTORICAS if historico else VIGENCIAS_ATUAIS)
    filtro = _FILTRO
    filtros: dict[str, object] = {"vigencias": vigencias}
    if restringir_servico:
        filtro += " AND :servico = ANY(d.servicos_relacionados)"
        filtros["servico"] = servico
    recortes = []
    if recorte_fonte:
        fonte, paginas = recorte_fonte
        recortes.append("(d.identificador = :fonte AND c.pagina = ANY(:paginas))")
        filtros.update(fonte=fonte, paginas=list(paginas))
    if urls_fontes:
        recortes.append("d.url = ANY(:urls)")
        filtros["urls"] = list(urls_fontes)
    if recortes:
        filtro += " AND (" + " OR ".join(recortes) + ")"
    vetor = embeddings.gerar([consulta], consulta=True)[0]
    db.execute(text("SET LOCAL hnsw.ef_search = 200"))
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    vet_rows = db.execute(text(f"""
        SELECT c.id FROM acervo.embeddings e
        JOIN acervo.chunks_documentos c ON c.id = e.chunk_id
        JOIN acervo.versoes_documentos v ON v.id = c.versao_id
        JOIN acervo.documentos_acervo d ON d.id = c.documento_id
        WHERE e.modelo = :modelo AND {filtro}
        ORDER BY e.vetor <=> CAST(:vetor AS vector) LIMIT 40"""),
        {**filtros, "modelo": modelo, "vetor": str(vetor)}).all()
    rank_v = {r[0]: i + 1 for i, r in enumerate(vet_rows)}
    rank_t: dict = {}
    q = _tsquery(consulta)
    if q:
        txt_rows = db.execute(text(f"""
            SELECT c.id FROM acervo.chunks_documentos c
            JOIN acervo.versoes_documentos v ON v.id = c.versao_id
            JOIN acervo.documentos_acervo d ON d.id = c.documento_id
            WHERE c.tsv @@ to_tsquery('portuguese', :q) AND {filtro}
            ORDER BY ts_rank_cd(c.tsv, to_tsquery('portuguese', :q)) DESC LIMIT 40"""),
            {**filtros, "q": q}).all()
        rank_t = {r[0]: i + 1 for i, r in enumerate(txt_rows)}
    ids = set(rank_v) | set(rank_t)
    if not ids:
        return ResultadoBusca(consulta, [], False, 0.0, "Nenhum trecho autorizado encontrado.", modo, modelo)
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
        if r[2] in fontes_prioritarias:
            score *= 1.35
        evs.append(Evidencia(str(r[0]), str(r[1]), r[2], r[3], r[4], r[5], r[6], r[7], r[8], list(r[9] or []),
                             round(score, 5), rv, rt))
    evs.sort(key=lambda e: -e.pontuacao)
    # Quando a pergunta mira páginas específicas de uma fonte, preserve a diversidade entre elas.
    por_grupo: dict[tuple[str, int | None], int] = {}
    selecionadas = []
    for e in evs:
        grupo = (e.documento_id, e.pagina if recorte_fonte else None)
        if por_grupo.get(grupo, 0) < 2:
            selecionadas.append(e)
            por_grupo[grupo] = por_grupo.get(grupo, 0) + 1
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
    return ResultadoBusca(consulta, selecionadas, suficiente, round(cobertura, 3), motivo, modo, modelo)


def cobertura_termos(consulta: str, trechos: list[str]) -> float:
    """Fração dos termos de conteúdo da pergunta presentes nos trechos (métrica determinística, não é 'confiança')."""
    termos = {_radical(t) for t in _tokens(consulta) if len(t) >= 4 and t not in MARCADORES_TEMPO}
    if not termos:
        return 0.0
    corpo = {_radical(t) for t in _tokens(" ".join(trechos))}
    return len(termos & corpo) / len(termos)
