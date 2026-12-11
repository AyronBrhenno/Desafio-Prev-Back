from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.operacional import Notificacao
from app.models.usuarios import Perfil, Usuario


def notificar(db: Session, usuario_id: uuid.UUID, titulo: str, mensagem: str, link: str | None = None) -> None:
    db.add(Notificacao(usuario_id=usuario_id, titulo=titulo, mensagem=mensagem, link=link))


def notificar_perfil(db: Session, codigo_perfil: str, titulo: str, mensagem: str, link: str | None = None) -> None:
    ids = db.scalars(select(Usuario.id).join(Usuario.perfis).where(Perfil.codigo == codigo_perfil, Usuario.ativo)).all()
    for uid in ids:
        notificar(db, uid, titulo, mensagem, link)
