from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

SCHEMA_OP = "operacional"
SCHEMA_ACERVO = "acervo"
SCHEMA_AUD = "auditoria"


def agora() -> datetime:
    return datetime.now(UTC)


class UUIDPk:
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
                                          server_default=text("gen_random_uuid()"))


class Timestamps:
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora, server_default=func.now(), nullable=False)
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=agora, onupdate=agora,
                                                    server_default=func.now(), nullable=False)
