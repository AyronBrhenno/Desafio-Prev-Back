"""Contrato de dados RF10 — Dicionário de Resposta, versão 1.0 (validado por Pydantic).

O dicionário interno pode conter dados restritos (verificações, trechos, metadados do agente).
A `RespostaPublica` é a projeção mínima autorizada ao cidadão, gerada somente a partir de uma
versão aprovada por revisor humano (garantido em services/revisao_individual.py e por índice único).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION: Literal["1.0"] = "1.0"
PROTOCOLO_RE = r"^MTP-\d{4}-\d{6}$"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DadoVerificado(_Base):
    valor: str | int | float | bool | None
    origem: Literal["formulario", "documento", "complementacao", "correcao_gestor", "correcao_analista", "transcricao"]
    documento: str | None = None
    pagina: int | None = None
    linha: int | None = None
    trecho: str | None = Field(default=None, max_length=600)


class VerificacaoItem(_Base):
    codigo: str
    descricao: str
    resultado: Literal["conforme", "nao_conforme", "inconclusivo"]
    detalhe: str | None = None
    fonte: str | None = None


class FonteItem(_Base):
    documento_id: str
    identificador: str
    titulo: str
    url: str | None = None
    pagina: int | None = None
    trecho: str = Field(max_length=1200)
    situacao_vigencia: str
    pontuacao: float | None = Field(default=None, description="Pontuação de recuperação (RRF), não é probabilidade")


class PendenciaItem(_Base):
    tipo: str
    descricao: str
    fonte: str | None = None
    visivel_cidadao: bool = True


class ResultadoProposto(_Base):
    tipo: Literal["orientacao_fundamentada", "documentacao_completa", "pendencias_documentais",
                  "simulacao_orientativa", "encaminhamento_analise_humana", "informacao_andamento"]
    resumo: str
    cobertura_evidencias: Literal["completa", "parcial", "insuficiente"]
    detalhes: dict | None = None


class Revisao(_Base):
    decisao: Literal["aprovar", "reprovar", "solicitar_correcao"]
    revisor_id: str
    data: datetime
    versao_aprovada: int
    justificativa: str


class DicionarioResposta(_Base):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    protocolo: str = Field(pattern=PROTOCOLO_RE)
    categoria: str = Field(pattern=r"^MTP(0[1-9]|10)$")
    servico_nome: str
    dados_extraidos: dict[str, DadoVerificado] = Field(default_factory=dict)
    verificacoes: list[VerificacaoItem] = Field(default_factory=list)
    fontes: list[FonteItem] = Field(default_factory=list)
    pendencias: list[PendenciaItem] = Field(default_factory=list)
    resultado_proposto: ResultadoProposto | None = None
    minuta_resposta: str | None = None
    versao: int = Field(ge=1)
    situacao: Literal["aguardando_revisao", "aprovada", "reprovada", "em_correcao"] = "aguardando_revisao"
    revisao: Revisao | None = None
    # Extensões do domínio / rastreabilidade
    gerado_em: datetime
    # Valores antigos continuam legíveis para preservar hashes e aprovações do histórico.
    gerado_por: Literal["agente", "gestor", "analista", "revisor"] = "agente"
    modelo: str
    versao_prompt: str
    execucao_id: str | None = None
    limitacoes: list[str] = Field(default_factory=list)
    aviso: str = ("Resposta elaborada com apoio de inteligência artificial em protótipo acadêmico não oficial e "
                  "liberada somente após revisão humana.")

    @field_validator("minuta_resposta")
    @classmethod
    def _sem_promessa(cls, v: str | None) -> str | None:
        if v is None:
            return v
        proibidas = ["direito adquirido garantido", "sua aposentadoria está garantida", "benefício concedido"]
        for p in proibidas:
            if p in v.lower():
                raise ValueError(f"A minuta contém afirmação de decisão/garantia não permitida: '{p}'.")
        return v

    def hash_conteudo(self) -> str:
        base = self.model_dump(mode="json", exclude={"revisao", "situacao", "gerado_em"})
        return hashlib.sha256(json.dumps(base, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class FontePublica(_Base):
    titulo: str
    url: str | None = None
    pagina: int | None = None


class RespostaPublica(_Base):
    """Somente campos autorizados ao cidadão. Sem verificações internas, trechos, modelo ou ids de revisor."""

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    protocolo: str
    servico: str
    resposta: str
    pendencias: list[str]
    fontes: list[FontePublica]
    versao: int
    aprovada_em: datetime
    aviso: str


def projetar_publica(d: DicionarioResposta, aprovada_em: datetime) -> RespostaPublica:
    if d.revisao is None or d.revisao.decisao != "aprovar" or d.revisao.versao_aprovada != d.versao:
        raise ValueError("Somente uma versão aprovada pode ser projetada para o cidadão.")
    vistas: set[tuple] = set()
    fontes = []
    for f in d.fontes:
        chave = (f.titulo, f.pagina)
        if chave not in vistas:
            vistas.add(chave)
            fontes.append(FontePublica(titulo=f.titulo, url=f.url, pagina=f.pagina))
    return RespostaPublica(protocolo=d.protocolo, servico=d.servico_nome, resposta=d.minuta_resposta or "",
                           pendencias=[p.descricao for p in d.pendencias if p.visivel_cidadao], fontes=fontes,
                           versao=d.versao, aprovada_em=aprovada_em, aviso=d.aviso)
