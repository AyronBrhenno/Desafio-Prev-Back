"""MTPREV.AI: contratos, planos, memória, eventos reais, capacidades e supervisão humana."""
import json
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app.agents.planejamento import PlanoMTP, memoria, planejar
from app.core.config import get_settings
from app.core.errors import AcessoNegado
from app.models.inteligencia import EventoAgente, JobWorkflow
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.services.telemetria import emitir
from app.services.workflows_ai import capacidade, executar_job
from app.tools.especializadas import REGISTRO_MTP, EntradaMTP, SaidaMTP
from app.tools.registry import ContextoFerramenta
from tests.test_api import AVERBACAO, _criar


def dono(db, email="diego@demo.mtprev.example"):
    u = db.scalar(select(Usuario).where(Usuario.email == email))
    return Ator.de(u.id, ["CIDADAO"])


@pytest.mark.parametrize("codigo", ["MTP01", "MTP02", "MTP03", "MTP04", "MTP05"])
def test_cada_ferramenta_especializada_tem_contrato_e_resultado_verificavel(codigo, como, db):
    sol = _criar(como("diego"))
    ctx = ContextoFerramenta(db, dono(db), "especialista")
    resultado = REGISTRO_MTP.executar(ctx, codigo, {"solicitacao_id": sol["id"]})
    saida = SaidaMTP.model_validate(resultado)
    assert saida.servico == codigo and saida.revisao_humana_obrigatoria is True
    if codigo == "MTP05":
        assert saida.protocolo["protocolo"] == sol["protocolo"]
    if codigo == "MTP03":
        assert saida.fontes and all(f.versao >= 1 and len(f.hash) == 64 for f in saida.fontes)


def test_plano_contextual_seleciona_multiplas_ferramentas_sem_executar_todas():
    p, modo, _ = planejar("Quero aposentar e simular considerando averbação do meu tempo no INSS", "MTP01")
    assert set(p.ferramentas) == {"MTP01", "MTP02", "MTP03"}
    assert modo == "regras_contextuais"
    with pytest.raises(ValidationError):
        PlanoMTP(intencao="ataque", ferramentas=["aprovar_aposentadoria"])
    with pytest.raises(ValidationError):
        EntradaMTP(solicitacao_id=uuid.uuid4(), sql="SELECT * FROM usuarios")


def test_memoria_persistente_isolada_por_usuario_e_sessao(como, db):
    a = como("diego").post("/chat/conversas").json()["id"]
    b = como("cidadao2").post("/chat/conversas").json()["id"]
    m = memoria(db, dono(db), uuid.UUID(a))
    m.contexto = {"intencao": "averbacao", "ferramentas": ["MTP03"]}
    db.commit()
    assert memoria(db, dono(db), uuid.UUID(a)).contexto["intencao"] == "averbacao"
    with pytest.raises(AcessoNegado):
        memoria(db, dono(db), uuid.UUID(b))
    with pytest.raises(AcessoNegado):
        memoria(db, dono(db, "cidadao2@demo.mtprev.example"), uuid.UUID(a))


def test_eventos_sse_replay_deduplicacao_e_dados_privados(como):
    a = emitir("TOOL_STARTED", {"ferramenta": "MTP03", "prompt": "segredo-interno", "resultado": {"senha": "credencial", "estado": "iniciado"}})
    b = emitir("TOOL_COMPLETED", {"ferramenta": "MTP03", "duracao_ms": 12})
    g = como("gestor")
    r = g.get(f"/agente/command-center/eventos?once=true&after={a-1}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    itens = [json.loads(linha[6:]) for linha in r.text.splitlines() if linha.startswith("data: ")]
    assert [e["id"] for e in itens] == [str(a), str(b)]
    assert "segredo-interno" not in r.text and "credencial" not in r.text
    assert g.get(f"/agente/command-center/eventos?once=true&after={b}").text == ""
    assert como("diego").get("/agente/command-center/eventos?once=true").status_code == 403
    assert como("diego").get("/agente/command-center").status_code == 403


def test_workflow_exige_segredo_capacidade_e_ferramenta_vinculada(client, como, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "n8n_secret", "segredo-teste-ai")
    sol = _criar(como("diego"))
    j = JobWorkflow(chave="teste-" + uuid.uuid4().hex, ferramenta="MTP03", usuario_id=dono(db).usuario_id,
        sessao_id=uuid.UUID(sol["id"]), solicitacao_id=uuid.UUID(sol["id"]), entrada={"solicitacao_id": sol["id"]})
    db.add(j)
    db.commit()
    corpo = {"job_id": str(j.id), "capability": capacidade(j), "execucao_n8n": "teste-controlado"}
    base = "/api/v1/integracoes/n8n/ai/ferramentas/"
    assert client.post(base + "MTP03", json=corpo).status_code == 401
    headers = {"X-MTPrev-Secret": "segredo-teste-ai"}
    assert client.post(base + "MTP02", json=corpo, headers=headers).status_code == 401
    assert client.post(base + "MTP03", json={**corpo, "capability": "invalido"}, headers=headers).status_code == 401
    assert client.post(base + "MTP03", json=corpo, headers=headers).status_code == 200
    assert client.post(base + "MTP03", json=corpo, headers=headers).status_code == 200
    db.expire_all()
    assert db.get(JobWorkflow, j.id).tentativas == 1
    assert como("diego").get(f"/solicitacoes/{sol['id']}/resposta").status_code == 404


def test_falha_e_retomada_do_job_sem_duplicacao(como, db, monkeypatch):
    sol = _criar(como("diego"))
    j = JobWorkflow(chave="retomada-" + uuid.uuid4().hex, ferramenta="MTP03", usuario_id=dono(db).usuario_id,
        sessao_id=uuid.UUID(sol["id"]), solicitacao_id=uuid.UUID(sol["id"]), entrada={"solicitacao_id": sol["id"]})
    db.add(j)
    db.commit()
    original = REGISTRO_MTP.executar
    monkeypatch.setattr(REGISTRO_MTP, "executar", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("falha controlada no teste")))
    with pytest.raises(RuntimeError):
        executar_job(j.id)
    db.expire_all()
    assert db.get(JobWorkflow, j.id).situacao == "falha" and db.get(JobWorkflow, j.id).tentativas == 1
    monkeypatch.setattr(REGISTRO_MTP, "executar", original)
    a = executar_job(j.id)
    b = executar_job(j.id)
    assert a == b and a["servico"] == "MTP03"
    db.expire_all()
    assert db.get(JobWorkflow, j.id).tentativas == 2


def test_demanda_multiferramenta_identifica_complementacao_e_nunca_publica(como, db):
    sol = _criar(como("diego"), dados={**AVERBACAO, "servicos_adicionais": ["MTP02"]})
    assert sol["situacao"] == "AGUARDANDO_COMPLEMENTACAO"
    j = db.scalars(select(JobWorkflow).where(JobWorkflow.solicitacao_id == sol["id"])).all()
    assert {x.ferramenta for x in j} == {"MTP02", "MTP03"}
    assert db.scalar(select(func.count()).select_from(EventoAgente).where(EventoAgente.solicitacao_id == sol["id"])) > 0
    assert como("diego").get(f"/solicitacoes/{sol['id']}/resposta").status_code == 404


def test_analise_documental_usa_apenas_fontes_do_servico_de_referencia(como, db):
    from app.models.acervo import DocumentoAcervo

    sol = _criar(como("diego"), servico="MTP04", dados={"servico_referencia": "MTP03"})
    job = db.scalar(select(JobWorkflow).where(JobWorkflow.solicitacao_id == uuid.UUID(sol["id"]),
                                             JobWorkflow.ferramenta == "MTP04"))
    assert job is not None and job.situacao == "concluida"
    resultado = como("gestor").get(f"/revisoes/individuais/{sol['id']}")
    assert resultado.status_code == 200
    minuta = resultado.json()["minutas"][-1]["dicionario"]
    for fontes in (job.resultado["fontes"], minuta["fontes"]):
        ids = {uuid.UUID(fonte["documento_id"]) for fonte in fontes}
        assert ids
        documentos = db.scalars(select(DocumentoAcervo).where(DocumentoAcervo.id.in_(ids))).all()
        assert len(documentos) == len(ids)
        assert all("MTP03" in documento.servicos_relacionados for documento in documentos)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000", "https://mtprev.mt.gov.br.evil.example/x", "https://mtprev.mt.gov.br:8443/x", "file:///etc/passwd"])
def test_monitoramento_bloqueia_destinos_nao_autorizados(url):
    from app.core.errors import ErroAplicacao
    from app.services.manutencao_ai import url_oficial
    with pytest.raises(ErroAplicacao):
        url_oficial(url)


def test_operacoes_validam_referencias_e_idempotencia(como):
    g = como("gestor")
    base = "/agente/command-center/operacoes"
    for tipo in ("RAG_INDEXAR", "REVISAO", "NOTIFICAR"):
        assert g.post(base, json={"tipo": tipo, "chave_idempotencia": uuid.uuid4().hex}).status_code == 422
    corpo = {"tipo": "AUDITAR", "chave_idempotencia": uuid.uuid4().hex}
    a, b = g.post(base, json=corpo), g.post(base, json=corpo)
    assert a.status_code == b.status_code == 202
    assert a.json()["job_id"] == b.json()["job_id"]
    assert g.post(base, json={**corpo, "tipo": "MONITORAR"}).status_code == 409
    assert como("diego").post(base, json=corpo).status_code == 403


def test_monitor_detecta_nova_versao_e_exige_autorizacao_para_indexar(como, db, monkeypatch):
    from contextlib import contextmanager

    import httpx

    from app.models.acervo import DocumentoAcervo, VersaoDocumento
    from app.services.manutencao_ai import monitorar
    g = como("gestor")
    r = g.post("/acervo/documentos", json={"identificador": "MON-" + uuid.uuid4().hex,
        "titulo": "Fonte fictícia controlada", "tipo_documental": "orientacao", "formato": "html",
        "url": "https://www.mtprev.mt.gov.br/orientacao-teste", "texto": "Orientação anterior."})
    assert r.status_code == 201
    doc_id = r.json()["id"]
    assert g.post(f"/agente/command-center/monitorados/{doc_id}").status_code == 201
    assert g.post(f"/agente/command-center/monitorados/{doc_id}").status_code == 201

    @contextmanager
    def resposta(*a, **kw):
        yield httpx.Response(200, headers={"Content-Type": "text/html"},
            content=b"<h1>Nova orientacao ficticia de aposentadoria</h1><script>nao indexar script</script>",
            request=httpx.Request("GET", "https://www.mtprev.mt.gov.br/orientacao-teste"))
    monkeypatch.setattr("app.services.manutencao_ai.httpx.stream", resposta)
    assert monitorar(db)["alterados"] == 1
    db.commit()
    doc = db.get(DocumentoAcervo, uuid.UUID(doc_id))
    assert doc.status_autorizacao == "pendente"
    versao = db.scalar(select(VersaoDocumento).where(VersaoDocumento.documento_id == doc.id, VersaoDocumento.atual))
    assert versao.numero == 2 and "script" not in versao.texto
    op = {"tipo": "RAG_INDEXAR", "documento_id": doc_id, "chave_idempotencia": uuid.uuid4().hex}
    job_id = g.post("/agente/command-center/operacoes", json=op).json()["job_id"]
    db.expire_all()
    assert db.get(JobWorkflow, uuid.UUID(job_id)).situacao == "falha"
    assert g.patch(f"/acervo/documentos/{doc_id}", json={"status_autorizacao": "autorizado"}).status_code == 200
    resultado = executar_job(uuid.UUID(job_id))
    assert resultado["chunks"] >= 1
    assert monitorar(db)["alterados"] == 0


def test_exports_n8n_possuem_orquestrador_e_cinco_especialidades_sem_segredo():
    from pathlib import Path
    pasta = Path(__file__).resolve().parents[1] / "n8n/workflows/ai"
    workflows = [json.loads(p.read_text(encoding="utf-8")) for p in pasta.glob("*.json")]
    especialistas = {f"mtprevAiChatMtp{numero:02d}" for numero in range(1, 6)} | {"mtprevAiChatGeral"}
    esperados = {
        "mtprevAiOrquestrador", "mtprevAiChatResposta", "mtprevAiMtp01", "mtprevAiMtp02", "mtprevAiMtp03",
        "mtprevAiMtp04", "mtprevAiMtp05", "mtprevAiOpAuditar", "mtprevAiOpMonitorar", "mtprevAiOpNotificar",
        "mtprevAiOpRagIndexar", "mtprevAiOpRelatorio", "mtprevAiOpRetomar", "mtprevAiOpRevisao", "mtprevAiInvestimentos",
    }
    assert sorted(w["id"] for w in workflows) == sorted(esperados | especialistas)
    root = next(w for w in workflows if w["id"] == "mtprevAiOrquestrador")
    chat = next(w for w in workflows if w["id"] == "mtprevAiChatResposta")
    assert any(n["type"] == "n8n-nodes-base.webhook" and n["parameters"]["path"] == "mtprev-chat-resposta"
               for n in chat["nodes"])
    executar = next(n for n in chat["nodes"] if n["type"] == "n8n-nodes-base.executeWorkflow")
    assert executar["parameters"]["options"]["waitForSubWorkflow"] is True
    for workflow in (w for w in workflows if w["id"] in especialistas):
        assert workflow["settings"]["callerPolicy"] == "workflowsFromAList"
        assert workflow["settings"]["callerIds"] == chat["id"]
        tipos = {n["type"] for n in workflow["nodes"]}
        assert "n8n-nodes-base.executeWorkflowTrigger" in tipos
        assert "n8n-nodes-base.httpRequest" in tipos
        assert "n8n-nodes-base.webhook" not in tipos
    modelo = next(n for n in root["nodes"] if n["name"] == "Modelo OpenAI")
    assert modelo["type"] == "n8n-nodes-base.httpRequest"
    assert modelo["parameters"]["url"] == "https://api.openai.com/v1/responses"
    preparar = next(n for n in root["nodes"] if n["name"] == "Preparar plano para OpenAI")
    assert "input: 'Responda em JSON. '" in preparar["parameters"]["jsCode"]
    assert root["connections"]["Modelo OpenAI"]["main"][0][0]["node"] == "Validar plano autorizado"
    executar = next(n for n in root["nodes"] if n["type"] == "n8n-nodes-base.executeWorkflow")
    assert executar["parameters"]["mode"] == "each"
    assert executar["parameters"]["options"]["waitForSubWorkflow"] is True
    assert not any(n["type"].endswith(".switch") for w in workflows for n in w["nodes"])
    for w in workflows:
        assert not w.get("pinData")
        assert "sk-proj-" not in json.dumps(w)
