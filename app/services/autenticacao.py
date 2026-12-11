"""Login, rotação/revogação de refresh tokens, cadastro acadêmico e recuperação de senha."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflito, ErroAplicacao, NaoAutorizado
from app.models.usuarios import Perfil, RefreshToken, TokenRecuperacaoSenha, Usuario
from app.security import ratelimit, senhas, tokens
from app.services import auditoria

_HASH_FALSO = senhas.gerar_hash("senha-inexistente-para-tempo-constante")


def login(db: Session, email: str, senha: str, ip: str | None) -> tuple[Usuario, str, int, str]:
    s = get_settings()
    email = email.strip().lower()
    ratelimit.verificar(f"login:{ip}:{email}", s.rate_limit_login_por_minuto)
    u = db.scalar(select(Usuario).where(Usuario.email == email))
    ok = senhas.verificar(senha, u.senha_hash if u else _HASH_FALSO)  # tempo constante p/ e-mails inexistentes
    if not u or not ok or not u.ativo:
        auditoria.registrar(db, "auth.login_falhou", "usuario", u.id if u else None, resultado="falha", ip=ip,
                            detalhes={"motivo": "credenciais" if not (u and not u.ativo) else "inativo"})
        db.commit()
        from app.services.telemetria import emitir
        emitir("SECURITY_ALERT", {"categoria": "autenticacao", "motivo": "credenciais_invalidas", "estado": "bloqueado"})
        raise NaoAutorizado("E-mail ou senha inválidos.")
    if senhas.precisa_rehash(u.senha_hash):
        u.senha_hash = senhas.gerar_hash(senha)
    u.ultimo_login_em = datetime.now(UTC)
    access, exp = tokens.criar_access_token(u.id, u.codigos_perfis)
    refresh = _emitir_refresh(db, u.id, uuid.uuid4())
    auditoria.registrar(db, "auth.login", "usuario", u.id, usuario_id=u.id, perfil=",".join(u.codigos_perfis), ip=ip)
    return u, access, exp, refresh


def _emitir_refresh(db: Session, usuario_id: uuid.UUID, familia: uuid.UUID) -> str:
    valor, h = tokens.novo_refresh_token()
    db.add(RefreshToken(usuario_id=usuario_id, token_hash=h, familia=familia, expira_em=tokens.expiracao_refresh()))
    db.flush()
    return valor


def renovar(db: Session, valor: str | None, ip: str | None) -> tuple[Usuario, str, int, str]:
    if not valor:
        raise NaoAutorizado("Sessão expirada. Entre novamente.")
    rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == tokens.hash_refresh(valor)).with_for_update())
    agora = datetime.now(UTC)
    if rt is None:
        raise NaoAutorizado("Sessão inválida. Entre novamente.")
    if rt.revogado_em is not None:
        # Reuso de token já rotacionado → possível roubo: revoga toda a família.
        db.execute(update(RefreshToken).where(RefreshToken.familia == rt.familia, RefreshToken.revogado_em.is_(None))
                   .values(revogado_em=agora))
        auditoria.registrar(db, "auth.refresh_reutilizado", "usuario", rt.usuario_id, usuario_id=rt.usuario_id, resultado="falha", ip=ip)
        db.commit()
        raise NaoAutorizado("Sessão revogada por segurança. Entre novamente.")
    if rt.expira_em < agora:
        raise NaoAutorizado("Sessão expirada. Entre novamente.")
    u = db.get(Usuario, rt.usuario_id)
    if u is None or not u.ativo:
        raise NaoAutorizado("Usuário inativo.")
    novo = _emitir_refresh(db, u.id, rt.familia)
    rt.revogado_em = agora
    rt.substituido_por = db.scalar(select(RefreshToken.id).where(RefreshToken.token_hash == tokens.hash_refresh(novo)))
    access, exp = tokens.criar_access_token(u.id, u.codigos_perfis)
    return u, access, exp, novo


def logout(db: Session, valor: str | None, ip: str | None) -> None:
    if not valor:
        return
    rt = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == tokens.hash_refresh(valor)))
    if rt:
        db.execute(update(RefreshToken).where(RefreshToken.familia == rt.familia, RefreshToken.revogado_em.is_(None))
                   .values(revogado_em=datetime.now(UTC)))
        auditoria.registrar(db, "auth.logout", "usuario", rt.usuario_id, usuario_id=rt.usuario_id, ip=ip)


def cadastrar(db: Session, nome: str, email: str, senha: str, aceite: bool, ip: str | None) -> Usuario:
    """Cadastro acadêmico: sempre Cidadão; somente o gestor pode alterar o perfil pelo painel."""
    ratelimit.verificar(f"cadastro:{ip}", 5)
    if not aceite:
        raise ErroAplicacao("É necessário aceitar a política de privacidade.")
    problemas = senhas.validar_forca(senha)
    if problemas:
        raise ErroAplicacao("Senha fraca.", {"problemas": problemas})
    email = email.strip().lower()
    if db.scalar(select(Usuario.id).where(Usuario.email == email)):
        raise Conflito("Já existe cadastro com este e-mail.")
    perfil = db.scalar(select(Perfil).where(Perfil.codigo == "CIDADAO"))
    u = Usuario(nome=nome.strip(), email=email, senha_hash=senhas.gerar_hash(senha), perfis=[perfil],
                preferencias={"aceite_privacidade_em": datetime.now(UTC).isoformat()})
    db.add(u)
    db.flush()
    auditoria.registrar(db, "usuario.cadastro", "usuario", u.id, usuario_id=u.id, perfil="CIDADAO", ip=ip)
    return u


def solicitar_recuperacao(db: Session, email: str, ip: str | None) -> str | None:
    """Retorna o token somente para exibição em ambiente de demonstração (não há envio de e-mail no protótipo)."""
    ratelimit.verificar(f"recuperacao:{ip}", 5)
    u = db.scalar(select(Usuario).where(Usuario.email == email.strip().lower(), Usuario.ativo))
    if not u:
        return None
    valor = secrets.token_urlsafe(32)
    db.add(TokenRecuperacaoSenha(usuario_id=u.id, token_hash=tokens.hash_refresh(valor),
                                 expira_em=datetime.now(UTC) + timedelta(minutes=30)))
    auditoria.registrar(db, "auth.recuperacao_solicitada", "usuario", u.id, usuario_id=u.id, ip=ip)
    return valor


def redefinir_senha(db: Session, valor: str, nova: str, ip: str | None) -> None:
    problemas = senhas.validar_forca(nova)
    if problemas:
        raise ErroAplicacao("Senha fraca.", {"problemas": problemas})
    t = db.scalar(select(TokenRecuperacaoSenha).where(TokenRecuperacaoSenha.token_hash == tokens.hash_refresh(valor)).with_for_update())
    if t is None or t.usado_em or t.expira_em < datetime.now(UTC):
        raise ErroAplicacao("Link de recuperação inválido ou expirado.")
    u = db.get(Usuario, t.usuario_id)
    u.senha_hash = senhas.gerar_hash(nova)
    t.usado_em = datetime.now(UTC)
    db.execute(update(RefreshToken).where(RefreshToken.usuario_id == u.id, RefreshToken.revogado_em.is_(None))
               .values(revogado_em=datetime.now(UTC)))
    auditoria.registrar(db, "auth.senha_redefinida", "usuario", u.id, usuario_id=u.id, ip=ip)
