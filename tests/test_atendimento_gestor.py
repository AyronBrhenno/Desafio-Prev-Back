"""Fluxos do gestor: ações da tela única, correção, retificação e resumo das aprovações."""

from sqlalchemy import func, select

from app.models.operacional import DadoExtraido, SolicitacaoDocumento
from tests.test_api import _criar


def _decisao(analise):
    m = analise["minuta_vigente"]
    return {"versao": m["versao"], "hash_conteudo": m["hash_conteudo"], "justificativa": "Conferido pelo gestor."}


def test_resumo_do_gestor_e_busca_por_cidadao(como, db):
    from app.models.operacional import Solicitacao

    cid, gestor = como("diego"), como("gestor")
    sol = _criar(cid)
    resumo = gestor.get("/solicitacoes/resumo-gestao").json()
    assert resumo["total"] == db.scalar(select(func.count()).select_from(Solicitacao))
    assert sum(resumo["por_situacao"].values()) == resumo["total"]
    assert resumo["aguardando_aprovacao"] >= 1
    assert cid.get("/solicitacoes/resumo-gestao").status_code == 403
    resultados = gestor.get("/solicitacoes?busca=Diego").json()
    assert sol["id"] in {s["id"] for s in resultados["itens"]}


def test_sugestao_para_minuta_vazia_so_reformula_as_orientacoes(como, monkeypatch):
    import json

    from app.ai import llm
    from app.chat import encaminhamento

    cid, gestor = como("diego"), como("gestor")
    conversa = cid.post("/chat/conversas").json()
    encaminhado = cid.post(f"/chat/conversas/{conversa['id']}/mensagens",
                           json={"conteudo": encaminhamento.PEDIR_ATENDIMENTO}).json()
    assert encaminhado["resposta"]["encaminhada_humano"]
    link = encaminhado["acoes"][0]["link"]
    id_sol = link.rsplit("/", 1)[-1]
    detalhe = f"/revisoes/individuais/{id_sol}"
    analise = gestor.get(detalhe).json()
    minuta = analise["minuta_vigente"]
    assert analise["acoes"]["editar_minuta"] and not analise["acoes"]["decidir"]
    rota = f"{detalhe}/minuta/sugestao"
    dados = {"versao_base": minuta["versao"], "orientacoes": "Certidão recebida. Acompanhar a análise pelo portal. diego@example.org"}
    registro = []

    def gerar(nome, instrucoes, entrada):
        registro.append(json.loads(entrada))
        return llm.SaidaLLM("Sua certidão foi recebida. Acompanhe a análise pelo portal.", "teste", 10, 12, 0, 10)

    monkeypatch.setattr(llm, "disponivel", lambda: True)
    monkeypatch.setattr(llm, "executar_agente", gerar)
    assert cid.post(rota, json=dados).status_code == 403
    assert gestor.post(rota, json={**dados, "orientacoes": "   "}).status_code == 422
    assert gestor.post(rota, json={**dados, "versao_base": minuta["versao"] + 1}).status_code == 409
    assert gestor.post(rota, json=dados).json() == {
        "texto": "Sua certidão foi recebida. Acompanhe a análise pelo portal.",
    }
    assert registro == [{"orientacoes_do_gestor": "Certidão recebida. Acompanhar a análise pelo portal. [EMAIL]"}]
    assert gestor.get(detalhe).json()["minuta_vigente"] == minuta
    assert cid.get(f"{link}/resposta").status_code in (404, 409)
    monkeypatch.setattr(llm, "disponivel", lambda: False)
    assert gestor.post(rota, json=dados).status_code == 503
    eventos = gestor.get("/auditoria/eventos", params={
        "protocolo": analise["solicitacao"]["protocolo"], "acao": "minuta.sugestao_ia",
    }).json()["itens"]
    assert [(ev["resultado"], ev["versao_artefato"]) for ev in eventos] == [
        ("falha", minuta["versao"]), ("sucesso", minuta["versao"]),
    ]
    assert all(ev["perfil"] == "GESTOR" and ev["usuario_id"] and ev["detalhes"] == {} for ev in eventos)
    assert gestor.get("/auditoria/integridade").json()["integra"]


def test_gestor_corrige_reprovacao_na_mesma_tela_e_aprova(como):
    cid, gestor = como("diego"), como("gestor")
    sol = _criar(cid)
    caminho = f"/revisoes/individuais/{sol['id']}"
    a = gestor.get(f"/solicitacoes/{sol['id']}/analise").json()
    assert a["acoes"]["decidir"] and a["acoes"]["editar_minuta"]
    assert gestor.post(caminho + "/reprovar", json=_decisao(a)).status_code == 200
    a = gestor.get(caminho).json()
    assert not a["acoes"]["decidir"] and a["acoes"]["editar_minuta"]
    r = gestor.post(caminho + "/minuta", json={"minuta_texto": "Resposta corrigida pelo gestor para esclarecer a orientação ao cidadão.",
                   "versao_base": a["minuta_vigente"]["versao"], "justificativa": "Ajuste após reprovação."})
    assert r.status_code == 200, r.text
    a = gestor.get(caminho).json()
    assert a["acoes"]["decidir"]
    assert a["minutas"][-1]["autoria"] == "gestor"
    assert a["minutas"][-1]["dicionario"]["gerado_por"] == "gestor"
    assert gestor.post(caminho + "/aprovar", json=_decisao(a)).status_code == 200
    assert cid.get(f"/solicitacoes/{sol['id']}/resposta").status_code == 200


def test_correcao_de_dados_exige_reprocessamento_antes_da_aprovacao(como, db):
    cid, gestor = como("diego"), como("gestor")
    sol = _criar(cid)
    doc = db.scalar(select(SolicitacaoDocumento).where(SolicitacaoDocumento.solicitacao_id == sol["id"]))
    dado = DadoExtraido(solicitacao_id=doc.solicitacao_id, documento_id=doc.id, tipo="campo", campo="periodo_inicio",
                       valor="2005-01-01", valor_normalizado="2005-01-01", metodo="teste")
    db.add(dado)
    db.commit()
    base = f"/solicitacoes/{sol['id']}"
    r = gestor.patch(f"{base}/dados-extraidos/{dado.id}", json={"valor": "2006-01-01", "justificativa": "Data conferida com o documento."})
    assert r.status_code == 200, r.text
    a = gestor.get(base + "/analise").json()
    assert a["solicitacao"]["situacao"] == "EM_CORRECAO"
    assert not a["acoes"]["decidir"] and not a["acoes"]["editar_minuta"] and a["acoes"]["reprocessar"]
    revisao = f"/revisoes/individuais/{sol['id']}"
    assert gestor.post(revisao + "/aprovar", json=_decisao(a)).status_code == 409
    assert gestor.post(revisao + "/minuta", json={"minuta_texto": "Uma alteração textual não substitui a atualização dos dados corrigidos.",
                       "versao_base": a["minuta_vigente"]["versao"], "justificativa": "Tentativa de edição."}).status_code == 409
    assert gestor.post(base + "/reprocessar").status_code == 200
    a = gestor.get(base + "/analise").json()
    assert a["acoes"]["decidir"]
    assert a["minutas"][-1]["dicionario"]["dados_extraidos"]["periodo_inicio"]["valor"] == "2006-01-01"
    assert gestor.post(revisao + "/aprovar", json=_decisao(a)).status_code == 200
    assert gestor.patch(f"{base}/dados-extraidos/{dado.id}", json={"valor": "2007-01-01", "justificativa": "Não alterar após publicar."}).status_code == 409


def test_retificacao_invalida_resposta_ate_nova_aprovacao(como):
    cid, gestor = como("diego"), como("gestor")
    sol = _criar(cid)
    revisao = f"/revisoes/individuais/{sol['id']}"
    a = gestor.get(revisao).json()
    gestor.post(revisao + "/aprovar", json=_decisao(a))
    a = gestor.get(revisao).json()
    assert a["acoes"]["editar_minuta"] and not a["acoes"]["corrigir_dados"] and not a["acoes"]["decidir"]
    assert cid.get(f"/solicitacoes/{sol['id']}/resposta").status_code == 200
    r = gestor.post(revisao + "/minuta", json={"minuta_texto": "Resposta retificada para corrigir a redação da orientação previdenciária.",
                   "versao_base": a["minuta_vigente"]["versao"], "justificativa": "Retificação pelo gestor."})
    assert r.status_code == 200
    assert cid.get(f"/solicitacoes/{sol['id']}/resposta").status_code == 404
    a = gestor.get(revisao).json()
    assert a["acoes"]["decidir"]
    assert gestor.post(revisao + "/aprovar", json=_decisao(a)).status_code == 200
    assert cid.get(f"/solicitacoes/{sol['id']}/resposta").json()["versao"] == a["minuta_vigente"]["versao"]
