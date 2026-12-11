"""Administração, acervo, auditoria, monitoramento do agente e ciclo de relatórios."""

import uuid

from tests.test_api import _criar


def test_gestor_gerencia_usuarios_e_pode_decidir(como):
    adm = como("gestor")
    email = f"analista{uuid.uuid4().hex[:6]}@demo.mtprev.example"
    r = adm.post("/admin/usuarios", json={"nome": "Analista Fictício", "email": email, "senha": "Analista12345", "perfis": ["GESTOR"]})
    assert r.status_code == 201, r.text
    uid = r.json()["id"]
    assert adm.post("/admin/usuarios", json={"nome": "Dup", "email": email, "senha": "Analista12345", "perfis": ["GESTOR"]}).status_code == 409
    assert adm.post("/admin/usuarios", json={"nome": "X", "email": f"y{email}", "senha": "Analista12345", "perfis": ["SUPER"]}).status_code == 422
    r = adm.patch(f"/admin/usuarios/{uid}", json={"perfis": ["GESTOR"], "ativo": False})
    assert r.status_code == 200 and r.json()["perfis"] == ["GESTOR"] and r.json()["ativo"] is False
    assert any(u["email"] == email for u in adm.get("/admin/usuarios").json())
    me = adm.get("/auth/me").json()
    assert adm.patch(f"/admin/usuarios/{me['id']}", json={"ativo": False}).status_code == 409
    assert adm.patch(f"/admin/usuarios/{me['id']}", json={"perfis": ["CIDADAO"]}).status_code == 409
    assert "revisao_individual:decidir" in me["permissoes"]
    assert "relatorio:revisar" in me["permissoes"]
    for codigos in ([], ["CIDADAO", "GESTOR"], ["ANALISTA"], ["REVISOR"], ["ADMINISTRADOR"]):
        assert adm.patch(f"/admin/usuarios/{uid}", json={"perfis": codigos}).status_code == 422


def test_usuario_desativado_nao_autentica(client, como):
    adm = como("gestor")
    email = f"inativo{uuid.uuid4().hex[:6]}@demo.mtprev.example"
    uid = adm.post("/admin/usuarios", json={"nome": "Inativo", "email": email, "senha": "Inativo12345", "perfis": ["CIDADAO"]}).json()["id"]
    adm.patch(f"/admin/usuarios/{uid}", json={"ativo": False})
    r = client.post("/api/v1/auth/login", json={"email": email, "senha": "Inativo12345"}, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 401


def test_servicos_e_parametros(como, client):
    adm = como("gestor")
    assert adm.patch("/admin/servicos/MTP04", json={"disponibilidade": "indisponivel"}).status_code == 200
    assert client.get("/api/v1/servicos/MTP04").json()["disponibilidade"] == "indisponivel"
    r = como("diego").post("/solicitacoes", data={"servico": "MTP04", "descricao": "Análise documental fictícia.", "dados": "{}"})
    assert r.status_code == 409
    adm.patch("/admin/servicos/MTP04", json={"disponibilidade": "disponivel"})
    assert client.get("/api/v1/servicos?busca=averbação").json()[0]["codigo"] == "MTP03"
    assert client.get("/api/v1/servicos/XYZ").status_code == 404
    ps = adm.get("/admin/parametros").json()
    assert any(p["chave"] == "rag.top_k" for p in ps)
    assert adm.put("/admin/parametros/rag.top_k", json={"valor": 6}).status_code == 200
    assert adm.put("/admin/parametros/inexistente", json={"valor": 1}).status_code == 404


def test_acervo_cadastro_autorizacao_indexacao_e_busca(como):
    adm, an = como("gestor"), como("gestor")
    ident = f"ADM-{uuid.uuid4().hex[:8]}"
    r = adm.post("/acervo/documentos", json={"identificador": ident, "titulo": "Orientação fictícia", "tipo_documental": "orientacao",
                                             "formato": "txt", "texto": "Orientação sobre o recadastramento tamarindo anual dos aposentados."})
    assert r.status_code == 201 and r.json()["status_autorizacao"] == "pendente"
    doc_id = r.json()["id"]
    assert adm.post(f"/acervo/documentos/{doc_id}/indexar").json()["bloqueado"]  # não autorizado → não indexa
    assert adm.patch(f"/acervo/documentos/{doc_id}", json={"status_autorizacao": "autorizado"}).status_code == 200
    assert adm.post(f"/acervo/documentos/{doc_id}/indexar").json()["chunks"] >= 1
    busca = an.get("/acervo/busca?q=recadastramento tamarindo").json()
    assert any(e["identificador"] == ident for e in busca["evidencias"])
    assert como("diego").post(f"/acervo/documentos/{doc_id}/desativar", json={"motivo": "Tentativa do cidadão."}).status_code == 403
    assert adm.post(f"/acervo/documentos/{doc_id}/desativar", json={"motivo": "Substituído por versão nova.", "excluir": False}).status_code == 200
    assert not any(e["identificador"] == ident for e in an.get("/acervo/busca?q=recadastramento tamarindo").json()["evidencias"])
    lista = adm.get(f"/acervo/documentos?busca={ident}").json()
    assert lista["total"] == 1 and "por_status" in lista["resumo"]
    assert adm.get("/acervo/documentos?status=nao_autorizado").json()["total"] >= 1


def test_documento_com_dados_pessoais_nao_pode_ser_autorizado(como, db):
    from sqlalchemy import select

    from app.models.acervo import DocumentoAcervo

    doc = db.scalar(select(DocumentoAcervo).where(DocumentoAcervo.identificador == "T-CPF"))
    assert como("gestor").patch(f"/acervo/documentos/{doc.id}", json={"status_autorizacao": "autorizado"}).status_code == 409


def test_auditoria_trilha_e_integridade(como):
    cid, adm = como("diego"), como("gestor")
    sol = _criar(cid)
    trilha = adm.get(f"/auditoria/solicitacoes/{sol['id']}").json()
    acoes = {e["acao"] for e in trilha["eventos"]}
    assert "solicitacao.criada" in acoes or any(a.startswith("solicitacao") for a in acoes)
    exe = trilha["execucoes_agente"][0]
    assert exe["ferramentas"] and exe["modelo"] and exe["versao_prompt"]
    assert adm.get(f"/auditoria/eventos?protocolo={sol['protocolo']}").json()["total"] >= 1
    assert adm.get("/auditoria/integridade").json()["integra"] is True
    assert adm.get(f"/agente/execucoes/{exe['id']}").json()["ferramentas"]
    assert adm.get(f"/agente/execucoes/{uuid.uuid4()}").status_code == 404


def test_monitoramento_e_especificacao_do_agente(como):
    adm = como("gestor")
    esp = adm.get("/agente/especificacao").json()
    assert set(esp["peas"]) >= {"desempenho", "ambiente", "atuadores", "sensores"} or len(esp["peas"]) == 4
    assert len(esp["ferramentas"]) == 14 and esp["limites_autonomia"]
    mon = adm.get("/agente/monitoramento").json()
    assert mon["resumo"]["execucoes"] >= 1 and mon["ferramentas"] and mon["configuracao"]["llm_provedor"] == "nenhum"
    assert isinstance(adm.get("/admin/tarefas").json(), list)
    assert "retomadas" in adm.post("/admin/tarefas/retomar").json()


def test_relatorio_reprovacao_correcao_e_versoes(como):
    g, rev = como("gestor"), como("gestor")
    rel = g.post("/relatorios", json={"titulo": "Relatório para correção", "categoria": "MTP03"}).json()
    assert rel["situacao"] == "aguardando_revisao"
    r = rev.post(f"/relatorios/{rel['id']}/revisoes", json={"decisao": "solicitar_correcao", "justificativa": "Detalhar pendências.", "versao": 1})
    assert r.status_code == 200 and r.json()["situacao"] == "em_correcao"
    lista = g.get("/relatorios").json()
    assert any(x["id"] == rel["id"] for x in lista)
    rel2 = g.post("/relatorios", json={"titulo": "Relatório a reprovar"}).json()
    r = rev.post(f"/relatorios/{rel2['id']}/revisoes", json={"decisao": "reprovar", "justificativa": "Período inadequado.", "versao": 1})
    assert r.status_code == 200 and r.json()["situacao"] == "reprovado"
    assert g.get(f"/relatorios/{rel2['id']}/download").status_code == 409
    assert como("diego").get("/relatorios").status_code == 403


def test_notificacoes_do_cidadao(como):
    cid = como("diego")
    _criar(cid)
    ns = cid.get("/notificacoes").json()
    assert ns and all("titulo" in n for n in ns)
    assert cid.post("/notificacoes/marcar-lidas").status_code == 204
    assert all(n["lida"] for n in cid.get("/notificacoes").json())


def test_preferencias_de_acessibilidade(como):
    cid = como("diego")
    r = cid.patch("/auth/me/preferencias", json={"tamanho_fonte": 125, "alto_contraste": True})
    assert r.status_code == 200
    assert cid.get("/auth/me").json()["preferencias"]["alto_contraste"] is True
