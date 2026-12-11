from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import SCHEMA_OP, UUIDPk


class Conversa(UUIDPk, Base):
    __tablename__ = "conversas"
    __table_args__ = {"schema": SCHEMA_OP}

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    titulo: Mapped[str] = mapped_column(String(160), nullable=False, default="Nova conversa")
    ativa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    encerrada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Mensagem(UUIDPk, Base):
    __tablename__ = "mensagens"
    __table_args__ = (
        CheckConstraint("papel IN ('usuario','assistente')", name="papel_msg"),
        {"schema": SCHEMA_OP},
    )

    conversa_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.conversas.id", ondelete="CASCADE"), index=True, nullable=False)
    papel: Mapped[str] = mapped_column(String(20), nullable=False)
    conteudo: Mapped[str] = mapped_column(Text, nullable=False)
    origem: Mapped[str] = mapped_column(String(20), nullable=False, default="texto")  # texto|audio
    intencao: Mapped[str | None] = mapped_column(String(40))
    servico_codigo: Mapped[str | None] = mapped_column(String(10))
    fontes: Mapped[list | None] = mapped_column(JSONB)  # referências recuperadas (lista variável de trechos)
    encaminhada_humano: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    alerta_seguranca: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    modo_geracao: Mapped[str | None] = mapped_column(String(30))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
