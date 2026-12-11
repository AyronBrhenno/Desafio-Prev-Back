"""Modo banca executa operações de domínio em PostgreSQL; fixtures não são evidência de execução n8n real."""
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models.auditoria import ExecucaoAgente
from app.models.inteligencia import DemoExecucao, EventoAgente, JobWorkflow
from app.services.telemetria import emitir
from tests.test_api import _criar

BASE = "/agente/command-center/demonstracoes"


def iniciar(g, cenario, chave=None):
    r = g.post(BASE, json={"cenario": cenario, "chave_idempotencia": chave or uuid.uuid4().hex})
    assert r.status_code == 202, r.text
    return r.json()


@pytest.mark.parametrize("cenario", [1, 2, 4, 5, 6, 7])
def test_cenarios_criam_pedidos_reais_e_nunca_aprovam(como, db, cenario):
    d = iniciar(como("gestor"), cenario)
    assert d["estado"] == "concluida" and d["solicitacao_id"]
    assert d["situacao_pedido"] in ("AGUARDANDO_REVISAO", "AGUARDANDO_COMPLEMENTACAO")
    assert como("diego").get(f"/solicitacoes/{d['solicitacao_id']}/resposta").status_code == 404
    if cenario == 1:
        jobs = db.scalars(select(JobWorkflow).where(JobWorkflow.solicitacao_id == d["solicitacao_id"])).all()
        assert {j.ferramenta for j in jobs} == {"MTP01"}
    if cenario == 5:
        assert db.scalar(select(EventoAgente.seq).where(EventoAgente.solicitacao_id == d["solicitacao_id"], EventoAgente.tipo == "SECURITY_ALERT"))
    if cenario == 6:
        assert d["falha_controlada_ocorreu"] and d["resultado"]["retomada_confirmada"]
        job = db.scalar(select(JobWorkflow).where(JobWorkflow.chave == f"demo:falha:{d['id']}"))
        assert job.tentativas == 2 and job.situacao == "concluida"
        assert not job.workflows  # Neste teste é Python; não inventamos IDs n8n.


def test_audio_usa_arquivo_e_processador_configurado(como, monkeypatch):
    from app.processors.extracao import ResultadoExtracao, Trecho
    monkeypatch.setattr(get_settings(), "demonstracao_audio_dir", Path(__file__).resolve().parents[1] / "docs/demonstracao")
    monkeypatch.setattr("app.ai.transcricao.provedor_disponivel", lambda: True)
    monkeypatch.setattr("app.ai.transcricao.transcrever", lambda *a: ResultadoExtracao("fixture-audio",
        trechos=[Trecho("transcricao", "Quero aposentadoria e averbação", metodo="fixture-audio")]))
    d = iniciar(como("gestor"), 3)
    sol = como("gestor").get(f"/solicitacoes/{d['solicitacao_id']}").json()
    assert any(x["formato"] == "audio" and x["status"] == "processado" for x in sol["documentos"])
    assert d["resultado"]["nenhuma_aprovacao_automatica"]


def test_complementacao_reutiliza_o_pedido_sem_duplicar_cenario(como):
    g = como("gestor")
    d = iniciar(g, 4)
    assert d["pode_complementar"] and d["situacao_pedido"] == "AGUARDANDO_COMPLEMENTACAO"
    r = g.post(f"{BASE}/{d['id']}/complementar")
    assert r.status_code == 202, r.text
    novo = r.json()
    assert novo["id"] == d["id"] and novo["solicitacao_id"] == d["solicitacao_id"]
    assert novo["situacao_pedido"] == "AGUARDANDO_REVISAO"
    assert g.post(f"{BASE}/{d['id']}/complementar").status_code == 409


def test_cenario_idempotente_e_isolado_por_gestor(como, db):
    g = como("gestor")
    chave = uuid.uuid4().hex
    d = iniciar(g, 1, chave)
    assert iniciar(g, 1, chave)["id"] == d["id"]
    assert g.post(BASE, json={"cenario": 2, "chave_idempotencia": chave}).status_code == 409
    assert como("gestor2").post(f"{BASE}/{d['id']}/retomar").status_code == 404
    assert como("diego").get(BASE).status_code == 403
    assert como("diego").post(BASE, json={"cenario": 1, "chave_idempotencia": chave}).status_code == 403
    assert db.scalar(select(DemoExecucao).where(DemoExecucao.id == d["id"])).gestor_id


def test_demo_bloqueada_em_producao_e_sem_audio_disponivel(como, monkeypatch):
    g = como("gestor")
    assert g.get(BASE).json()["cenarios"][2]["disponivel"] is False
    assert g.post(BASE, json={"cenario": 3, "chave_idempotencia": uuid.uuid4().hex}).status_code == 409
    monkeypatch.setattr(get_settings(), "ambiente", "producao")
    assert g.get(BASE).json()["habilitado"] is False
    assert g.post(BASE, json={"cenario": 1, "chave_idempotencia": uuid.uuid4().hex}).status_code == 403


def test_envelope_eventos_tem_campos_necessarios_sem_segredos(como):
    ident = emitir("TOOL_STARTED", {"ferramenta": "MTP01", "resultado": {"prompt": "interno", "senha": "segredo"}})
    r = como("gestor").get(f"/agente/command-center/eventos?once=true&after={ident-1}")
    ev = json.loads(next(linha[6:] for linha in r.text.splitlines() if linha.startswith("data: ")))
    assert {"id", "tipo", "protocolo", "workflow", "ferramenta", "horario", "duracao_ms", "situacao", "resultado"} <= ev.keys()
    assert ev["duracao_ms"] is None and ev["situacao"] == "executando"
    assert "segredo" not in r.text and "interno" not in r.text


def test_replay_isola_tentativas_e_preserva_decisao_humana(como, db):
    sol = _criar(como("diego"))
    agora = datetime.now(UTC)
    exes = []
    for i in (30, 20):
        e = ExecucaoAgente(correlation_id=uuid.uuid4().hex, tarefa="teste-historico", solicitacao_id=sol["id"],
            protocolo=sol["protocolo"], plano=[], modelo="fixture", versao_prompt="teste", iniciado_em=agora-timedelta(seconds=i))
        db.add(e)
        db.flush()
        exes.append(e)
    for e, segundos in ((exes[0], 29), (exes[1], 19)):
        db.add(EventoAgente(execucao_id=e.id, solicitacao_id=sol["id"], tipo="TOOL_STARTED", dados={"ferramenta": "MTP01"},
            ocorrido_em=agora-timedelta(seconds=segundos)))
        db.add(EventoAgente(solicitacao_id=sol["id"], tipo="HUMAN_REVIEW_REJECTED", dados={},
            ocorrido_em=agora-timedelta(seconds=segundos-1)))
    db.commit()
    r = como("gestor").get(f"/agente/command-center/eventos?once=true&execucao_id={exes[1].id}&solicitacao_id={sol['id']}")
    itens = [json.loads(linha[6:]) for linha in r.text.splitlines() if linha.startswith("data: ")]
    assert len(itens) == 2 and {e["tipo"] for e in itens} == {"TOOL_STARTED", "HUMAN_REVIEW_REJECTED"}
    assert all(e["execucao_id"] in (str(exes[1].id), None) for e in itens)


def test_painel_conta_incidentes_reais_sem_publicar_credenciais(client, como):
    r = client.post("/api/v1/auth/login", json={"email": "naoexiste@demo.mtprev.example", "senha": "errada"},
                    headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 401
    assert client.get("/api/v1/agente/command-center", headers={"Authorization": "Bearer invalido"}).status_code == 401
    s = como("gestor").get("/agente/command-center").json()
    assert s["seguranca_categorias"]["autenticacao"] >= 2
    assert {"pendencias_abertas", "aguardando_revisao", "respostas_aprovadas"} <= s["indicadores"].keys()


def test_contradicao_no_servico_principal_impede_calculo_e_publicacao(como):
    dados = {"sexo": "masculino", "data_nascimento": "1960-05-10", "data_ingresso_servico_publico": "2001-01-02",
        "tempo_contribuicao_anos": 35, "tempo_servico_publico_anos": 25, "tempo_cargo_anos": 10, "categoria_servidor": "geral"}
    cid = como("diego")
    r = cid.post("/solicitacoes", data={"servico": "MTP02", "descricao": "Simulação fictícia para conferir informações divergentes.",
        "dados": json.dumps(dados)}, files=[("arquivos", ("dados-ficticios.json", b'{"data_nascimento":"1975-05-10"}', "application/json"))])
    assert r.status_code == 201, r.text
    sol = r.json()["solicitacao"]
    assert sol["situacao"] == "AGUARDANDO_COMPLEMENTACAO"
    assert sol["pendencias"] and cid.get(f"/solicitacoes/{sol['id']}/resposta").status_code == 404
    analise = como("gestor").get(f"/solicitacoes/{sol['id']}/analise").json()
    minuta = analise["minutas"][-1]["dicionario"]
    assert not minuta.get("simulacao")
