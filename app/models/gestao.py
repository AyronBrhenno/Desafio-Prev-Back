"""Gestão: snapshots congelados de indicadores, relatórios gerenciais e suas revisões (RF07–RF09)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import SCHEMA_OP, UUIDPk

FK_USR = f"{SCHEMA_OP}.usuarios.id"


class SnapshotIndicadores(UUIDPk, Base):
    """Indicadores congelados (JSONB imutável + hash) para reprodução e conferência posterior."""

    __tablename__ = "snapshots_indicadores"
    __table_args__ = {"schema": SCHEMA_OP}

    filtros: Mapped[dict] = mapped_column(JSONB, nullable=False)
    dados: Mapped[dict] = mapped_column(JSONB, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    versao_dados: Mapped[str] = mapped_column(String(80), nullable=False)  # contagem + último update das solicitações
    versao_formulas: Mapped[str] = mapped_column(String(20), nullable=False)
    total_registros: Mapped[int] = mapped_column(Integer, nullable=False)
    criado_por_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RelatorioGerencial(UUIDPk, Base):
    __tablename__ = "relatorios_gerenciais"
    __table_args__ = (
        CheckConstraint("situacao IN ('aguardando_revisao','aprovado','reprovado','em_correcao','substituido')", name="situacao_rel"),
        UniqueConstraint("grupo_id", "versao", name="uq_relatorio_versao"),
        {"schema": SCHEMA_OP},
    )

    grupo_id: Mapped[uuid.UUID] = mapped_column(index=True, nullable=False)  # agrupa versões do mesmo relatório
    versao: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.snapshots_indicadores.id", ondelete="RESTRICT"), nullable=False)
    titulo: Mapped[str] = mapped_column(String(200), nullable=False)
    periodo_inicio: Mapped[date | None] = mapped_column(Date)
    periodo_fim: Mapped[date | None] = mapped_column(Date)
    filtros: Mapped[dict] = mapped_column(JSONB, nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    indicadores_utilizados: Mapped[list] = mapped_column(JSONB, nullable=False)
    limitacoes: Mapped[str] = mapped_column(Text, nullable=False)
    situacao: Mapped[str] = mapped_column(String(30), nullable=False, default="aguardando_revisao", index=True)
    modelo: Mapped[str] = mapped_column(String(80), nullable=False)
    versao_prompt: Mapped[str] = mapped_column(String(40), nullable=False)
    hash_conteudo: Mapped[str] = mapped_column(String(64), nullable=False)
    solicitado_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), nullable=False)
    editado_por_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    publicado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    snapshot: Mapped[SnapshotIndicadores] = relationship(lazy="joined")
    revisoes: Mapped[list[RevisaoRelatorio]] = relationship(back_populates="relatorio", lazy="selectin",
                                                            order_by="RevisaoRelatorio.criado_em")


class RevisaoRelatorio(UUIDPk, Base):
    __tablename__ = "revisoes_relatorios"
    __table_args__ = (
        CheckConstraint("decisao IN ('aprovar','reprovar','solicitar_correcao','editar')", name="decisao_rel"),
        CheckConstraint("char_length(justificativa) >= 5", name="justificativa_min"),
        {"schema": SCHEMA_OP},
    )

    relatorio_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.relatorios_gerenciais.id", ondelete="CASCADE"), index=True, nullable=False)
    revisor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), nullable=False)
    decisao: Mapped[str] = mapped_column(String(30), nullable=False)
    justificativa: Mapped[str] = mapped_column(Text, nullable=False)
    versao_relatorio: Mapped[int] = mapped_column(Integer, nullable=False)
    hash_conteudo_revisado: Mapped[str] = mapped_column(String(64), nullable=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    relatorio: Mapped[RelatorioGerencial] = relationship(back_populates="revisoes")
