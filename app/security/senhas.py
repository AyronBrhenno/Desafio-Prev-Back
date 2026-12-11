"""Hash de senhas com Argon2id (argon2-cffi, parâmetros RFC 9106 de baixa memória)."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.profiles import RFC_9106_LOW_MEMORY

_hasher = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)  # Argon2id


def gerar_hash(senha: str) -> str:
    return _hasher.hash(senha)


def verificar(senha: str, hash_armazenado: str) -> bool:
    try:
        return _hasher.verify(hash_armazenado, senha)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def precisa_rehash(hash_armazenado: str) -> bool:
    return _hasher.check_needs_rehash(hash_armazenado)


def validar_forca(senha: str) -> list[str]:
    problemas = []
    if len(senha) < 10:
        problemas.append("A senha deve ter pelo menos 10 caracteres.")
    if not any(c.isdigit() for c in senha):
        problemas.append("A senha deve conter pelo menos um número.")
    if not any(c.isalpha() for c in senha):
        problemas.append("A senha deve conter pelo menos uma letra.")
    return problemas
