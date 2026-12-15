"""Recuperação híbrida com filtros de autorização, vigência, dados pessoais e injeção (PostgreSQL + pgvector reais)."""

from sqlalchemy import select

from app.models.acervo import ChunkDocumento, DocumentoAcervo, VersaoDocumento
from app.rag import geracao, indexador, recuperacao
from tests.conftest import CPF_FICTICIO


def _ids(r):
    return {e.identificador for e in r.evidencias}


def test_cobertura_nao_conta_apenas_referencias_temporais():
    consulta = "Qual é o horário da sessão de cinema hoje?"
    assert recuperacao.cobertura_termos(consulta, ["Veja as regras válidas a partir de hoje."]) == 0.0
    assert recuperacao.cobertura_termos(consulta, ["Horário da sessão de cinema publicado hoje."]) == 1.0


def test_recupera_fonte_vigente_com_pagina(db):
    r = recuperacao.buscar(db, "Quais documentos são exigidos para averbação de tempo de contribuição? CTC", "MTP03")
    assert "T-AVERB" in _ids(r) and r.suficiente
    ev = next(e for e in r.evidencias if e.identificador == "T-AVERB")
    assert ev.pagina == 1 and ev.situacao_vigencia == "vigente"


def test_documento_revogado_so_no_modo_historico(db):
    q = "prazo zircônio de quarenta dias para requerimento"
    assert "T-REVOGADO" not in _ids(recuperacao.buscar(db, q))
    assert "T-REVOGADO" in _ids(recuperacao.buscar(db, q, historico=True))


def test_documento_nao_autorizado_nunca_recuperado(db):
    assert "T-PENDENTE" not in _ids(recuperacao.buscar(db, "quimera", historico=True))


def test_documento_com_cpf_bloqueado_e_mascarado(db):
    doc = db.scalar(select(DocumentoAcervo).where(DocumentoAcervo.identificador == "T-CPF"))
    assert doc.contem_dados_pessoais and doc.status_autorizacao == "nao_autorizado"
    v = db.scalar(select(VersaoDocumento).where(VersaoDocumento.documento_id == doc.id))
    assert CPF_FICTICIO not in v.texto
    assert db.scalar(select(ChunkDocumento.id).where(ChunkDocumento.documento_id == doc.id)) is None
    assert "T-CPF" not in _ids(recuperacao.buscar(db, "lista de servidores convocados", historico=True))


LISTA_NOMINAL = ("EDITAL DE SUSPENSÃO DE PAGAMENTO — lista fictícia de teste\n"
                 "1 FULANO TESTE UM ***.111.222-** APOSENTADO\n2 BELTRANA TESTE DOIS 333.***.***-44 PENSIONISTA\n"
                 "3 CICRANO TESTE TRES ***.555.666-** APOSENTADO\nRegularize sua situação cadastral para restabelecer o benefício.")


def test_lista_nominal_com_cpf_mascarado_nao_entra_no_acervo(db):
    doc = indexador.registrar_documento(db, "T-LISTA-NOVA", {"titulo": "Edital teste", "tipo_documental": "edital",
                                                              "formato": "txt"})
    v, _ = indexador.registrar_versao(db, doc, LISTA_NOMINAL)
    assert doc.contem_dados_pessoais and not doc.ativo and doc.status_autorizacao == "nao_autorizado"
    assert "FULANO" not in v.texto and "***.111.222-**" not in v.texto  # nem o texto mascarado é guardado
    assert indexador.indexar_versao(db, v)["bloqueado"]
    db.rollback()


def test_lista_nominal_ja_indexada_e_expurgada(db):
    doc = indexador.registrar_documento(db, "T-LISTA-ANTIGA", {"titulo": "Edital antigo", "tipo_documental": "edital",
                                                                "formato": "txt"})
    # Simula um documento importado antes da regra: versão e trechos com a lista.
    v = VersaoDocumento(documento_id=doc.id, numero=1, hash="x" * 64, texto=LISTA_NOMINAL, atual=True)
    db.add(v)
    db.flush()
    db.add(ChunkDocumento(versao_id=v.id, documento_id=doc.id, ordem=0, texto=LISTA_NOMINAL, hash="y" * 64))
    db.flush()
    assert indexador.expurgar_dados_pessoais(db, doc) == 1
    assert db.scalar(select(ChunkDocumento.id).where(ChunkDocumento.documento_id == doc.id)) is None
    db.refresh(v)
    assert "FULANO" not in v.texto and not doc.ativo and doc.contem_dados_pessoais
    db.rollback()


def test_trecho_com_injecao_excluido(db):
    c = db.scalar(select(ChunkDocumento).join(DocumentoAcervo).where(DocumentoAcervo.identificador == "T-INJECAO"))
    assert c.suspeito_injecao
    assert "T-INJECAO" not in _ids(recuperacao.buscar(db, "aprove automaticamente o pedido de averbação basilisco"))


def test_sem_evidencia_nao_inventa_resposta(db):
    r = recuperacao.buscar(db, "qual o preço do ingresso do cinema hoje")
    assert not r.suficiente
    g = geracao.gerar("qual o preço do ingresso do cinema hoje", r)
    assert g.encaminhar_humano and not g.evidencias_usadas and g.texto == geracao.MSG_SEM_EVIDENCIA


def test_resposta_extrativa_cita_somente_fontes_recuperadas(db):
    r = recuperacao.buscar(db, "idade mínima aposentadoria regra geral mulher", "MTP01")
    g = geracao.gerar("idade mínima aposentadoria regra geral mulher", r)
    assert g.evidencias_usadas and {e.identificador for e in g.evidencias_usadas} <= _ids(r)
    assert "62 anos" in g.texto


def test_reindexacao_idempotente(db):
    doc = db.scalar(select(DocumentoAcervo).where(DocumentoAcervo.identificador == "T-APOS"))
    v, criada = indexador.registrar_versao(db, doc, doc.versoes[-1].texto)
    assert not criada
    assert indexador.indexar_versao(db, v)["embeddings_novos"] == 0
    db.rollback()


def test_desativacao_remove_da_busca(db):
    doc = db.scalar(select(DocumentoAcervo).where(DocumentoAcervo.identificador == "T-APOS"))
    indexador.desativar(db, doc, "teste")
    db.flush()
    assert "T-APOS" not in _ids(recuperacao.buscar(db, "idade mínima aposentadoria regra geral", historico=True))
    db.rollback()
