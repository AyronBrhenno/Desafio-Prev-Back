"""Registro de auditoria encadeado por hash (somente inserção; imutabilidade garantida por trigger)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.logging import correlation_id_var
from app.models.auditoria import EventoAuditoria
from app.security.pii import mascarar_estrutura

LOCK_AUDITORIA = 7_000_001


def registrar(db: Session, acao: str, recurso: str, recurso_id: str | uuid.UUID | None = None, *,
              usuario_id: uuid.UUID | None = None, perfil: str | None = None, protocolo: str | None = None,
              etapa: str | None = None, resultado: str = "sucesso", versao_artefato: int | None = None,
              detalhes: dict | None = None, ip: str | None = None) -> EventoAuditoria:
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_AUDITORIA})  # serializa a cadeia
    anterior = db.scalar(select(EventoAuditoria.hash).order_by(EventoAuditoria.seq.desc()).limit(1))
    agora = datetime.now(UTC)
    det = mascarar_estrutura(detalhes or {})
    corpo = {"acao": acao, "recurso": recurso, "recurso_id": str(recurso_id) if recurso_id else None,
             "usuario_id": str(usuario_id) if usuario_id else None, "protocolo": protocolo, "etapa": etapa,
             "resultado": resultado, "versao": versao_artefato, "detalhes": det, "ocorrido_em": agora.isoformat(),
             "anterior": anterior}
    h = hashlib.sha256(json.dumps(corpo, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    ev = EventoAuditoria(ocorrido_em=agora, correlation_id=correlation_id_var.get(), usuario_id=usuario_id, perfil=perfil,
                         acao=acao, recurso=recurso, recurso_id=str(recurso_id) if recurso_id else None, protocolo=protocolo,
                         etapa=etapa, resultado=resultado, versao_artefato=versao_artefato, detalhes=det, ip=ip,
                         hash_anterior=anterior, hash=h)
    db.add(ev)
    db.flush()
    return ev


def verificar_cadeia(db: Session, limite: int = 100_000) -> dict:
    """Recalcula os hashes em ordem e aponta o primeiro elo inconsistente."""
    anterior = None
    total = 0
    for ev in db.scalars(select(EventoAuditoria).order_by(EventoAuditoria.seq).limit(limite)):
        corpo = {"acao": ev.acao, "recurso": ev.recurso, "recurso_id": ev.recurso_id,
                 "usuario_id": str(ev.usuario_id) if ev.usuario_id else None, "protocolo": ev.protocolo, "etapa": ev.etapa,
                 "resultado": ev.resultado, "versao": ev.versao_artefato, "detalhes": ev.detalhes or {},
                 "ocorrido_em": ev.ocorrido_em.astimezone(UTC).isoformat(), "anterior": anterior}
        h = hashlib.sha256(json.dumps(corpo, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
        if ev.hash_anterior != anterior or ev.hash != h:
            return {"integra": False, "eventos_verificados": total, "primeiro_inconsistente": ev.seq}
        anterior = ev.hash
        total += 1
    return {"integra": True, "eventos_verificados": total, "primeiro_inconsistente": None}
