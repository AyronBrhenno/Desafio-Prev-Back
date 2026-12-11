"""Administração de usuários, parâmetros e tarefas."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import Conflito, ErroAplicacao, NaoEncontrado
from app.models.operacional import ParametroAplicacao, Servico, TarefaProcessamento
from app.models.usuarios import Perfil, Usuario
from app.schemas.servicos import ServicoUpdate
from app.schemas.usuarios import UsuarioAdminIn, UsuarioAdminUpdate, UsuarioOut
from app.security import senhas
from app.security.contexto import Ator
from app.security.rbac import P
from app.security.rbac import Perfil as PerfilEnum
from app.services import auditoria

router = APIRouter(prefix="/admin", tags=["Administração"])


@router.get("/usuarios", response_model=list[UsuarioOut])
def usuarios(_: Ator = Depends(exigir(P.USUARIO_GERENCIAR)), db: Session = Depends(get_db)):
    return db.scalars(select(Usuario).order_by(Usuario.nome)).all()


@router.post("/usuarios", response_model=UsuarioOut, status_code=201)
def criar_usuario(dados: UsuarioAdminIn, ator: Ator = Depends(exigir(P.USUARIO_GERENCIAR)), db: Session = Depends(get_db)):
    if db.scalar(select(Usuario.id).where(Usuario.email == dados.email.lower())):
        raise Conflito("E-mail já cadastrado.")
    if p := senhas.validar_forca(dados.senha):
        raise ErroAplicacao("Senha fraca.", {"problemas": p})
    perfis = _perfis(db, dados.perfis)
    u = Usuario(nome=dados.nome, email=dados.email.lower(), senha_hash=senhas.gerar_hash(dados.senha), perfis=perfis)
    db.add(u)
    db.flush()
    auditoria.registrar(db, "usuario.criado_admin", "usuario", u.id, usuario_id=ator.usuario_id, detalhes={"perfis": dados.perfis})
    db.commit()
    return u


def _perfis(db: Session, codigos: list[str]) -> list[Perfil]:
    validos = {p.value for p in PerfilEnum}
    if len(codigos) != 1 or any(c not in validos for c in codigos):
        raise ErroAplicacao(f"Selecione um perfil: {sorted(validos)}.")
    perfis = list(db.scalars(select(Perfil).where(Perfil.codigo.in_(codigos))).all())
    if len(perfis) != 1:
        raise ErroAplicacao("Perfil não configurado no banco. Execute a carga inicial.")
    return perfis


@router.patch("/usuarios/{usuario_id}", response_model=UsuarioOut)
def atualizar_usuario(usuario_id: uuid.UUID, dados: UsuarioAdminUpdate, ator: Ator = Depends(exigir(P.USUARIO_GERENCIAR)),
                      db: Session = Depends(get_db)):
    u = db.get(Usuario, usuario_id)
    if u is None:
        raise NaoEncontrado("Usuário não encontrado.")
    if u.id == ator.usuario_id and dados.ativo is False:
        raise Conflito("Você não pode desativar o próprio usuário.")
    if u.id == ator.usuario_id and dados.perfis is not None and dados.perfis != [PerfilEnum.GESTOR]:
        raise Conflito("Você não pode remover seu próprio acesso de gestor.")
    if dados.perfis is not None:
        u.perfis = _perfis(db, dados.perfis)
    if dados.ativo is not None:
        u.ativo = dados.ativo
    auditoria.registrar(db, "usuario.atualizado_admin", "usuario", u.id, usuario_id=ator.usuario_id, detalhes=dados.model_dump(exclude_none=True))
    db.commit()
    return u


@router.patch("/servicos/{codigo}", summary="Configura disponibilidade/descrição do serviço")
def configurar_servico(codigo: str, dados: ServicoUpdate, ator: Ator = Depends(exigir(P.SERVICO_CONFIGURAR)), db: Session = Depends(get_db)):
    s = db.scalar(select(Servico).where(Servico.codigo == codigo.upper()))
    if s is None:
        raise NaoEncontrado("Serviço não encontrado.")
    for k, v in dados.model_dump(exclude_none=True).items():
        setattr(s, k, v)
    auditoria.registrar(db, "servico.configurado", "servico", s.id, usuario_id=ator.usuario_id, detalhes=dados.model_dump(exclude_none=True))
    db.commit()
    return {"codigo": s.codigo, "disponibilidade": s.disponibilidade}


@router.get("/parametros")
def parametros(_: Ator = Depends(exigir(P.PARAMETROS_CONFIGURAR)), db: Session = Depends(get_db)):
    return [{"chave": p.chave, "valor": p.valor, "descricao": p.descricao, "atualizado_em": p.atualizado_em.isoformat()}
            for p in db.scalars(select(ParametroAplicacao).order_by(ParametroAplicacao.chave))]


@router.put("/parametros/{chave}")
def atualizar_parametro(chave: str, valor: dict, ator: Ator = Depends(exigir(P.PARAMETROS_CONFIGURAR)), db: Session = Depends(get_db)):
    p = db.get(ParametroAplicacao, chave)
    if p is None:
        raise NaoEncontrado("Parâmetro não encontrado.")
    p.valor, p.atualizado_por_id = valor, ator.usuario_id
    auditoria.registrar(db, "parametro.atualizado", "parametro", None, usuario_id=ator.usuario_id, detalhes={"chave": chave})
    db.commit()
    return {"chave": chave, "valor": valor}


@router.get("/tarefas", summary="Monitoramento da fila de processamento")
def tarefas(_: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    ts = db.scalars(select(TarefaProcessamento).order_by(TarefaProcessamento.criado_em.desc()).limit(100)).all()
    return [{"id": str(t.id), "tipo": t.tipo, "situacao": t.situacao, "tentativas": t.tentativas, "max_tentativas": t.max_tentativas,
             "ultimo_erro": t.ultimo_erro, "etapa_atual": t.etapa_atual, "criado_em": t.criado_em.isoformat(),
             "concluida_em": t.concluida_em.isoformat() if t.concluida_em else None} for t in ts]


@router.post("/tarefas/retomar", summary="Retoma tarefas pendentes/travadas")
def retomar(ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    from app.workers import fila

    ids = fila.retomar()
    auditoria.registrar(db, "tarefas.retomadas", "tarefa", None, usuario_id=ator.usuario_id, detalhes={"quantidade": len(ids)})
    db.commit()
    return {"retomadas": ids}
