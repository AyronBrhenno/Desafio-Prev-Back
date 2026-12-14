import httpx
import pytest

from app.core.config import Settings
from app.integracoes import n8n
from app.rag import geracao
from app.rag.recuperacao import Evidencia, ResultadoBusca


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
        assert "[EMAIL]" in json["entrada"] and "pessoa@exemplo.com" not in json["entrada"]
        assert "TRECHO_1" in json["entrada"]
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "conteudo": {"resposta": f"A averbação exige a CTC [{citacao}].", "fontes_citadas": [1],
                         "evidencia_suficiente": True},
            "modelo": "gpt-6.2-astra", "tokens_entrada": 50, "tokens_saida": 20,
        })

    monkeypatch.setattr(n8n.httpx, "post", enviar)
    resposta = geracao.gerar("O que exige a averbação? pessoa@exemplo.com", busca, usar_n8n=True)

    assert resposta.modo == "llm_rag_n8n"
    assert resposta.tokens_saida == 20
    if citacao == 1:
        assert resposta.suficiente and resposta.evidencias_usadas == busca.evidencias
    else:
        assert resposta.encaminhar_humano and resposta.motivo == "referências inválidas"


def test_chat_usa_extracao_quando_n8n_falha(monkeypatch, busca):
    def falhar(*args):
        raise httpx.ReadTimeout("n8n indisponível")

    monkeypatch.setattr(n8n, "gerar_resposta_chat", falhar)
    resposta = geracao.gerar(busca.consulta, busca, usar_n8n=True)

    assert resposta.modo == "extrativo"
    assert resposta.suficiente and resposta.evidencias_usadas == busca.evidencias
