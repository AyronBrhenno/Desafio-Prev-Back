"""Controle do modo banca: somente gestor, ambiente acadêmico e dados predefinidos fictícios."""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import AcessoNegado, Conflito
from app.models.inteligencia import DemoExecucao
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import demonstracao_ai as svc

router = APIRouter(prefix="/agente/command-center/demonstracoes", tags=["Modo banca"])


@router.get("")
def listar(ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    habilitado = True
    try:
        svc.exigir_ambiente()
    except AcessoNegado:
        habilitado = False
    itens = db.scalars(select(DemoExecucao).where(DemoExecucao.gestor_id == ator.usuario_id)
        .order_by(DemoExecucao.criado_em.desc()).limit(14)).all() if habilitado else []
    return {"habilitado": habilitado, "cenarios": svc.catalogo(), "execucoes": [svc.serializar(db, d) for d in itens],
            "conta_cidadao": "diego@demo.mtprev.example", "dados_ficticios": True}


class DemoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cenario: Literal[1, 2, 3, 4, 5, 6, 7]
    chave_idempotencia: str = Field(min_length=8, max_length=80)


def despachar(ident):
    from app.workers.tasks import demonstracao_ai
    demonstracao_ai.delay(str(ident))


@router.post("", status_code=202)
def iniciar(dados: DemoIn, ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    d = svc.iniciar(db, ator, dados.cenario, dados.chave_idempotencia)
    db.commit()
    if d.estado == "pendente":
        despachar(d.id)
    db.refresh(d)
    return svc.serializar(db, d)


@router.post("/{ident}/retomar", status_code=202)
def retomar(ident: uuid.UUID, ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    d = svc.obter(db, ator, ident, bloquear=True)
    if d.estado not in ("falha", "pendente") or d.tentativas >= 3:
        raise Conflito("Esta demonstração não precisa ou não permite outra tentativa.")
    d.estado = "pendente"
    db.commit()
    despachar(d.id)
    db.refresh(d)
    return svc.serializar(db, d)


@router.post("/{ident}/complementar", status_code=202)
def complementar(ident: uuid.UUID, ator: Ator = Depends(exigir(P.PROCESSAMENTO_MONITORAR)), db: Session = Depends(get_db)):
    d = svc.obter(db, ator, ident, bloquear=True)
    if not svc.serializar(db, d)["pode_complementar"]:
        raise Conflito("A demonstração não aguarda complementação documental.")
    # Executar uma única vez mesmo com clique/requisição repetida.
    d.estado = "pendente_complementacao"
    db.commit()
    from app.workers.tasks import demonstracao_ai
    demonstracao_ai.delay(str(d.id), complementar=True)
    db.refresh(d)
    return svc.serializar(db, d)
