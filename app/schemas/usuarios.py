from __future__ import annotations

import uuid

from pydantic import BaseModel, EmailStr, Field

from app.schemas.comum import Orm
from app.security.rbac import Perfil


class LoginIn(BaseModel):
    email: EmailStr
    senha: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expira_em_segundos: int


class UsuarioOut(Orm):
    id: uuid.UUID
    nome: str
    email: str
    perfis: list[str] = Field(validation_alias="codigos_perfis")
    ativo: bool
    preferencias: dict | None = None


class MeOut(UsuarioOut):
    permissoes: list[str]


class CadastroIn(BaseModel):
    nome: str = Field(min_length=3, max_length=160)
    email: EmailStr
    senha: str = Field(min_length=10, max_length=200)
    aceite_privacidade: bool


class RecuperarIn(BaseModel):
    email: EmailStr


class RedefinirIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    nova_senha: str = Field(min_length=10, max_length=200)


class PreferenciasIn(BaseModel):
    tamanho_fonte: int | None = Field(default=None, ge=80, le=200)
    alto_contraste: bool | None = None
    tema_escuro: bool | None = None


class UsuarioAdminIn(BaseModel):
    nome: str = Field(min_length=3, max_length=160)
    email: EmailStr
    senha: str = Field(min_length=10, max_length=200)
    perfis: list[Perfil] = Field(min_length=1, max_length=1)


class UsuarioAdminUpdate(BaseModel):
    perfis: list[Perfil] | None = Field(default=None, min_length=1, max_length=1)
    ativo: bool | None = None
