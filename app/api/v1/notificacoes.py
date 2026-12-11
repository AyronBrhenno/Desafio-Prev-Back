"""Notificações do usuário autenticado."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import ator_atual
from app.core.database import get_db
from app.models.operacional import Notificacao
from app.security.contexto import Ator

router = APIRouter(prefix="/notificacoes", tags=["Notificações"])


@router.get("")
def listar_notificacoes(ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    ns = db.scalars(select(Notificacao).where(Notificacao.usuario_id == ator.usuario_id).order_by(Notificacao.criado_em.desc()).limit(50)).all()
    return [{"id": str(n.id), "titulo": n.titulo, "mensagem": n.mensagem, "link": n.link, "lida": n.lida,
             "criado_em": n.criado_em.isoformat()} for n in ns]


@router.post("/marcar-lidas", status_code=204)
def marcar_lidas(ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    db.execute(update(Notificacao).where(Notificacao.usuario_id == ator.usuario_id).values(lida=True))
    db.commit()
