"""Memória delimitada por proprietário/sessão e telemetria operacional durável."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import SCHEMA_AUD, SCHEMA_OP, UUIDPk


class MemoriaAgente(UUIDPk, Base):
    __tablename__ = "memoria_agente"
    __table_args__ = (UniqueConstraint("usuario_id", "sessao_id", name="uq_memoria_usuario_sessao"), {"schema": SCHEMA_OP})
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="CASCADE"))
    sessao_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    contexto: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class EventoAgente(Base):
    __tablename__ = "eventos_agente"
    __table_args__ = {"schema": SCHEMA_AUD}
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    execucao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    solicitacao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    tipo: Mapped[str] = mapped_column(String(80), index=True)
    dados: Mapped[dict] = mapped_column(JSONB, nullable=False)
    ocorrido_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JobWorkflow(UUIDPk, Base):
    __tablename__ = "jobs_workflow"
    __table_args__ = {"schema": SCHEMA_OP}
    chave: Mapped[str] = mapped_column(String(160), unique=True)
    ferramenta: Mapped[str] = mapped_column(String(30))
    usuario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    sessao_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    solicitacao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    execucao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    situacao: Mapped[str] = mapped_column(String(20), default="pendente")
    entrada: Mapped[dict] = mapped_column(JSONB, nullable=False)
    resultado: Mapped[dict | None] = mapped_column(JSONB)
    workflows: Mapped[list | None] = mapped_column(JSONB)
    tentativas: Mapped[int] = mapped_column(Integer, default=0)
    erro: Mapped[str | None] = mapped_column(String(200))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MonitorInstitucional(UUIDPk, Base):
    __tablename__ = "monitor_institucional"
    __table_args__ = {"schema": SCHEMA_OP}
    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("acervo.documentos_acervo.id", ondelete="CASCADE"), unique=True)
    estado: Mapped[str] = mapped_column(String(30), default="nao_verificado")
    hash_conteudo: Mapped[str | None] = mapped_column(String(64))
    verificado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erro: Mapped[str | None] = mapped_column(String(200))


class DemoExecucao(UUIDPk, Base):
    __tablename__ = "demonstracoes_ai"
    __table_args__ = (UniqueConstraint("gestor_id", "chave", name="uq_demo_gestor_chave"), {"schema": SCHEMA_OP})
    gestor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("operacional.usuarios.id", ondelete="CASCADE"))
    usuario_ficticio_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    solicitacao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    cenario: Mapped[int] = mapped_column(Integer)
    chave: Mapped[str] = mapped_column(String(80))
    estado: Mapped[str] = mapped_column(String(30), default="pendente")
    tentativas: Mapped[int] = mapped_column(Integer, default=0)
    falha_induzida: Mapped[bool] = mapped_column(Boolean, default=False)
    resultado: Mapped[dict] = mapped_column(JSONB, default=dict)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
