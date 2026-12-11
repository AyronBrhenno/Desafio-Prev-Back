"""Consultas de solicitações com filtro de autorização embutido (proteção contra IDOR)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NaoEncontrado
from app.models.operacional import Solicitacao
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.security.rbac import P


def escopo(stmt: Select, ator: Ator) -> Select:
    """Restringe a consulta ao que o ator pode ver. Sem permissão de leitura → nenhum registro."""
    if ator.eh_sistema or ator.tem(P.SOLICITACAO_LER_TODAS):
        return stmt
    condicoes = []
    if ator.tem(P.SOLICITACAO_LER_ATRIBUIDA):
        condicoes += [Solicitacao.responsavel_id == ator.usuario_id, Solicitacao.responsavel_id.is_(None)]
    if ator.tem(P.SOLICITACAO_LER_PROPRIA):
        condicoes.append(Solicitacao.solicitante_id == ator.usuario_id)
    if not condicoes:
        return stmt.where(False)
    return stmt.where(or_(*condicoes))


def obter(db: Session, ator: Ator, solicitacao_id: uuid.UUID, para_atualizar: bool = False) -> Solicitacao:
    stmt = escopo(select(Solicitacao).where(Solicitacao.id == solicitacao_id), ator)
    if para_atualizar:
        stmt = stmt.with_for_update(of=Solicitacao)
    sol = db.scalar(stmt)
    if sol is None:  # 404 também para objetos de terceiros: não revela existência
        raise NaoEncontrado("Solicitação não encontrada.")
    return sol


def obter_por_protocolo(db: Session, ator: Ator, protocolo: str) -> Solicitacao:
    sol = db.scalar(escopo(select(Solicitacao).where(Solicitacao.protocolo == protocolo.strip().upper()), ator))
    if sol is None:
        raise NaoEncontrado("Protocolo não encontrado entre as suas solicitações.")
    return sol


def listar(db: Session, ator: Ator, *, situacao: str | None = None, categoria: str | None = None,
           busca: str | None = None, inicio: date | None = None, fim: date | None = None,
           somente_minhas: bool = False, ordenar: str = "-criado_em", pagina: int = 1, tamanho: int = 20) -> tuple[list[Solicitacao], int]:
    stmt = escopo(select(Solicitacao), ator)
    if somente_minhas:
        stmt = stmt.where(or_(Solicitacao.solicitante_id == ator.usuario_id, Solicitacao.responsavel_id == ator.usuario_id))
    if situacao:
        stmt = stmt.where(Solicitacao.situacao.in_(situacao.split(",")))
    if categoria:
        stmt = stmt.where(Solicitacao.categoria.in_(categoria.split(",")))
    if busca:
        termo = f"%{busca.strip()}%"
        stmt = stmt.where(or_(Solicitacao.protocolo.ilike(termo), Solicitacao.descricao.ilike(termo),
                              Solicitacao.solicitante.has(Usuario.nome.ilike(termo))))
    if inicio:
        stmt = stmt.where(Solicitacao.criado_em >= datetime.combine(inicio, time.min))
    if fim:
        stmt = stmt.where(Solicitacao.criado_em <= datetime.combine(fim, time.max))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    campo = {"criado_em": Solicitacao.criado_em, "atualizado_em": Solicitacao.atualizado_em,
             "protocolo": Solicitacao.protocolo, "situacao": Solicitacao.situacao}.get(ordenar.lstrip("-"), Solicitacao.criado_em)
    stmt = stmt.order_by(campo.desc() if ordenar.startswith("-") else campo.asc())
    itens = db.scalars(stmt.offset((pagina - 1) * tamanho).limit(tamanho)).unique().all()
    return list(itens), total
