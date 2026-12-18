"""Fila e edição de minutas individuais."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import ServicoIndisponivel
from app.schemas.comum import Pagina
from app.schemas.revisoes import DecisaoIn, EdicaoMinutaIn, SugestaoMinutaIn, SugestaoMinutaOut
from app.schemas.solicitacoes import SolicitacaoResumo
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import revisao_individual as rev

router = APIRouter(prefix="/revisoes/individuais", tags=["Aprovações do gestor"])


@router.get("", response_model=Pagina[SolicitacaoResumo], summary="Fila de revisão")
def fila_revisao(situacao: str = "AGUARDANDO_REVISAO", pagina: int = Query(default=1, ge=1), tamanho: int = Query(default=20, ge=1, le=100),
                 ator: Ator = Depends(exigir(P.MINUTA_LER)), db: Session = Depends(get_db)):
    from app.api.v1.solicitacoes import _resumo

    itens, total = rev.fila(db, ator, situacao, pagina, tamanho)
    return Pagina(itens=[_resumo(db, s, ator) for s in itens], total=total, pagina=pagina, tamanho=tamanho)


@router.get("/{solicitacao_id}", summary="Minuta vigente + dicionário + evidências")
def obter_revisao(solicitacao_id: uuid.UUID, ator: Ator = Depends(exigir(P.MINUTA_LER)), db: Session = Depends(get_db)):
    from app.api.v1.solicitacoes import analise

    return analise(solicitacao_id, ator, db)


def _decidir(decisao: str):
    def endpoint(solicitacao_id: uuid.UUID, dados: DecisaoIn, ator: Ator = Depends(exigir(P.REVISAO_INDIVIDUAL_DECIDIR)),
                 db: Session = Depends(get_db)):
        r = rev.decidir(db, ator, solicitacao_id, decisao, dados.justificativa, dados.versao, dados.hash_conteudo)
        db.commit()
        from app.services.telemetria import emitir
        emitir("HUMAN_REVIEW_APPROVED" if decisao == "aprovar" else "HUMAN_REVIEW_REJECTED" if decisao == "reprovar" else "MISSING_INFORMATION",
            {"decisao": decisao, "versao": dados.versao, "estado": r["situacao"]}, solicitacao_id=solicitacao_id)
        if decisao == "aprovar":
            emitir("RESPONSE_RELEASED", {"versao": dados.versao, "estado": "RESPONDIDA"}, solicitacao_id=solicitacao_id)
        return r
    return endpoint


router.add_api_route("/{solicitacao_id}/aprovar", _decidir("aprovar"), methods=["POST"], summary="Aprova a versão vista (libera resposta)")
router.add_api_route("/{solicitacao_id}/reprovar", _decidir("reprovar"), methods=["POST"], summary="Reprova (bloqueia publicação)")
router.add_api_route("/{solicitacao_id}/solicitar-correcao", _decidir("solicitar_correcao"), methods=["POST"], summary="Solicita correção")


@router.post("/{solicitacao_id}/minuta/sugestao", response_model=SugestaoMinutaOut, summary="Sugere uma redação para a minuta")
def sugerir_minuta(solicitacao_id: uuid.UUID, dados: SugestaoMinutaIn, ator: Ator = Depends(exigir(P.MINUTA_EDITAR)),
                   db: Session = Depends(get_db)):
    try:
        texto = rev.sugerir_texto(db, ator, solicitacao_id, dados.versao_base, dados.orientacoes)
    except ServicoIndisponivel:
        db.commit()
        raise
    db.commit()
    return SugestaoMinutaOut(texto=texto)


@router.post("/{solicitacao_id}/minuta", summary="Edita a minuta (nova versão; invalida aprovação anterior)")
def editar_minuta(solicitacao_id: uuid.UUID, dados: EdicaoMinutaIn, ator: Ator = Depends(exigir(P.MINUTA_EDITAR)),
                  db: Session = Depends(get_db)):
    r = rev.editar(db, ator, solicitacao_id, dados.minuta_texto, dados.versao_base, dados.justificativa, dados.dados_corrigidos)
    db.commit()
    return r
