"""Cadastro, indexação e consulta do acervo institucional."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import Conflito, ErroAplicacao, NaoEncontrado
from app.models.acervo import ChunkDocumento, DocumentoAcervo, VersaoDocumento
from app.rag import indexador, recuperacao
from app.schemas.acervo import AcervoOut, AcervoUpdate, DesativarIn
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria

router = APIRouter(prefix="/acervo", tags=["Acervo institucional"])


@router.get("/documentos")
def listar_acervo(busca: str | None = Query(default=None, max_length=100), status: str | None = None, servico: str | None = None,
                  pagina: int = Query(default=1, ge=1), tamanho: int = Query(default=30, ge=1, le=100),
                  _: Ator = Depends(exigir(P.ACERVO_LER)), db: Session = Depends(get_db)):
    stmt = select(DocumentoAcervo)
    if busca:
        stmt = stmt.where(DocumentoAcervo.titulo.ilike(f"%{busca}%") | DocumentoAcervo.identificador.ilike(f"%{busca}%"))
    if status:
        stmt = stmt.where(DocumentoAcervo.status_autorizacao == status)
    if servico:
        stmt = stmt.where(DocumentoAcervo.servicos_relacionados.any(servico))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(stmt.order_by(DocumentoAcervo.identificador).offset((pagina - 1) * tamanho).limit(tamanho)).all()
    resumo = dict(db.execute(select(DocumentoAcervo.status_autorizacao, func.count()).group_by(DocumentoAcervo.status_autorizacao)).all())
    chunks = db.scalar(select(func.count()).select_from(ChunkDocumento))
    return {"itens": [AcervoOut.model_validate(d).model_dump(mode="json") for d in docs], "total": total, "pagina": pagina,
            "tamanho": tamanho, "resumo": {"por_status": resumo, "chunks": chunks}}


@router.post("/documentos", response_model=AcervoOut, status_code=201, summary="Cadastra fonte autorizada (texto já extraído)")
def cadastrar_acervo(dados: dict, ator: Ator = Depends(exigir(P.ACERVO_GERENCIAR)), db: Session = Depends(get_db)):
    obrig = ["identificador", "titulo", "tipo_documental", "formato", "texto"]
    if any(not dados.get(k) for k in obrig):
        raise ErroAplicacao(f"Campos obrigatórios: {', '.join(obrig)}.")
    meta = {k: v for k, v in dados.items() if k in indexador.CAMPOS_META}
    meta.setdefault("data_acesso", date.today())
    doc = indexador.registrar_documento(db, str(dados["identificador"])[:80], meta, status_autorizacao="pendente")
    doc.cadastrado_por_id = ator.usuario_id
    indexador.registrar_versao(db, doc, str(dados["texto"]))
    auditoria.registrar(db, "acervo.cadastrado", "documento_acervo", doc.id, usuario_id=ator.usuario_id)
    db.commit()
    return doc


@router.patch("/documentos/{doc_id}", response_model=AcervoOut, summary="Atualiza vigência/autorização/serviços")
def atualizar_acervo(doc_id: uuid.UUID, dados: AcervoUpdate, ator: Ator = Depends(exigir(P.ACERVO_GERENCIAR)), db: Session = Depends(get_db)):
    doc = db.get(DocumentoAcervo, doc_id) or (_ for _ in ()).throw(NaoEncontrado("Documento não encontrado."))
    if dados.status_autorizacao == "autorizado" and doc.contem_dados_pessoais:
        raise Conflito("Documento com dados pessoais não pode integrar o acervo compartilhado.")
    for k, v in dados.model_dump(exclude_none=True).items():
        setattr(doc, k, v)
    auditoria.registrar(db, "acervo.atualizado", "documento_acervo", doc.id, usuario_id=ator.usuario_id, detalhes=dados.model_dump(exclude_none=True))
    db.commit()
    return doc


@router.post("/documentos/{doc_id}/indexar", summary="Indexa a versão atual (idempotente)")
def indexar(doc_id: uuid.UUID, ator: Ator = Depends(exigir(P.ACERVO_GERENCIAR)), db: Session = Depends(get_db)):
    v = db.scalar(select(VersaoDocumento).where(VersaoDocumento.documento_id == doc_id, VersaoDocumento.atual))
    if v is None:
        raise NaoEncontrado("Documento sem versão.")
    r = indexador.indexar_versao(db, v)
    auditoria.registrar(db, "acervo.indexado", "documento_acervo", doc_id, usuario_id=ator.usuario_id, detalhes=r)
    db.commit()
    return r


@router.post("/documentos/{doc_id}/desativar", response_model=AcervoOut)
def desativar(doc_id: uuid.UUID, dados: DesativarIn, ator: Ator = Depends(exigir(P.ACERVO_GERENCIAR)), db: Session = Depends(get_db)):
    doc = db.get(DocumentoAcervo, doc_id)
    if doc is None:
        raise NaoEncontrado("Documento não encontrado.")
    indexador.desativar(db, doc, dados.motivo, dados.excluir)
    auditoria.registrar(db, "acervo.desativado", "documento_acervo", doc.id, usuario_id=ator.usuario_id,
                        detalhes={"motivo": dados.motivo, "excluir": dados.excluir})
    db.commit()
    return doc


@router.get("/busca", summary="Testa a recuperação (trechos e pontuações)")
def testar_busca(q: str = Query(min_length=3, max_length=300), servico: str | None = None, historico: bool = False,
                 _: Ator = Depends(exigir(P.ACERVO_LER)), db: Session = Depends(get_db)):
    return recuperacao.buscar(db, q, servico, historico=historico).to_dict()
