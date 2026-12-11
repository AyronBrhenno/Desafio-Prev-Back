from __future__ import annotations

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import ator_atual, ip_cliente
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AcessoNegado
from app.models.usuarios import Usuario
from app.schemas.usuarios import (
    CadastroIn,
    LoginIn,
    MeOut,
    PreferenciasIn,
    RecuperarIn,
    RedefinirIn,
    TokenOut,
    UsuarioOut,
)
from app.security.contexto import Ator
from app.services import autenticacao

router = APIRouter(prefix="/auth", tags=["Autenticação"])
COOKIE = "mtprev_refresh"


def _cookie(resp: Response, valor: str) -> None:
    s = get_settings()
    resp.set_cookie(COOKIE, valor, httponly=True, secure=s.cookie_secure, samesite="strict",
                    max_age=s.refresh_token_dias * 86400, path=f"{s.api_prefixo}/auth")


def _csrf(x_requested_with: str | None) -> None:
    if x_requested_with != "XMLHttpRequest":
        raise AcessoNegado("Cabeçalho anti-CSRF ausente.")


@router.post("/login", response_model=TokenOut, summary="Autentica e emite access token + refresh (cookie HttpOnly)")
def login(dados: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _u, access, exp, refresh = autenticacao.login(db, dados.email, dados.senha, ip_cliente(request))
    db.commit()
    _cookie(response, refresh)
    return TokenOut(access_token=access, expira_em_segundos=exp)


@router.post("/refresh", response_model=TokenOut, summary="Rotaciona o refresh token e emite novo access token")
def refresh(request: Request, response: Response, db: Session = Depends(get_db),
            mtprev_refresh: str | None = Cookie(default=None), x_requested_with: str | None = Header(default=None)):
    _csrf(x_requested_with)
    _u, access, exp, novo = autenticacao.renovar(db, mtprev_refresh, ip_cliente(request))
    db.commit()
    _cookie(response, novo)
    return TokenOut(access_token=access, expira_em_segundos=exp)


@router.post("/logout", status_code=204, summary="Revoga a sessão (família de refresh tokens)")
def logout(request: Request, response: Response, db: Session = Depends(get_db),
           mtprev_refresh: str | None = Cookie(default=None), x_requested_with: str | None = Header(default=None)):
    _csrf(x_requested_with)
    autenticacao.logout(db, mtprev_refresh, ip_cliente(request))
    db.commit()
    response.delete_cookie(COOKIE, path=f"{get_settings().api_prefixo}/auth")
    response.status_code = 204
    return response


@router.get("/me", response_model=MeOut)
def me(ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    u = db.get(Usuario, ator.usuario_id)
    return MeOut.model_validate({**UsuarioOut.model_validate(u).model_dump(), "codigos_perfis": u.codigos_perfis,
                                 "permissoes": sorted(ator.permissoes)})


@router.patch("/me/preferencias", response_model=UsuarioOut, summary="Preferências de acessibilidade")
def preferencias(dados: PreferenciasIn, ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    u = db.get(Usuario, ator.usuario_id)
    u.preferencias = {**(u.preferencias or {}), **dados.model_dump(exclude_none=True)}
    db.commit()
    return u


@router.post("/cadastro", response_model=UsuarioOut, status_code=201, summary="Cadastro acadêmico (perfil cidadão)")
def cadastro(dados: CadastroIn, request: Request, db: Session = Depends(get_db)):
    u = autenticacao.cadastrar(db, dados.nome, dados.email, dados.senha, dados.aceite_privacidade, ip_cliente(request))
    db.commit()
    return u


@router.post("/recuperar-senha", summary="Solicita recuperação de senha")
def recuperar(dados: RecuperarIn, request: Request, db: Session = Depends(get_db)):
    token = autenticacao.solicitar_recuperacao(db, dados.email, ip_cliente(request))
    db.commit()
    corpo = {"mensagem": "Se o e-mail estiver cadastrado, as instruções de recuperação foram geradas."}
    if token and get_settings().ambiente != "producao":
        corpo["token_demonstracao"] = token
        corpo["aviso"] = ("O protótipo não envia e-mails. Em ambiente de demonstração o token é exibido aqui; "
                          "em produção seria enviado ao e-mail cadastrado.")
    return corpo


@router.post("/redefinir-senha", status_code=204)
def redefinir(dados: RedefinirIn, request: Request, response: Response, db: Session = Depends(get_db)):
    autenticacao.redefinir_senha(db, dados.token, dados.nova_senha, ip_cliente(request))
    db.commit()
    response.status_code = 204
    return response
