"""Ações do gestor, compartilhadas pela API, pelo painel e pela revisão humana."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import Conflito
from app.domain.estados import PERMITE_CORRIGIR_DADOS, PERMITE_EDITAR_MINUTA, PERMITE_REPROCESSAR, Situacao
from app.models.operacional import DadoExtraido, Solicitacao
from app.models.revisao import MinutaIndividual
from app.security.contexto import Ator
from app.security.rbac import P


def dados_alterados_apos_minuta(db: Session, sol: Solicitacao, minuta: MinutaIndividual | None) -> bool:
    if minuta is None:
        return False
    return db.scalar(select(DadoExtraido.id).where(
        DadoExtraido.solicitacao_id == sol.id, DadoExtraido.corrigido_em > minuta.criado_em,
    ).limit(1)) is not None


def exigir_dados_atualizados(db: Session, sol: Solicitacao, minuta: MinutaIndividual) -> None:
    if dados_alterados_apos_minuta(db, sol, minuta):
        raise Conflito("Os dados foram corrigidos. Reprocesse a solicitação para atualizar a resposta antes de editar ou aprovar.")


def acoes_disponiveis(db: Session, ator: Ator, sol: Solicitacao, minuta: MinutaIndividual | None) -> dict:
    alterados = dados_alterados_apos_minuta(db, sol, minuta)
    decidir = (ator.tem(P.REVISAO_INDIVIDUAL_DECIDIR) and sol.situacao == Situacao.AGUARDANDO_REVISAO
               and minuta is not None and bool(minuta.minuta_texto.strip())
               and minuta.situacao == "aguardando_revisao" and not alterados)
    orientacoes = {
        Situacao.RECEBIDA: "O pedido foi recebido e aguarda processamento.",
        Situacao.EM_PROCESSAMENTO: "O TchapIA está organizando os dados e preparando a resposta. Aguarde a conclusão.",
        Situacao.AGUARDANDO_COMPLEMENTACAO: "O cidadão precisa enviar as informações ou os documentos pendentes.",
        Situacao.ERRO_PROCESSAMENTO: "O processamento encontrou um erro. Confira os documentos e tente reprocessar.",
        Situacao.AGUARDANDO_REVISAO: "Confira a resposta, os documentos e as fontes. Depois, registre sua decisão.",
        Situacao.EM_CORRECAO: "Edite a resposta ou reprocesse o pedido para preparar uma nova versão.",
        Situacao.REPROVADA: "A resposta foi reprovada. Corrija o texto ou reprocesse para uma nova análise.",
        Situacao.APROVADA: "A resposta foi aprovada e está sendo disponibilizada ao cidadão.",
        Situacao.RESPONDIDA: "A resposta aprovada está disponível para o cidadão. Uma retificação exigirá nova aprovação.",
    }
    return {
        "decidir": decidir,
        "editar_minuta": ator.tem(P.MINUTA_EDITAR) and minuta is not None
                          and sol.situacao in PERMITE_EDITAR_MINUTA and not alterados,
        "corrigir_dados": ator.tem(P.DADOS_CORRIGIR) and sol.situacao in PERMITE_CORRIGIR_DADOS,
        "reprocessar": ator.tem(P.SOLICITACAO_REPROCESSAR) and sol.situacao in PERMITE_REPROCESSAR,
        "assumir": ator.tem(P.SOLICITACAO_ATRIBUIR) and sol.responsavel_id is None
                   and sol.situacao not in {Situacao.APROVADA, Situacao.RESPONDIDA},
        "orientacao": (
            "Os dados foram corrigidos. Reprocesse o pedido para atualizar a resposta." if alterados
            else "Redija e salve a resposta ao cidadão. Depois, aprove a versão para publicá-la."
            if minuta is not None and not minuta.minuta_texto.strip()
            else orientacoes[Situacao(sol.situacao)]
        ),
    }
