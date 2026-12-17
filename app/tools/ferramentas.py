"""As 14 ferramentas do TchapIA Orchestrator, com contratos Pydantic de entrada e saída.

Papéis: 'orquestrador' (processamento de solicitações), 'chat' (atendimento ao cidadão, sempre
em nome do usuário autenticado) e 'gerencial' (indicadores e relatórios).
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import NaoEncontrado
from app.domain.estados import ROTULOS, Situacao
from app.models.operacional import HistoricoSolicitacao, Pendencia, Solicitacao
from app.rag import recuperacao
from app.repositories import solicitacoes as repo
from app.rules import catalogo
from app.rules.aposentadoria import EntradaSimulacao, simular
from app.services import processamento
from app.tools.registry import REGISTRO, ContextoFerramenta, Ferramenta

ORQ, CHAT, GER = "orquestrador", "chat", "gerencial"


def _sol(ctx: ContextoFerramenta, solicitacao_id: uuid.UUID) -> Solicitacao:
    return repo.obter(ctx.db, ctx.ator, solicitacao_id)


# 1 ---------------------------------------------------------------------------------------------
class ClassificarIn(BaseModel):
    texto: str = Field(min_length=3, max_length=5000)
    servico_informado: str | None = None


class ClassificarOut(BaseModel):
    servico_sugerido: str | None
    ranking: list[tuple[str, int]]
    consistente_com_informado: bool | None
    metodo: str = "palavras_chave_catalogo"


def classificar_solicitacao(ctx: ContextoFerramenta, e: ClassificarIn) -> ClassificarOut:
    melhor, ranking = catalogo.classificar_servico(e.texto)
    consistente = None if not (e.servico_informado and melhor) else (e.servico_informado in [c for c, _ in ranking[:2]])
    return ClassificarOut(servico_sugerido=melhor, ranking=ranking[:5], consistente_com_informado=consistente)


# 2 e 3 -----------------------------------------------------------------------------------------
class DocumentoIn(BaseModel):
    documento_id: uuid.UUID


class DocumentoOut(BaseModel):
    documento_id: str
    status: str
    metodo: str | None = None
    trechos: int | None = None
    tipo_documental: str | None = None
    avisos: list[str] = Field(default_factory=list)
    erro: str | None = None
    reaproveitado: bool = False
    suspeita_injecao: bool = False


def extrair_documento(ctx: ContextoFerramenta, e: DocumentoIn) -> DocumentoOut:
    return DocumentoOut(**processamento.extrair_documento(ctx.db, e.documento_id))


def transcrever_audio(ctx: ContextoFerramenta, e: DocumentoIn) -> DocumentoOut:
    from app.models.operacional import SolicitacaoDocumento

    doc = ctx.db.get(SolicitacaoDocumento, e.documento_id)
    if doc is None or doc.formato != "audio":
        raise ValueError("transcrever_audio aceita apenas documentos de áudio.")
    return DocumentoOut(**processamento.extrair_documento(ctx.db, e.documento_id))


# 4 ---------------------------------------------------------------------------------------------
class SolicitacaoIn(BaseModel):
    solicitacao_id: uuid.UUID


class ValidarOut(BaseModel):
    dados: dict
    verificacoes: list[dict]
    nao_conformes: int


def validar_dados(ctx: ContextoFerramenta, e: SolicitacaoIn) -> ValidarOut:
    return ValidarOut(**processamento.validar_dados(ctx.db, _sol(ctx, e.solicitacao_id), ctx.execucao_id))


# 5 ---------------------------------------------------------------------------------------------
class DuplicidadeOut(BaseModel):
    documentos_repetidos: list[dict]
    solicitacoes_abertas_mesmo_servico: list[str]


def verificar_duplicidade(ctx: ContextoFerramenta, e: SolicitacaoIn) -> DuplicidadeOut:
    return DuplicidadeOut(**processamento.verificar_duplicidade(ctx.db, _sol(ctx, e.solicitacao_id)))


# 6 ---------------------------------------------------------------------------------------------
class PendenciasOut(BaseModel):
    abertas: list[dict]
    bloqueantes: int
    documentos_orgao_origem: list[str]


def identificar_pendencias(ctx: ContextoFerramenta, e: SolicitacaoIn) -> PendenciasOut:
    return PendenciasOut(**processamento.identificar_pendencias(ctx.db, _sol(ctx, e.solicitacao_id)))


# 7 ---------------------------------------------------------------------------------------------
class BuscarIn(BaseModel):
    consulta: str = Field(min_length=3, max_length=1000)
    servico: str | None = Field(default=None, pattern=r"^MTP(0[1-9]|10)$")
    historico: bool = False
    k: int = Field(default=6, ge=1, le=12)


class EvidenciaOut(BaseModel):
    documento_id: str
    identificador: str
    titulo: str
    url: str | None
    pagina: int | None
    trecho: str
    situacao_vigencia: str
    pontuacao: float


class BuscarOut(BaseModel):
    evidencias: list[EvidenciaOut]
    suficiente: bool
    cobertura_termos: float
    motivo: str | None
    modelo_embeddings: str


def buscar_acervo(ctx: ContextoFerramenta, e: BuscarIn) -> BuscarOut:
    r = recuperacao.buscar(ctx.db, e.consulta, e.servico, e.k, e.historico)
    evs = [EvidenciaOut(documento_id=x.documento_id, identificador=x.identificador, titulo=x.titulo, url=x.url, pagina=x.pagina,
                        trecho=x.trecho, situacao_vigencia=x.situacao_vigencia, pontuacao=x.pontuacao) for x in r.evidencias]
    ctx.fontes += [{"identificador": x.identificador, "pagina": x.pagina} for x in r.evidencias]
    return BuscarOut(evidencias=evs, suficiente=r.suficiente, cobertura_termos=r.cobertura_termos, motivo=r.motivo,
                     modelo_embeddings=r.modelo_embeddings)


# 8 ---------------------------------------------------------------------------------------------
class ProtocoloIn(BaseModel):
    protocolo: str = Field(pattern=r"^MTP-\d{4}-\d{6}$")


class ProtocoloOut(BaseModel):
    protocolo: str
    servico: str
    situacao: str
    situacao_rotulo: str
    registrada_em: str
    ultimas_etapas: list[dict]
    pendencias_abertas: list[str]
    resposta_disponivel: bool


def consultar_protocolo(ctx: ContextoFerramenta, e: ProtocoloIn) -> ProtocoloOut:
    """Autorização por objeto: usa o escopo do ator autenticado — o modelo nunca escolhe o usuário."""
    sol = repo.obter_por_protocolo(ctx.db, ctx.ator, e.protocolo)
    hist = ctx.db.scalars(select(HistoricoSolicitacao).where(HistoricoSolicitacao.solicitacao_id == sol.id,
                                                             HistoricoSolicitacao.visivel_cidadao)
                          .order_by(HistoricoSolicitacao.criado_em.desc()).limit(5)).all()
    pend = ctx.db.scalars(select(Pendencia.descricao).where(Pendencia.solicitacao_id == sol.id, Pendencia.situacao == "aberta",
                                                            Pendencia.visivel_cidadao)).all()
    return ProtocoloOut(protocolo=sol.protocolo, servico=sol.servico.nome, situacao=sol.situacao,
                        situacao_rotulo=ROTULOS[Situacao(sol.situacao)], registrada_em=sol.criado_em.date().isoformat(),
                        ultimas_etapas=[{"data": h.criado_em.isoformat(timespec="minutes"), "descricao": h.descricao} for h in hist],
                        pendencias_abertas=list(pend), resposta_disponivel=sol.situacao == Situacao.RESPONDIDA.value)


# 9 ---------------------------------------------------------------------------------------------
class RegrasIn(BaseModel):
    servico: str = Field(pattern=r"^MTP(0[1-9]|10)$")
    dados: dict = Field(default_factory=dict)


class RegrasOut(BaseModel):
    servico: str
    nome: str
    disponibilidade: str
    documentos_exigidos: list[dict]
    campos: list[dict]
    regras: list[dict]
    fontes: list[dict]
    limitacoes: str | None


def consultar_regras(ctx: ContextoFerramenta, e: RegrasIn) -> RegrasOut:
    s = catalogo.servico(e.servico)
    if not s:
        raise NaoEncontrado("Serviço não encontrado.")
    docs = [{**d, "rotulo": catalogo.rotulo_tipo(d["tipo"])} for d in catalogo.documentos_exigidos(e.servico, e.dados)]
    return RegrasOut(servico=s["codigo"], nome=s["nome"], disponibilidade=s["disponibilidade"], documentos_exigidos=docs,
                     campos=s["campos"], regras=s["regras"], fontes=s["fontes"], limitacoes=s.get("limitacoes"))


# 10 --------------------------------------------------------------------------------------------
class SimularOut(BaseModel):
    resultado: dict


def simular_previdencia(ctx: ContextoFerramenta, e: EntradaSimulacao) -> SimularOut:
    return SimularOut(resultado=simular(e).to_dict())


# 11 --------------------------------------------------------------------------------------------
class IndicadoresIn(BaseModel):
    inicio: date | None = None
    fim: date | None = None
    categoria: str | None = None
    situacao: str | None = None


class IndicadoresOut(BaseModel):
    dados: dict


def calcular_indicadores(ctx: ContextoFerramenta, e: IndicadoresIn) -> IndicadoresOut:
    from app.services import dashboard

    return IndicadoresOut(dados=dashboard.calcular(ctx.db, dashboard.Filtros(**e.model_dump())))


# 12 --------------------------------------------------------------------------------------------
class MinutaIn(BaseModel):
    solicitacao_id: uuid.UUID
    simulacao: dict | None = None
    analises: list[dict] = Field(default_factory=list, max_length=5)


class MinutaOut(BaseModel):
    minuta_id: str
    versao: int
    resultado_proposto: str | None = None
    cobertura: str | None = None
    fontes: int | None = None
    modo_geracao: str | None = None
    modelo: str | None = None
    tokens_entrada: int = 0
    tokens_saida: int = 0
    custo_estimado_usd: float = 0.0
    reaproveitada: bool = False


def gerar_minuta_individual(ctx: ContextoFerramenta, e: MinutaIn) -> MinutaOut:
    r = MinutaOut(**processamento.gerar_minuta(ctx.db, _sol(ctx, e.solicitacao_id), ctx.execucao_id,
                                            simulacao=e.simulacao, analises=e.analises))
    ctx.tokens_entrada += r.tokens_entrada
    ctx.tokens_saida += r.tokens_saida
    ctx.custo_usd += r.custo_estimado_usd
    return r


# 13 --------------------------------------------------------------------------------------------
class MinutaGerencialIn(BaseModel):
    snapshot_id: uuid.UUID


class MinutaGerencialOut(BaseModel):
    texto: str
    indicadores_utilizados: list[str]
    limitacoes: str
    modelo: str


def gerar_minuta_gerencial(ctx: ContextoFerramenta, e: MinutaGerencialIn) -> MinutaGerencialOut:
    from app.services import relatorios

    return MinutaGerencialOut(**relatorios.redigir(ctx.db, e.snapshot_id, ctx))


# 14 --------------------------------------------------------------------------------------------
class EncaminharIn(BaseModel):
    solicitacao_id: uuid.UUID
    destino: Literal["revisao", "complementacao"]
    motivo: str = Field(min_length=3, max_length=500)


class EncaminharOut(BaseModel):
    situacao: str


def encaminhar_revisao(ctx: ContextoFerramenta, e: EncaminharIn) -> EncaminharOut:
    """Única forma de o agente mudar estado: para revisão humana ou aguardando complementação. Nunca aprova."""
    from app.services import solicitacoes as svc
    from app.services.notificacoes import notificar, notificar_perfil

    sol = _sol(ctx, e.solicitacao_id)
    if e.destino == "revisao":
        svc.transitar(ctx.db, sol, Situacao.AGUARDANDO_REVISAO, "encaminhada_revisao",
                      "Análise preliminar concluída. Aguardando revisão por servidor responsável.", ctx.ator, detalhes={"motivo": e.motivo})
        notificar_perfil(ctx.db, "GESTOR", "Nova minuta para revisão", f"Protocolo {sol.protocolo} aguarda revisão humana.",
                         f"/painel/solicitacoes/{sol.id}")
    else:
        svc.transitar(ctx.db, sol, Situacao.AGUARDANDO_COMPLEMENTACAO, "pendencias_identificadas",
                      "Identificamos pendências. Consulte a lista e envie a complementação.", ctx.ator, detalhes={"motivo": e.motivo})
        notificar(ctx.db, sol.solicitante_id, "Sua solicitação precisa de complementação",
                  f"O protocolo {sol.protocolo} possui pendências. Envie as informações solicitadas.", f"/solicitacoes/{sol.id}")
    return EncaminharOut(situacao=sol.situacao)


_DEFS = [
    ("classificar_solicitacao", "Classifica o texto do cidadão em um serviço do catálogo (MTP01–MTP05).", ClassificarIn, ClassificarOut, {ORQ, CHAT}, classificar_solicitacao),
    ("extrair_documento", "Extrai texto/tabelas/campos de um anexo (PDF, OCR, DOCX, JSON, CSV, XLSX).", DocumentoIn, DocumentoOut, {ORQ}, extrair_documento),
    ("transcrever_audio", "Transcreve um anexo de áudio com o provedor configurado.", DocumentoIn, DocumentoOut, {ORQ}, transcrever_audio),
    ("validar_dados", "Valida campos da solicitação e regras de conteúdo documental; persiste verificações.", SolicitacaoIn, ValidarOut, {ORQ}, validar_dados),
    ("verificar_duplicidade", "Detecta documentos repetidos e solicitações abertas do mesmo serviço.", SolicitacaoIn, DuplicidadeOut, {ORQ}, verificar_duplicidade),
    ("identificar_pendencias", "Reconcilia pendências documentais e de dados (idempotente).", SolicitacaoIn, PendenciasOut, {ORQ}, identificar_pendencias),
    ("buscar_acervo", "Recupera trechos autorizados e vigentes do acervo institucional (RAG híbrido).", BuscarIn, BuscarOut, {ORQ, CHAT, GER}, buscar_acervo),
    ("consultar_protocolo", "Consulta situação de um protocolo do próprio usuário autenticado.", ProtocoloIn, ProtocoloOut, {CHAT}, consultar_protocolo),
    ("consultar_regras", "Retorna documentos exigidos, campos, regras e fontes de um serviço.", RegrasIn, RegrasOut, {ORQ, CHAT}, consultar_regras),
    ("simular_previdencia", "Executa o motor determinístico de simulação (Cartilha fev/2026).", EntradaSimulacao, SimularOut, {ORQ, CHAT}, simular_previdencia),
    ("calcular_indicadores", "Calcula indicadores agregados do dashboard por SQL.", IndicadoresIn, IndicadoresOut, {GER}, calcular_indicadores),
    ("gerar_minuta_individual", "Monta o dicionário RF10 e a minuta individual para revisão humana.", MinutaIn, MinutaOut, {ORQ}, gerar_minuta_individual),
    ("gerar_minuta_gerencial", "Redige a minuta gerencial a partir de um snapshot congelado.", MinutaGerencialIn, MinutaGerencialOut, {GER}, gerar_minuta_gerencial),
    ("encaminhar_revisao", "Encaminha para revisão humana ou para complementação. Não aprova.", EncaminharIn, EncaminharOut, {ORQ}, encaminhar_revisao),
]

for _n, _d, _i, _o, _p, _fn in _DEFS:
    REGISTRO.registrar(Ferramenta(_n, _d, _i, _o, frozenset(_p), _fn))
