"""Concorrência, retomada após falha, ferramentas do agente e imutabilidade da auditoria."""

import threading
import uuid

import pytest
from pydantic import BaseModel
from sqlalchemy import select, text

from app.core.database import SessionLocal, sessao
from app.models.auditoria import ExecucaoFerramenta
from app.models.operacional import Solicitacao, TarefaProcessamento
from app.models.usuarios import Usuario
from app.security.contexto import Ator
from app.services import auditoria
from app.services import solicitacoes as svc
from app.tools import ferramentas  # noqa: F401
from app.tools.registry import (
    REGISTRO,
    ContextoFerramenta,
    ErroTransitorio,
    Ferramenta,
    FerramentaNaoPermitida,
    LimiteChamadas,
    Registro,
)
from app.workers import fila
from scripts.seed import _doc
from tests.test_api import AVERBACAO, DOCS_AVERB


def test_protocolos_unicos_sob_concorrencia():
    resultados, erros = [], []

    def worker():
        try:
            with sessao() as db:
                resultados.append(svc.gerar_protocolo(db))
        except Exception as e:  # pragma: no cover - diagnóstico
            erros.append(e)

    ts = [threading.Thread(target=worker) for _ in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not erros and len(resultados) == 20 and len(set(resultados)) == 20


def _sol_cidadao():
    with sessao() as db:
        u = db.scalar(select(Usuario).where(Usuario.email == "diego@demo.mtprev.example"))
        ator = Ator.de(u.id, ["CIDADAO"], nome=u.nome)
        sol, _, _ = svc.criar(db, ator, "MTP03", "Pedido fictício para teste de resiliência.", AVERBACAO,
                              [_doc(t) for t in DOCS_AVERB], str(uuid.uuid4()))
        t = fila.enfileirar(db, "processar_solicitacao", sol.id, sol.id)
        return sol.id, t.id


def test_retomada_apos_falha_transitoria(monkeypatch):
    sid, tid = _sol_cidadao()
    original = REGISTRO._f["buscar_acervo"]
    falhas = {"n": 0}

    def quebrada(ctx, dados):
        falhas["n"] += 1
        raise RuntimeError("falha simulada do provedor")

    monkeypatch.setitem(REGISTRO._f, "buscar_acervo", Ferramenta(**{**original.__dict__, "funcao": quebrada}))
    with pytest.raises(RuntimeError):
        fila.executar(tid)
    with sessao() as db:
        assert db.get(Solicitacao, sid).situacao == "ERRO_PROCESSAMENTO"
        t = db.get(TarefaProcessamento, tid)
        assert t.situacao == "pendente" and t.tentativas == 1 and "falha simulada" in t.ultimo_erro
    monkeypatch.setitem(REGISTRO._f, "buscar_acervo", original)
    assert str(tid) in fila.retomar(limite=100)
    with sessao() as db:
        assert db.get(Solicitacao, sid).situacao == "AGUARDANDO_REVISAO"
        assert db.get(TarefaProcessamento, tid).situacao == "concluida"
    # a retomada reaproveita os documentos já extraídos: mesma quantidade de dados que um processamento único
    sid2, tid2 = _sol_cidadao()
    fila.executar(tid2)
    with sessao() as db:
        q = text("SELECT count(*) FROM operacional.dados_extraidos WHERE solicitacao_id = :s")
        assert db.scalar(q, {"s": sid}) == db.scalar(q, {"s": sid2}) > 0


def test_tarefa_concluida_nao_reexecuta():
    sid, tid = _sol_cidadao()
    fila.executar(tid)
    assert fila.executar(tid)["ignorada"]


class _E(BaseModel):
    x: int


def test_registro_proibe_ferramenta_de_aprovacao():
    r = Registro()
    with pytest.raises(ValueError):
        r.registrar(Ferramenta("aprovar_pedido", "proibida", _E, _E, frozenset({"orquestrador"}), lambda c, d: d))


def test_papeis_limite_e_retentativas(db):
    r = Registro()
    tent = {"n": 0}

    def instavel(ctx, d):
        tent["n"] += 1
        if tent["n"] < 2:
            raise ErroTransitorio("instável")
        return _E(x=d.x + 1)

    r.registrar(Ferramenta("instavel", "teste", _E, _E, frozenset({"orquestrador"}), instavel))
    ctx = ContextoFerramenta(db=db, ator=Ator.sistema(), papel="chat")
    with pytest.raises(FerramentaNaoPermitida):
        r.executar(ctx, "instavel", {"x": 1})
    ctx = ContextoFerramenta(db=db, ator=Ator.sistema(), papel="orquestrador", max_chamadas=2)
    assert r.executar(ctx, "instavel", {"x": 1}).x == 2 and tent["n"] == 2
    r.executar(ctx, "instavel", {"x": 1})
    with pytest.raises(LimiteChamadas):
        r.executar(ctx, "instavel", {"x": 1})


def test_ferramentas_registradas_e_contratos():
    nomes = {f.nome for f in REGISTRO.listar()}
    assert len(nomes) == 14 and not any("aprov" in n for n in nomes)
    assert "consultar_protocolo" in {f.nome for f in REGISTRO.listar("chat")}
    assert "consultar_protocolo" not in {f.nome for f in REGISTRO.listar("orquestrador")}
    for f in REGISTRO.listar():
        assert f.entrada.model_json_schema() and f.saida.model_json_schema()


def test_execucoes_de_ferramentas_auditadas(db):
    assert db.scalar(select(ExecucaoFerramenta.id).limit(1)) is not None


def test_auditoria_imutavel_e_cadeia_integra():
    with sessao() as db:
        auditoria.registrar(db, "teste.evento", "teste", None, detalhes={"cpf": "529.982.247-25"})
    db = SessionLocal()
    try:
        ev = db.execute(text("SELECT id, detalhes::text FROM auditoria.auditoria ORDER BY seq DESC LIMIT 1")).one()
        assert "529.982.247-25" not in ev[1]
        for sql in ("UPDATE auditoria.auditoria SET acao='x' WHERE id=:i", "DELETE FROM auditoria.auditoria WHERE id=:i"):
            with pytest.raises(Exception, match="(?i)imut|n[aã]o permit|bloque"):
                db.execute(text(sql), {"i": ev[0]})
            db.rollback()
        assert auditoria.verificar_cadeia(db)["integra"]
    finally:
        db.close()
