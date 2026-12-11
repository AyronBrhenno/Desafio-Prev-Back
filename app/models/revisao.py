"""Minutas individuais, decisões humanas e respostas aprovadas (RF10)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import SCHEMA_OP, UUIDPk

FK_SOL = f"{SCHEMA_OP}.solicitacoes.id"
FK_USR = f"{SCHEMA_OP}.usuarios.id"


class MinutaIndividual(UUIDPk, Base):
    __tablename__ = "minutas_individuais"
    __table_args__ = (
        UniqueConstraint("solicitacao_id", "versao", name="uq_minuta_versao"),
        CheckConstraint("situacao IN ('aguardando_revisao','aprovada','reprovada','em_correcao','substituida','invalidada')",
                        name="situacao_minuta"),
        CheckConstraint("autoria IN ('agente','gestor','analista','revisor')", name="autoria_minuta"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    versao: Mapped[int] = mapped_column(Integer, nullable=False)
    dicionario: Mapped[dict] = mapped_column(JSONB, nullable=False)  # contrato RF10 validado por Pydantic
    minuta_texto: Mapped[str] = mapped_column(Text, nullable=False)
    resultado_proposto: Mapped[str | None] = mapped_column(String(60))
    situacao: Mapped[str] = mapped_column(String(30), nullable=False, default="aguardando_revisao", index=True)
    hash_conteudo: Mapped[str] = mapped_column(String(64), nullable=False)
    hash_entrada: Mapped[str | None] = mapped_column(String(64))  # idempotência da geração
    autoria: Mapped[str] = mapped_column(String(20), nullable=False, default="agente")
    autor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    modelo: Mapped[str | None] = mapped_column(String(80))
    versao_prompt: Mapped[str | None] = mapped_column(String(40))
    cobertura_evidencias: Mapped[str | None] = mapped_column(String(20))  # completa|parcial|insuficiente (regra determinística)
    execucao_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    revisoes: Mapped[list[RevisaoIndividual]] = relationship(back_populates="minuta", lazy="selectin",
                                                             order_by="RevisaoIndividual.criado_em")


class RevisaoIndividual(UUIDPk, Base):
    __tablename__ = "revisoes_individuais"
    __table_args__ = (
        CheckConstraint("decisao IN ('aprovar','reprovar','solicitar_correcao')", name="decisao_rev"),
        CheckConstraint("char_length(justificativa) >= 5", name="justificativa_min"),
        {"schema": SCHEMA_OP},
    )

    minuta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.minutas_individuais.id", ondelete="CASCADE"), index=True, nullable=False)
    revisor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), nullable=False)
    decisao: Mapped[str] = mapped_column(String(30), nullable=False)
    justificativa: Mapped[str] = mapped_column(Text, nullable=False)
    versao_minuta: Mapped[int] = mapped_column(Integer, nullable=False)
    hash_conteudo_revisado: Mapped[str] = mapped_column(String(64), nullable=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    minuta: Mapped[MinutaIndividual] = relationship(back_populates="revisoes")


class RespostaAprovada(UUIDPk, Base):
    """Somente o conteúdo público autorizado. No máximo uma resposta vigente por solicitação (índice parcial)."""

    __tablename__ = "respostas_aprovadas"
    __table_args__ = (
        Index("uq_resposta_vigente", "solicitacao_id", unique=True, postgresql_where=text("invalidada_em IS NULL")),
        UniqueConstraint("minuta_id", name="uq_resposta_minuta"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    minuta_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.minutas_individuais.id", ondelete="RESTRICT"), nullable=False)
    revisao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.revisoes_individuais.id", ondelete="RESTRICT"), nullable=False)
    versao_minuta: Mapped[int] = mapped_column(Integer, nullable=False)
    conteudo_publico: Mapped[dict] = mapped_column(JSONB, nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    hash_conteudo: Mapped[str] = mapped_column(String(64), nullable=False)
    publicada_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    invalidada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    motivo_invalidacao: Mapped[str | None] = mapped_column(Text)
