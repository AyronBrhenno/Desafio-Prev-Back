"""Contexto do ator autenticado, repassado às camadas de serviço (autorização no servidor, nunca pelo modelo)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from app.core.errors import AcessoNegado
from app.security.rbac import P, Perfil, permissoes_de


@dataclass(frozen=True)
class Ator:
    usuario_id: uuid.UUID | None
    perfis: tuple[str, ...]
    ip: str | None = None
    nome: str | None = None
    permissoes: frozenset[str] = field(default_factory=frozenset)

    @staticmethod
    def de(usuario_id: uuid.UUID | None, perfis: list[str], ip: str | None = None, nome: str | None = None) -> Ator:
        return Ator(usuario_id, tuple(sorted(perfis)), ip, nome, frozenset(permissoes_de(perfis)))

    @staticmethod
    def sistema(papel: str = "agente") -> Ator:
        return Ator(None, (papel.upper(),), None, papel, frozenset())

    @property
    def eh_sistema(self) -> bool:
        return self.usuario_id is None

    @property
    def perfil_principal(self) -> str:
        ordem = [Perfil.GESTOR, Perfil.CIDADAO]
        for p in ordem:
            if p.value in self.perfis:
                return p.value
        return self.perfis[0] if self.perfis else "SISTEMA"

    def tem(self, permissao: P | str) -> bool:
        return str(permissao) in self.permissoes

    def exigir(self, permissao: P | str) -> None:
        if not self.tem(permissao):
            raise AcessoNegado("Você não tem permissão para esta operação.", {"permissao": str(permissao)})
