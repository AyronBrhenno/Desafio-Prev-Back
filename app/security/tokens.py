"""JWT de acesso (curta duração, enviado no header Authorization) e refresh opaco rotativo.

Decisão: o access token fica apenas em memória no frontend; o refresh token é um valor aleatório
enviado em cookie HttpOnly + SameSite=Strict, restrito ao caminho /api/v1/auth. Somente o hash
SHA-256 do refresh é persistido. Reuso de refresh já rotacionado revoga toda a família (detecção de roubo).
Como as chamadas autenticadas usam header Bearer (não cookie), não há superfície de CSRF nelas;
os endpoints de cookie (refresh/logout) exigem o header X-Requested-With, que formulários cross-site não enviam.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import get_settings


def criar_access_token(usuario_id: uuid.UUID, perfis: list[str]) -> tuple[str, int]:
    s = get_settings()
    agora = datetime.now(UTC)
    exp = agora + timedelta(minutes=s.access_token_minutos)
    payload = {"sub": str(usuario_id), "perfis": perfis, "iat": agora, "exp": exp, "jti": uuid.uuid4().hex, "typ": "access"}
    return jwt.encode(payload, s.jwt_segredo, algorithm=s.jwt_algoritmo), s.access_token_minutos * 60


def decodificar_access_token(token: str) -> dict:
    s = get_settings()
    dados = jwt.decode(token, s.jwt_segredo, algorithms=[s.jwt_algoritmo], options={"require": ["exp", "sub"]})
    if dados.get("typ") != "access":
        raise jwt.InvalidTokenError("tipo de token inválido")
    return dados


def novo_refresh_token() -> tuple[str, str]:
    valor = secrets.token_urlsafe(48)
    return valor, hash_refresh(valor)


def hash_refresh(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def expiracao_refresh() -> datetime:
    return datetime.now(UTC) + timedelta(days=get_settings().refresh_token_dias)
