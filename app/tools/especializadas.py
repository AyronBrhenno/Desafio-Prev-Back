"""Cinco ferramentas de domínio, com contratos independentes e validação determinística."""
from __future__ import annotations

import re
import uuid
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.agents.planejamento import CodigoMTP
from app.core.errors import ErroAplicacao
from app.models.acervo import ChunkDocumento, VersaoDocumento
from app.models.inteligencia import JobWorkflow
from app.models.operacional import DadoExtraido, SolicitacaoDocumento
from app.processors.normalizacao import normalizar_valor, validar_campo
from app.rag import recuperacao
from app.repositories import solicitacoes as repo
from app.rules import catalogo
from app.rules.aposentadoria import EntradaSimulacao, simular
from app.security import injecao
from app.services.processamento import consolidar_dados, entrada_simulacao
from app.tools.registry import ContextoFerramenta, Ferramenta, Registro


class EntradaMTP(BaseModel):
    model_config = ConfigDict(extra="forbid")
    solicitacao_id: uuid.UUID
    consulta: str = Field(default="", max_length=5000)
    protocolo: str | None = Field(default=None, pattern=r"^MTP-\d{4}-\d{6}$")
    dependencias: list[uuid.UUID] = Field(default_factory=list, max_length=4)


class FonteMTP(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documento_id: str
    identificador: str
    titulo: str
    pagina: int | None
    versao: int
    versao_id: str
    hash: str
    url: str | None


class ContradicaoMTP(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codigo: str = Field(max_length=80)
    campo: str | None = Field(default=None, max_length=80)
    descricao: str = Field(max_length=300)


class DependenciaMTP(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ferramenta: CodigoMTP
    estado: Literal["analise_preliminar", "complementacao", "consulta"]
    job_id: uuid.UUID


class SaidaMTP(BaseModel):
    model_config = ConfigDict(extra="forbid")
    servico: CodigoMTP
    estado: Literal["analise_preliminar", "complementacao", "consulta"]
    resumo: str
    pendencias: list[str] = Field(default_factory=list)
    fontes: list[FonteMTP] = Field(default_factory=list)
    calculo: dict | None = None
    protocolo: dict | None = None
    revisao_humana_obrigatoria: Literal[True] = True
    contradicoes: list[ContradicaoMTP] = Field(default_factory=list)
    dependencias: list[DependenciaMTP] = Field(default_factory=list)
    interrompida: bool = False
    suspeita_injecao: bool = False

    @model_validator(mode="after")
    def coerencia_saida(self):
        if self.calculo is not None and (self.servico != "MTP02" or self.interrompida):
            raise ValueError("Cálculo somente para MTP02 sem interrupção de segurança.")
        if self.protocolo is not None and self.servico != "MTP05":
            raise ValueError("Consulta de protocolo somente para MTP05.")
        if (self.contradicoes or self.interrompida or self.suspeita_injecao) and self.estado != "complementacao":
            raise ValueError("Resultado inseguro ou contraditório requer complementação e revisão.")
        return self


def _comparavel(campo: dict, valor) -> str:
    if campo["tipo"] == "numero":
        try:
            numero = Decimal(str(valor).replace(",", "."))
            return "0" if numero.is_zero() else str(numero.normalize())
        except InvalidOperation:
            return str(valor).strip().casefold()
    if campo["tipo"] == "booleano":
        return {"true": "true", "sim": "true", "1": "true", "false": "false", "não": "false",
                "nao": "false", "0": "false"}.get(str(valor).strip().casefold(), str(valor).strip().casefold())
    return normalizar_valor(campo["nome"], str(valor)).strip().casefold()


def detectar_contradicoes(campos: list[dict], valores: dict, extraidos: list) -> list[ContradicaoMTP]:
    """Compara fontes sem expor os valores conflitantes no resultado operacional.

    Uma correção humana explícita resolve a divergência anterior daquele campo; duas
    correções diferentes continuam sendo uma divergência e exigem nova conferência.
    """
    contradicoes = []
    for campo in campos:
        registros = [d for d in extraidos if d.campo == campo["nome"] and (d.valor_normalizado or d.valor) not in (None, "")]
        corrigidos = [d for d in registros if d.corrigido_por_id]
        fontes = corrigidos or registros
        encontrados = {_comparavel(campo, d.valor_normalizado or d.valor) for d in fontes}
        if not corrigidos and valores.get(campo["nome"]) not in (None, ""):
            encontrados.add(_comparavel(campo, valores[campo["nome"]]))
        if len(encontrados) > 1:
            contradicoes.append(ContradicaoMTP(codigo="FONTES_DIVERGENTES", campo=campo["nome"],
                descricao=f"Valores divergentes para {campo['rotulo']} nas informações e documentos; solicite conferência do gestor."))
    return contradicoes


def _coerencia_tempos(valores: dict) -> list[ContradicaoMTP]:
    conflitos = []
    regras = [("tempo_cargo_anos", "tempo_servico_publico_anos", "CARGO_SUPERIOR_SERVICO_PUBLICO",
               "O tempo no cargo não pode exceder o tempo no serviço público."),
              ("tempo_servico_publico_anos", "tempo_contribuicao_anos", "SERVICO_PUBLICO_SUPERIOR_CONTRIBUICAO",
               "O tempo no serviço público não pode exceder o tempo total de contribuição.")]
    for menor, maior, codigo, descricao in regras:
        try:
            if valores.get(menor) is not None and valores.get(maior) is not None and (
                Decimal(str(valores[menor]).replace(",", ".")) > Decimal(str(valores[maior]).replace(",", ".")) + Decimal("0.01")
            ):
                conflitos.append(ContradicaoMTP(codigo=codigo, campo=menor, descricao=descricao))
        except InvalidOperation:
            continue  # a validação de tipos já gera a pendência correspondente
    return conflitos


def _dependencias(ctx: ContextoFerramenta, entrada: EntradaMTP) -> list[DependenciaMTP]:
    saidas = []
    for ident in entrada.dependencias:
        job = ctx.db.get(JobWorkflow, ident)
        if (job is None or job.usuario_id != ctx.ator.usuario_id or job.solicitacao_id != entrada.solicitacao_id
                or job.situacao != "concluida"):
            raise ErroAplicacao("Resultado anterior ausente ou fora do escopo da solicitação.")
        resultado = SaidaMTP.model_validate(job.resultado)
        if resultado.servico != job.ferramenta:
            raise ErroAplicacao("Resultado anterior não corresponde à ferramenta autorizada.")
        saidas.append(DependenciaMTP(ferramenta=resultado.servico, estado=resultado.estado, job_id=job.id))
    return saidas


def analisar(codigo: str, ctx: ContextoFerramenta, entrada: EntradaMTP) -> SaidaMTP:
    sol = repo.obter(ctx.db, ctx.ator, entrada.solicitacao_id)
    if codigo == "MTP05":
        from app.tools.ferramentas import ProtocoloIn, consultar_protocolo
        m = re.search(r"MTP-\d{4}-\d{6}", entrada.consulta, re.IGNORECASE)
        protocolo = entrada.protocolo or (m.group().upper() if m else sol.protocolo)
        p = consultar_protocolo(ctx, ProtocoloIn(protocolo=protocolo))
        return SaidaMTP(servico="MTP05", estado="consulta", resumo="Andamento consultado no escopo do usuário.",
                        protocolo=p.model_dump(mode="json"))
    cfg = catalogo.servico(codigo)
    if cfg is None:
        raise ErroAplicacao("Serviço não autorizado.")
    verificados = consolidar_dados(ctx.db, sol)
    valores = {k: v.valor for k, v in verificados.items()}
    dependencias = _dependencias(ctx, entrada)
    referencia = catalogo.referencia_analise_documental(valores)
    if referencia is None and sol.categoria != "MTP04":
        referencia = sol.categoria
    servico_conferencia = referencia if codigo == "MTP04" else codigo
    cfg_conferencia = catalogo.servico(servico_conferencia or codigo) or cfg
    campos = cfg["campos"] if codigo != "MTP04" else []
    pendencias = [f"{codigo}: informe ou corrija {c['rotulo']}." for c in campos
                  if (c.get("obrigatorio") and valores.get(c["nome"]) in (None, ""))
                  or (valores.get(c["nome"]) not in (None, "") and validar_campo(c["tipo"], valores[c["nome"]]))]
    docs = catalogo.documentos_exigidos(servico_conferencia, valores) if servico_conferencia else []
    presentes = {d.tipo_documental for d in sol.documentos if d.status == "processado"}
    pendencias += [f"{codigo}: envie {catalogo.rotulo_tipo(d['tipo'])}." for d in docs
                   if d.get("obrigatorio", True) and d.get("responsavel") != "orgao_origem" and d["tipo"] not in presentes]
    campos_conferencia = cfg_conferencia["campos"] if codigo == "MTP04" else campos
    extraidos = ctx.db.scalars(select(DadoExtraido).join(SolicitacaoDocumento)
        .where(DadoExtraido.solicitacao_id == sol.id, DadoExtraido.tipo == "campo",
               SolicitacaoDocumento.status == "processado")).all()
    contradicoes = detectar_contradicoes(campos_conferencia, valores, list(extraidos))
    if codigo == "MTP03" and valores.get("periodo_inicio") and valores.get("periodo_fim"):
        inicio = normalizar_valor("periodo_inicio", str(valores["periodo_inicio"]))
        fim = normalizar_valor("periodo_fim", str(valores["periodo_fim"]))
        if not validar_campo("data", inicio) and not validar_campo("data", fim) and fim <= inicio:
            contradicoes.append(ContradicaoMTP(codigo="PERIODO_INVERTIDO", campo="periodo_fim",
                descricao="O fim do período deve ser posterior ao início."))
    if codigo == "MTP02":
        contradicoes.extend(_coerencia_tempos(valores))
    textos = ctx.db.scalars(select(DadoExtraido.trecho).join(SolicitacaoDocumento)
        .where(DadoExtraido.solicitacao_id == sol.id, SolicitacaoDocumento.status == "processado")).all()
    suspeita = any(injecao.suspeito(t or "") for t in textos)
    interrompida = bool(contradicoes) or suspeita
    pendencias.extend(f"{codigo}: {c.descricao}" for c in contradicoes)
    if suspeita:
        pendencias.append(f"{codigo}: documento contém instruções não confiáveis; a análise exige conferência do gestor.")
    busca = recuperacao.buscar(ctx.db, f"{cfg_conferencia['nome']}: {entrada.consulta or sol.descricao}",
                              servico=servico_conferencia, restringir_servico=codigo == "MTP04")
    fontes = []
    for e in busca.evidencias:
        v = ctx.db.scalar(select(VersaoDocumento).join(ChunkDocumento, ChunkDocumento.versao_id == VersaoDocumento.id)
                          .where(ChunkDocumento.id == e.chunk_id))
        if v:
            fontes.append(FonteMTP(documento_id=e.documento_id, identificador=e.identificador, titulo=e.titulo,
                pagina=e.pagina, versao=v.numero, versao_id=str(v.id), hash=v.hash, url=e.url))
    calculo = None
    if codigo == "MTP02":
        if any(d.estado == "complementacao" for d in dependencias):
            interrompida = True
            pendencias.append("MTP02: confira as pendências das análises anteriores antes de executar o cálculo.")
        if not interrompida:
            try:
                calculo = simular(EntradaSimulacao.model_validate(entrada_simulacao(verificados))).to_dict()
            except (ValueError, TypeError):
                pendencias.append("MTP02: complete os dados de idade, sexo, ingresso e tempos contributivos para a simulação.")
    resumo = ("Análise preliminar concluída; exige conferência do gestor. Não concede aposentadoria ou benefício."
              if not pendencias else "Informações ou documentos pendentes; solicite complementação antes da decisão.")
    return SaidaMTP(servico=codigo, estado="complementacao" if pendencias else "analise_preliminar",
                    resumo=resumo, pendencias=list(dict.fromkeys(pendencias)), fontes=fontes, calculo=calculo,
                    contradicoes=contradicoes, dependencias=dependencias, interrompida=interrompida, suspeita_injecao=suspeita)


REGISTRO_MTP = Registro()
for codigo in ("MTP01", "MTP02", "MTP03", "MTP04", "MTP05"):
    REGISTRO_MTP.registrar(Ferramenta(codigo, catalogo.servico(codigo)["nome"], EntradaMTP, SaidaMTP,
                                    frozenset({"especialista"}), partial(analisar, codigo)))
