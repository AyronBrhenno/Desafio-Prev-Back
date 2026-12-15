"""Gera os vetores do modelo configurado para o acervo ativo já cadastrado."""

from sqlalchemy import select

from app.ai.embeddings import nome_modelo
from app.core.database import sessao
from app.models.acervo import DocumentoAcervo, VersaoDocumento
from app.rag.indexador import indexar_versao


def main() -> None:
    modelo = nome_modelo()
    with sessao() as db:
        versoes = db.scalars(select(VersaoDocumento.id).join(DocumentoAcervo).where(
            VersaoDocumento.atual, DocumentoAcervo.ativo, DocumentoAcervo.status_autorizacao == "autorizado",
            ~DocumentoAcervo.contem_dados_pessoais,
        ).order_by(DocumentoAcervo.identificador)).all()

    novos = 0
    for numero, ident in enumerate(versoes, 1):
        with sessao() as db:
            versao = db.get(VersaoDocumento, ident)
            if versao and versao.atual and (versao.status_indexacao != "indexada" or versao.modelo_embeddings != modelo):
                novos += indexar_versao(db, versao).get("embeddings_novos", 0)
        if numero % 10 == 0:
            print(f"Modelo {modelo}: {numero}/{len(versoes)} versões verificadas, {novos} vetores novos.", flush=True)
    print(f"Modelo {modelo}: {len(versoes)} versões verificadas, {novos} vetores novos.")


if __name__ == "__main__":
    main()
