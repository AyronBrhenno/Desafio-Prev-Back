"""Máquina de estados da solicitação. Transições são explícitas; qualquer outra é recusada por código."""

from __future__ import annotations

from enum import StrEnum

from app.core.errors import TransicaoInvalida


class Situacao(StrEnum):
    RECEBIDA = "RECEBIDA"
    EM_PROCESSAMENTO = "EM_PROCESSAMENTO"
    AGUARDANDO_COMPLEMENTACAO = "AGUARDANDO_COMPLEMENTACAO"
    ERRO_PROCESSAMENTO = "ERRO_PROCESSAMENTO"
    AGUARDANDO_REVISAO = "AGUARDANDO_REVISAO"
    APROVADA = "APROVADA"
    REPROVADA = "REPROVADA"
    EM_CORRECAO = "EM_CORRECAO"
    RESPONDIDA = "RESPONDIDA"


S = Situacao

TRANSICOES: dict[Situacao, frozenset[Situacao]] = {
    S.RECEBIDA: frozenset({S.EM_PROCESSAMENTO}),
    S.EM_PROCESSAMENTO: frozenset({S.AGUARDANDO_REVISAO, S.AGUARDANDO_COMPLEMENTACAO, S.ERRO_PROCESSAMENTO}),
    S.AGUARDANDO_COMPLEMENTACAO: frozenset({S.EM_PROCESSAMENTO}),
    S.ERRO_PROCESSAMENTO: frozenset({S.EM_PROCESSAMENTO}),
    S.AGUARDANDO_REVISAO: frozenset({S.APROVADA, S.REPROVADA, S.EM_CORRECAO, S.EM_PROCESSAMENTO}),
    S.REPROVADA: frozenset({S.EM_PROCESSAMENTO, S.AGUARDANDO_REVISAO}),
    S.EM_CORRECAO: frozenset({S.EM_PROCESSAMENTO, S.AGUARDANDO_REVISAO}),
    S.APROVADA: frozenset({S.RESPONDIDA, S.EM_CORRECAO}),
    S.RESPONDIDA: frozenset({S.EM_CORRECAO}),
}

ROTULOS = {
    S.RECEBIDA: "Recebida",
    S.EM_PROCESSAMENTO: "Em processamento",
    S.AGUARDANDO_COMPLEMENTACAO: "Aguardando complementação",
    S.ERRO_PROCESSAMENTO: "Erro de processamento",
    S.AGUARDANDO_REVISAO: "Aguardando aprovação do gestor",
    S.APROVADA: "Aprovada pelo gestor",
    S.REPROVADA: "Reprovada pelo gestor",
    S.EM_CORRECAO: "Em correção",
    S.RESPONDIDA: "Respondida",
}

# Estados em que o cidadão pode complementar informações.
PERMITE_COMPLEMENTACAO = {S.AGUARDANDO_COMPLEMENTACAO, S.RECEBIDA, S.ERRO_PROCESSAMENTO, S.REPROVADA, S.EM_CORRECAO}

# Regras compartilhadas entre os serviços e as ações apresentadas no painel do gestor.
PERMITE_EDITAR_MINUTA = {S.AGUARDANDO_REVISAO, S.EM_CORRECAO, S.REPROVADA, S.APROVADA, S.RESPONDIDA}
PERMITE_REPROCESSAR = {S.REPROVADA, S.EM_CORRECAO, S.ERRO_PROCESSAMENTO, S.AGUARDANDO_COMPLEMENTACAO, S.RECEBIDA}
PERMITE_CORRIGIR_DADOS = {S.AGUARDANDO_REVISAO, S.EM_CORRECAO, S.REPROVADA, S.AGUARDANDO_COMPLEMENTACAO}


def pode_transitar(de: Situacao | str, para: Situacao | str) -> bool:
    return Situacao(para) in TRANSICOES.get(Situacao(de), frozenset())


def validar_transicao(de: Situacao | str, para: Situacao | str) -> None:
    if not pode_transitar(de, para):
        raise TransicaoInvalida(f"Transição não permitida: {de} → {para}.", {"de": str(de), "para": str(para)})
