import httpx
import pytest

from app.chat import conversas
from app.core.config import Settings, get_settings
from app.integracoes import n8n
from app.rag import geracao
from app.rag.recuperacao import Evidencia, ResultadoBusca
from app.security.contexto import Ator


@pytest.fixture
def busca():
    evidencia = Evidencia(
        chunk_id="trecho-1", documento_id="manual-1", identificador="CTC-1", titulo="Manual público",
        url=None, pagina=1, trecho="A averbação exige a certidão de tempo de contribuição emitida pelo regime de origem.",
        situacao_vigencia="vigente", tipo_documental="manual", servicos=["MTP03"], pontuacao=0.04,
        rank_vetorial=1, rank_textual=1,
    )
    return ResultadoBusca("O que exige a averbação?", [evidencia], True, 1.0, None, "atual", "hash")


@pytest.mark.parametrize("citacao", [1, 9])
def test_resposta_n8n_valida_as_referencias(monkeypatch, busca, citacao):
    settings = Settings(_env_file=None, n8n_webhook_base="http://n8n:5678/webhook/", n8n_secret="segredo-teste")
    monkeypatch.setattr(n8n, "get_settings", lambda: settings)

    def enviar(url, *, json, headers, timeout):
        assert url == "http://n8n:5678/webhook/mtprev-chat-resposta"
        assert headers[n8n.HEADER_SECRET] == settings.n8n_secret
        assert json["servico_codigo"] == "MTP03"
        assert "[EMAIL]" in json["entrada"] and "pessoa@exemplo.com" not in json["entrada"]
        assert "TRECHO_1" in json["entrada"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "conteudo": {"resposta": f"A averbação exige a CTC [{citacao}].", "fontes_citadas": [1],
                         "evidencia_suficiente": True},
            "modelo": "gpt-6.2-astra", "tokens_entrada": 50, "tokens_saida": 20, "especialista": "MTP03",
        })

    monkeypatch.setattr(n8n.httpx, "post", enviar)
    resposta = geracao.gerar("O que exige a averbação? pessoa@exemplo.com", busca, usar_n8n=True,
                             servico_codigo="MTP03")

    assert resposta.modo == "llm_rag_n8n"
    assert resposta.tokens_saida == 20
    if citacao == 1:
        assert resposta.suficiente and resposta.evidencias_usadas == busca.evidencias
    else:
        assert resposta.encaminhar_humano and resposta.motivo == "referências inválidas"


def test_chat_usa_extracao_quando_n8n_falha(monkeypatch, busca):
    def falhar(*args, **kwargs):
        raise httpx.ReadTimeout("n8n indisponível")

    monkeypatch.setattr(n8n, "gerar_resposta_chat", falhar)
    resposta = geracao.gerar(busca.consulta, busca, usar_n8n=True)

    assert resposta.modo == "extrativo"
    assert resposta.suficiente and resposta.evidencias_usadas == busca.evidencias


def test_chat_rejeita_resposta_de_outro_especialista(monkeypatch, busca):
    monkeypatch.setattr(n8n, "gerar_resposta_chat", lambda *args, **kwargs: {
        "conteudo": {"resposta": "Use a simulação [1].", "fontes_citadas": [1], "evidencia_suficiente": True},
        "modelo": "teste", "tokens_entrada": 1, "tokens_saida": 1, "especialista": "MTP02",
    })

    resposta = geracao.gerar(busca.consulta, busca, usar_n8n=True, servico_codigo="MTP03")

    assert resposta.modo == "extrativo"
    assert "simulação" not in resposta.texto


@pytest.mark.parametrize("pergunta, esperado", [
    ("Como pedir aposentadoria por incapacidade permanente?", "MTP01"),
    ("Como funciona a simulação previdenciária?", "MTP02"),
    ("O que exige a averbação?", "MTP03"),
    ("Quais documentos preciso apresentar para o MTP04?", "MTP04"),
    ("Como funciona a consulta de protocolo no MTP05?", "MTP05"),
    ("Qual é o horário de atendimento do MTPrev?", None),
])
def test_chat_repassa_servico_ao_gestor(db, monkeypatch, busca, pergunta, esperado):
    monkeypatch.setattr(get_settings(), "chat_n8n_habilitado", True)
    monkeypatch.setattr(conversas, "buscar", lambda *args, **kwargs: busca)
    monkeypatch.setattr(conversas.beneficios, "buscar", lambda *args, **kwargs: busca)
    enviados = []

    def gerar(instrucoes, entrada, *, servico_codigo):
        enviados.append(servico_codigo)
        return {
            "conteudo": {"resposta": "Orientação fundamentada [1].", "fontes_citadas": [1],
                         "evidencia_suficiente": True},
            "modelo": "teste", "tokens_entrada": 0, "tokens_saida": 0, "especialista": servico_codigo or "GERAL",
        }

    monkeypatch.setattr(n8n, "gerar_resposta_chat", gerar)
    visitante = Ator(None, ("VISITANTE",), "127.0.0.1", "visitante")
    resposta = conversas.responder(db, visitante, pergunta, visitante=True)

    assert enviados == [esperado]
    assert resposta.servico == esperado
    assert resposta.modo == "llm_rag_n8n"


def test_chat_publico_preserva_acesso_protegido_ao_protocolo(db, monkeypatch):
    def falhar(*args, **kwargs):
        pytest.fail("A consulta de protocolo individual deve ser tratada pela API.")

    monkeypatch.setattr(get_settings(), "chat_n8n_habilitado", True)
    monkeypatch.setattr(n8n, "gerar_resposta_chat", falhar)
    visitante = Ator(None, ("VISITANTE",), "127.0.0.1", "visitante")

    resposta = conversas.responder(db, visitante, "Qual é a situação do protocolo MTP-2026-000001?", visitante=True)

    assert resposta.servico == "MTP05"
    assert resposta.modo == "deterministico"
    assert any(acao["link"] == "/entrar" for acao in resposta.acoes)
