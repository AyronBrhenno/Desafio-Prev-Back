"""Acervo institucional (schema separado): documentos, versões, chunks e embeddings (pgvector)."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import get_settings
from app.core.database import Base
from app.models.base import SCHEMA_ACERVO, SCHEMA_OP, UUIDPk

DIM = get_settings().embeddings_dimensao


class DocumentoAcervo(UUIDPk, Base):
    __tablename__ = "documentos_acervo"
    __table_args__ = (
        CheckConstraint("status_autorizacao IN ('autorizado','pendente','nao_autorizado','excluido')", name="status_aut"),
        CheckConstraint("situacao_vigencia IN ('vigente','revogado','substituido','historico','indeterminada')", name="vigencia"),
        {"schema": SCHEMA_ACERVO},
    )

    identificador: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    titulo: Mapped[str] = mapped_column(String(400), nullable=False)
    orgao: Mapped[str] = mapped_column(String(160), nullable=False, default="Mato Grosso Previdência — MTPrev")
    tipo_documental: Mapped[str] = mapped_column(String(60), nullable=False)
    formato: Mapped[str] = mapped_column(String(20), nullable=False)
    url: Mapped[str | None] = mapped_column(String(1000))
    pagina_origem: Mapped[str | None] = mapped_column(String(1000))
    data_publicacao: Mapped[date | None] = mapped_column(Date)
    data_acesso: Mapped[date | None] = mapped_column(Date)
    versao_rotulo: Mapped[str | None] = mapped_column(String(60))
    vigencia_inicio: Mapped[date | None] = mapped_column(Date)
    vigencia_fim: Mapped[date | None] = mapped_column(Date)
    situacao_vigencia: Mapped[str] = mapped_column(String(20), nullable=False, default="vigente")
    servicos_relacionados: Mapped[list[str]] = mapped_column(ARRAY(String(10)), nullable=False, default=list)
    finalidade: Mapped[str | None] = mapped_column(Text)
    status_autorizacao: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente", index=True)
    contem_dados_pessoais: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    caminho_local: Mapped[str | None] = mapped_column(String(600))
    motivo_desativacao: Mapped[str | None] = mapped_column(Text)
    cadastrado_por_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA_OP}.usuarios.id", ondelete="SET NULL"))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    versoes: Mapped[list[VersaoDocumento]] = relationship(back_populates="documento", lazy="selectin",
                                                          order_by="VersaoDocumento.numero")


class VersaoDocumento(UUIDPk, Base):
    __tablename__ = "versoes_documentos"
    __table_args__ = (
        UniqueConstraint("documento_id", "numero", name="uq_versao_numero"),
        UniqueConstraint("documento_id", "hash", name="uq_versao_hash"),  # reimportação idempotente
        CheckConstraint("status_indexacao IN ('pendente','indexando','indexada','erro')", name="status_idx"),
        {"schema": SCHEMA_ACERVO},
    )

    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_ACERVO}.documentos_acervo.id", ondelete="CASCADE"), index=True, nullable=False)
    numero: Mapped[int] = mapped_column(Integer, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    num_paginas: Mapped[int | None] = mapped_column(Integer)
    atual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status_indexacao: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente")
    modelo_embeddings: Mapped[str | None] = mapped_column(String(80))
    erro: Mapped[str | None] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    indexada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    documento: Mapped[DocumentoAcervo] = relationship(back_populates="versoes")


class ChunkDocumento(UUIDPk, Base):
    __tablename__ = "chunks_documentos"
    __table_args__ = (
        UniqueConstraint("versao_id", "ordem", name="uq_chunk_ordem"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        {"schema": SCHEMA_ACERVO},
    )

    versao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_ACERVO}.versoes_documentos.id", ondelete="CASCADE"), index=True, nullable=False)
    documento_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_ACERVO}.documentos_acervo.id", ondelete="CASCADE"), index=True, nullable=False)
    ordem: Mapped[int] = mapped_column(Integer, nullable=False)
    pagina: Mapped[int | None] = mapped_column(Integer)
    secao: Mapped[str | None] = mapped_column(String(300))
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    suspeito_injecao: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('portuguese', texto)", persisted=True))


class Embedding(UUIDPk, Base):
    __tablename__ = "embeddings"
    __table_args__ = (
        UniqueConstraint("chunk_id", "modelo", name="uq_embedding_chunk_modelo"),
        Index("ix_embeddings_hnsw", "vetor", postgresql_using="hnsw", postgresql_with={"m": 16, "ef_construction": 64},
              postgresql_ops={"vetor": "vector_cosine_ops"}),
        {"schema": SCHEMA_ACERVO},
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_ACERVO}.chunks_documentos.id", ondelete="CASCADE"), index=True, nullable=False)
    modelo: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    dimensao: Mapped[int] = mapped_column(Integer, nullable=False)
    vetor = mapped_column(Vector(DIM), nullable=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
