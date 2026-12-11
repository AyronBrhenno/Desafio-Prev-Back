"""Auditoria (schema separado, somente inserção — UPDATE/DELETE bloqueados por trigger na migração)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Identity, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import SCHEMA_AUD, UUIDPk


class EventoAuditoria(Base):
    """Cadeia de hashes: cada evento referencia o hash do anterior → adulteração detectável."""

    __tablename__ = "auditoria"
    __table_args__ = {"schema": SCHEMA_AUD}

    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True, default=uuid.uuid4, nullable=False)
    ocorrido_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), index=True)
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    perfil: Mapped[str | None] = mapped_column(String(30))
    acao: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    recurso: Mapped[str] = mapped_column(String(60), nullable=False)
    recurso_id: Mapped[str | None] = mapped_column(String(64), index=True)
    protocolo: Mapped[str | None] = mapped_column(String(20), index=True)
    etapa: Mapped[str | None] = mapped_column(String(60))
    resultado: Mapped[str] = mapped_column(String(20), nullable=False, default="sucesso")
    versao_artefato: Mapped[int | None] = mapped_column(Integer)
    detalhes: Mapped[dict | None] = mapped_column(JSONB)
    ip: Mapped[str | None] = mapped_column(String(64))
    hash_anterior: Mapped[str | None] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ExecucaoAgente(UUIDPk, Base):
    __tablename__ = "execucoes_agente"
    __table_args__ = {"schema": SCHEMA_AUD}

    correlation_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    tarefa: Mapped[str] = mapped_column(String(60), nullable=False)
    solicitacao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    protocolo: Mapped[str | None] = mapped_column(String(20), index=True)
    situacao: Mapped[str] = mapped_column(String(20), nullable=False, default="executando")
    plano: Mapped[list | None] = mapped_column(JSONB)
    modelo: Mapped[str] = mapped_column(String(80), nullable=False)
    versao_prompt: Mapped[str] = mapped_column(String(40), nullable=False)
    chamadas_ferramentas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tentativa: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tokens_entrada: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_saida: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    custo_estimado_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    fontes: Mapped[list | None] = mapped_column(JSONB)
    erro: Mapped[str | None] = mapped_column(Text)
    encaminhado_humano: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    iniciado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finalizado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duracao_ms: Mapped[int | None] = mapped_column(Integer)


class ExecucaoFerramenta(UUIDPk, Base):
    __tablename__ = "execucoes_ferramentas"
    __table_args__ = {"schema": SCHEMA_AUD}

    execucao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_AUD}.execucoes_agente.id", ondelete="CASCADE"), index=True, nullable=False)
    ferramenta: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    ordem: Mapped[int] = mapped_column(Integer, nullable=False)
    entrada_resumo: Mapped[dict | None] = mapped_column(JSONB)
    saida_resumo: Mapped[dict | None] = mapped_column(JSONB)
    sucesso: Mapped[bool] = mapped_column(Boolean, nullable=False)
    erro: Mapped[str | None] = mapped_column(Text)
    tentativas: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    duracao_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
