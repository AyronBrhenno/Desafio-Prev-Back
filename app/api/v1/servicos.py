"""Catálogo de serviços públicos."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import NaoEncontrado
from app.models.operacional import Servico
from app.rules import catalogo
from app.schemas.servicos import ServicoOut

router = APIRouter(prefix="/servicos", tags=["Serviços"])


def _servico_out(s: Servico) -> ServicoOut:
    cfg = catalogo.servico(s.codigo) or {}
    docs = [{**d, "rotulo": catalogo.rotulo_tipo(d["tipo"])} for d in s.documentos_exigidos]
    return ServicoOut.model_validate({**{c: getattr(s, c) for c in ServicoOut.model_fields if hasattr(s, c)},
                                      "documentos_exigidos": docs, "gera_protocolo": cfg.get("gera_protocolo", True)})


@router.get("", response_model=list[ServicoOut], summary="Catálogo de serviços (público)")
def listar_servicos(busca: str | None = Query(default=None, max_length=100), db: Session = Depends(get_db)):
    itens = db.scalars(select(Servico).where(Servico.disponibilidade != "indisponivel").order_by(Servico.codigo)).all()
    if busca:
        b = catalogo.normalizar(busca)
        itens = [s for s in itens if b in catalogo.normalizar(f"{s.nome} {s.descricao} {' '.join(s.palavras_chave)}")]
    return [_servico_out(s) for s in itens]


@router.get("/{codigo}", response_model=ServicoOut)
def obter_servico(codigo: str, db: Session = Depends(get_db)):
    s = db.scalar(select(Servico).where(Servico.codigo == codigo.upper()))
    if not s:
        raise NaoEncontrado("Serviço não encontrado.")
    return _servico_out(s)
