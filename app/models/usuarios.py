from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    String,
    Table,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import SCHEMA_OP, Timestamps, UUIDPk

usuario_perfis = Table(
    "usuario_perfis", Base.metadata,
    Column("usuario_id", UUID(as_uuid=True), ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="CASCADE"), primary_key=True),
    Column("perfil_id", UUID(as_uuid=True), ForeignKey(f"{SCHEMA_OP}.perfis.id", ondelete="RESTRICT"), primary_key=True),
    Column("atribuido_em", DateTime(timezone=True), server_default=func.now(), nullable=False),
    UniqueConstraint("usuario_id", name="uq_usuario_perfis_usuario_id"),
    schema=SCHEMA_OP,
)

perfil_permissoes = Table(
    "perfil_permissoes", Base.metadata,
    Column("perfil_id", UUID(as_uuid=True), ForeignKey(f"{SCHEMA_OP}.perfis.id", ondelete="CASCADE"), primary_key=True),
    Column("permissao_id", UUID(as_uuid=True), ForeignKey(f"{SCHEMA_OP}.permissoes.id", ondelete="CASCADE"), primary_key=True),
    schema=SCHEMA_OP,
)


class Usuario(UUIDPk, Timestamps, Base):
    __tablename__ = "usuarios"
    __table_args__ = {"schema": SCHEMA_OP}

    nome: Mapped[str] = mapped_column(String(160), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True, index=True)
    cpf_ficticio: Mapped[str | None] = mapped_column(String(14), unique=True)
    senha_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    ativo: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    preferencias: Mapped[dict | None] = mapped_column(JSONB)  # preferências de acessibilidade (semiestruturado)
    ultimo_login_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    perfis: Mapped[list[Perfil]] = relationship(secondary=usuario_perfis, lazy="selectin")

    @property
    def codigos_perfis(self) -> list[str]:
        return sorted(p.codigo for p in self.perfis)


class Perfil(UUIDPk, Base):
    __tablename__ = "perfis"
    __table_args__ = (
        CheckConstraint("codigo IN ('CIDADAO', 'GESTOR')", name="perfil_academico"),
        {"schema": SCHEMA_OP},
    )

    codigo: Mapped[str] = mapped_column(String(30), unique=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(120), nullable=False)
    permissoes: Mapped[list[Permissao]] = relationship(secondary=perfil_permissoes, lazy="selectin")


class Permissao(UUIDPk, Base):
    __tablename__ = "permissoes"
    __table_args__ = {"schema": SCHEMA_OP}

    codigo: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    descricao: Mapped[str] = mapped_column(String(200), nullable=False)


class RefreshToken(UUIDPk, Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = {"schema": SCHEMA_OP}

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    familia: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revogado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    substituido_por: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class TokenRecuperacaoSenha(UUIDPk, Base):
    __tablename__ = "tokens_recuperacao_senha"
    __table_args__ = {"schema": SCHEMA_OP}

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expira_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
