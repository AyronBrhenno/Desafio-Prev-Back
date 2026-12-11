"""Cadastro, versionamento e indexação idempotente do acervo institucional.

Idempotência: (documento, hash do texto) é único → reimportar o mesmo conteúdo não cria versão;
(chunk, modelo) é único → reindexar não duplica embeddings. Uma nova versão desativa a anterior
(`atual=False`) e somente versões atuais são consultadas.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.ai import embeddings
from app.models.acervo import ChunkDocumento, DocumentoAcervo, Embedding, VersaoDocumento
from app.rag.chunking import segmentar
from app.security import injecao
from app.security.pii import contem_cpf, lista_de_pessoas, mascarar_texto

TEXTO_REMOVIDO = "[conteúdo removido: documento com dados pessoais de terceiros — não integra o acervo compartilhado]"
MOTIVO_LISTA = "Lista nominal de pessoas (nomes e CPF parcial) — excluída do acervo compartilhado."

log = logging.getLogger("mtprev.rag.indexador")
CAMPOS_META = ("titulo", "orgao", "tipo_documental", "formato", "url", "pagina_origem", "data_publicacao",
               "data_acesso", "versao_rotulo", "vigencia_inicio", "vigencia_fim", "situacao_vigencia",
               "servicos_relacionados", "finalidade", "caminho_local")


def registrar_documento(db: Session, identificador: str, meta: dict, status_autorizacao: str = "autorizado") -> DocumentoAcervo:
    doc = db.scalar(select(DocumentoAcervo).where(DocumentoAcervo.identificador == identificador))
    if doc is None:
        doc = DocumentoAcervo(identificador=identificador, status_autorizacao=status_autorizacao,
                              **{k: v for k, v in meta.items() if k in CAMPOS_META})
        db.add(doc)
        db.flush()
    else:
        for k, v in meta.items():
            if k in CAMPOS_META and v is not None:
                setattr(doc, k, v)
    return doc


def registrar_versao(db: Session, doc: DocumentoAcervo, texto: str, num_paginas: int | None = None) -> tuple[VersaoDocumento, bool]:
    """Retorna (versão, criada?). Conteúdo idêntico → versão existente (sem duplicação)."""
    h = hashlib.sha256(texto.encode("utf-8")).hexdigest()
    existente = db.scalar(select(VersaoDocumento).where(VersaoDocumento.documento_id == doc.id, VersaoDocumento.hash == h))
    if existente:
        return existente, False
    if lista_de_pessoas(texto):
        # Lista nominal (ex.: edital de suspensão com nomes e CPF parcial): nem o texto mascarado é guardado.
        _marcar_pessoal(doc, MOTIVO_LISTA)
        texto = TEXTO_REMOVIDO
    elif contem_cpf(texto):
        # Documentos com dados pessoais não integram o acervo compartilhado (LGPD / minimização).
        _marcar_pessoal(doc, "Contém CPF válido — excluído do acervo compartilhado.", desativar=False)
        texto = mascarar_texto(texto)  # o hash permanece o do original (idempotência); o texto claro não é armazenado
    db.execute(update(VersaoDocumento).where(VersaoDocumento.documento_id == doc.id).values(atual=False))
    numero = (max((v.numero for v in doc.versoes), default=0)) + 1
    v = VersaoDocumento(documento_id=doc.id, numero=numero, hash=h, texto=texto, num_paginas=num_paginas, atual=True)
    db.add(v)
    db.flush()
    return v, True


def _marcar_pessoal(doc: DocumentoAcervo, motivo: str, desativar: bool = True) -> None:
    doc.contem_dados_pessoais = True
    doc.status_autorizacao = "nao_autorizado"
    doc.motivo_desativacao = motivo
    if desativar:
        doc.ativo = False


def expurgar_dados_pessoais(db: Session, doc: DocumentoAcervo, motivo: str = MOTIVO_LISTA) -> int:
    """Retira do acervo um documento já indexado com dados pessoais: apaga vetores, trechos e o texto guardado."""
    _marcar_pessoal(doc, motivo)
    ids = select(ChunkDocumento.id).where(ChunkDocumento.documento_id == doc.id)
    db.execute(delete(Embedding).where(Embedding.chunk_id.in_(ids)))
    n = db.execute(delete(ChunkDocumento).where(ChunkDocumento.documento_id == doc.id)).rowcount or 0
    db.execute(update(VersaoDocumento).where(VersaoDocumento.documento_id == doc.id)
               .values(texto=TEXTO_REMOVIDO, status_indexacao="erro", erro=motivo))
    db.flush()
    log.warning("documento %s expurgado do acervo (%s trechos): %s", doc.identificador, n, motivo)
    return n


def indexar_versao(db: Session, versao: VersaoDocumento, lote: int = 64) -> dict:
    modelo = embeddings.nome_modelo()
    doc = db.get(DocumentoAcervo, versao.documento_id)
    if doc is None or doc.status_autorizacao != "autorizado" or not doc.ativo:
        versao.status_indexacao = "erro"
        versao.erro = "Documento não autorizado ou inativo: indexação bloqueada."
        return {"indexados": 0, "bloqueado": True}
    versao.status_indexacao = "indexando"
    chunks = db.scalars(select(ChunkDocumento).where(ChunkDocumento.versao_id == versao.id).order_by(ChunkDocumento.ordem)).all()
    if not chunks:
        for c in segmentar(versao.texto):
            db.add(ChunkDocumento(versao_id=versao.id, documento_id=versao.documento_id, ordem=c.ordem, pagina=c.pagina,
                                  secao=c.secao, texto=c.texto, hash=hashlib.sha256(c.texto.encode()).hexdigest(),
                                  suspeito_injecao=injecao.suspeito(c.texto)))
        db.flush()
        chunks = db.scalars(select(ChunkDocumento).where(ChunkDocumento.versao_id == versao.id).order_by(ChunkDocumento.ordem)).all()
    ja = set(db.scalars(select(Embedding.chunk_id).join(ChunkDocumento).where(
        ChunkDocumento.versao_id == versao.id, Embedding.modelo == modelo)).all())
    faltantes = [c for c in chunks if c.id not in ja]
    for i in range(0, len(faltantes), lote):
        grupo = faltantes[i:i + lote]
        vetores = embeddings.gerar([f"{doc.titulo}\n{c.texto}" for c in grupo])
        for c, vet in zip(grupo, vetores, strict=True):
            db.add(Embedding(chunk_id=c.id, modelo=modelo, dimensao=len(vet), vetor=vet))
        db.flush()
    versao.status_indexacao = "indexada"
    versao.modelo_embeddings = modelo
    versao.indexada_em = datetime.now(UTC)
    versao.erro = None
    return {"chunks": len(chunks), "embeddings_novos": len(faltantes), "modelo": modelo,
            "suspeitos_injecao": sum(1 for c in chunks if c.suspeito_injecao)}


def desativar(db: Session, doc: DocumentoAcervo, motivo: str, excluir: bool = False) -> None:
    doc.ativo = False
    doc.motivo_desativacao = motivo
    if excluir:
        doc.status_autorizacao = "excluido"
