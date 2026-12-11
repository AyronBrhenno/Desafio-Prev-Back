from __future__ import annotations

import uuid
from collections.abc import Callable

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AcessoNegado, NaoAutorizado
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.security.rbac import P
from app.security.tokens import decodificar_access_token

bearer = HTTPBearer(auto_error=False)


def ip_cliente(request: Request) -> str | None:
    return request.client.host if request.client else None


def ator_atual(request: Request, cred: HTTPAuthorizationCredentials | None = Depends(bearer),
               db: Session = Depends(get_db)) -> Ator:
    if cred is None or cred.scheme.lower() != "bearer":
        raise NaoAutorizado("Autenticação necessária.")
    try:
        dados = decodificar_access_token(cred.credentials)
    except jwt.ExpiredSignatureError as e:
        raise NaoAutorizado("Sessão expirada.", {"motivo": "token_expirado"}) from e
    except jwt.PyJWTError as e:
        from app.services.telemetria import emitir
        emitir("SECURITY_ALERT", {"categoria": "autenticacao", "motivo": "token_invalido", "estado": "bloqueado"})
        raise NaoAutorizado("Token inválido.") from e
    usuario = db.get(Usuario, uuid.UUID(dados["sub"]))
    if usuario is None or not usuario.ativo:
        raise NaoAutorizado("Usuário inativo ou inexistente.")
    # Perfis SEMPRE vêm do banco (o token não é fonte de autorização).
    return Ator.de(usuario.id, usuario.codigos_perfis, ip_cliente(request), usuario.nome)


def exigir(permissao: P) -> Callable[[Ator], Ator]:
    def _dep(ator: Ator = Depends(ator_atual)) -> Ator:
        try:
            ator.exigir(permissao)
        except AcessoNegado:
            from app.services.telemetria import emitir
            emitir("SECURITY_ALERT", {"categoria": "acesso_indevido", "motivo": "acesso_negado", "estado": "bloqueado"})
            raise
        return ator
    return _dep
