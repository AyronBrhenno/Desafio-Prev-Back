"""Contrato de narração e ciclo da conexão OpenAI, sem chamadas pagas ou banco."""

from __future__ import annotations

import asyncio
import base64
import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai import narracao
from app.api.v1.chat import router
from app.core.config import get_settings
from app.core.errors import LimiteExcedido, registrar_tratadores


@pytest.fixture(scope="session")
def banco():
    """Estes testes não precisam do banco autouse do conftest."""
    yield


@pytest.fixture
def client():
    app = FastAPI()
    registrar_tratadores(app)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def configuracao(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "openai_api_key", "chave-de-teste")
    return s


class ContextoAsync:
    def __init__(self):
        self.encerrado = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        self.encerrado = True


def provedor(monkeypatch, eventos=(), erro=None):
    class Conexao(ContextoAsync):
        response = SimpleNamespace(create=AsyncMock())

        async def __aiter__(self):
            for evento in eventos:
                yield evento
            if erro:
                raise erro

    conexao = Conexao()
    cliente = ContextoAsync()
    cliente.realtime = SimpleNamespace(connect=Mock(return_value=conexao))
    criar = Mock(return_value=cliente)
    monkeypatch.setattr(narracao, "AsyncOpenAI", criar)
    return criar, cliente, conexao


def delta(pcm):
    return SimpleNamespace(type="response.output_audio.delta", delta=base64.b64encode(pcm).decode())


def fim(status="completed"):
    return SimpleNamespace(type="response.done", response=SimpleNamespace(status=status))


def test_narracao_monta_wav_e_encerra_conexao(monkeypatch, configuracao):
    pcm = b"\x01\x00\x02\x00"
    criar, cliente, conexao = provedor(monkeypatch, [delta(pcm[:2]), delta(pcm[2:]), fim()])

    audio = asyncio.run(narracao.narrar("Consulte seu protocolo."))

    with wave.open(io.BytesIO(audio), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24000)
        assert wav.readframes(wav.getnframes()) == pcm
    criar.assert_called_once_with(api_key="chave-de-teste", timeout=configuracao.narracao_timeout_s, max_retries=0)
    cliente.realtime.connect.assert_called_once_with(model=configuracao.narracao_modelo, max_retries=0)
    pedido = conexao.response.create.call_args.kwargs["response"]
    assert pedido["input"][0]["content"] == [{"type": "input_text", "text": "Consulte seu protocolo."}]
    assert pedido["audio"]["output"]["voice"] == configuracao.narracao_voz
    assert pedido["conversation"] == "none" and pedido["tool_choice"] == "none"
    assert cliente.encerrado and conexao.encerrado


def test_sem_chave_nao_chama_openai(monkeypatch, configuracao):
    monkeypatch.setattr(configuracao, "openai_api_key", None)
    criar, _, _ = provedor(monkeypatch)

    with pytest.raises(narracao.NarracaoIndisponivel):
        asyncio.run(narracao.narrar("Olá."))
    criar.assert_not_called()


@pytest.mark.parametrize("eventos", [
    [], [fim()], [delta(b"\x00\x00"), fim("incomplete")],
    [delta(b"\x00"), fim()], [SimpleNamespace(type="error")],
])
def test_nao_devolve_audio_vazio_ou_incompleto(monkeypatch, configuracao, eventos):
    _, cliente, conexao = provedor(monkeypatch, eventos)

    with pytest.raises(narracao.FalhaNarracao):
        asyncio.run(narracao.narrar("Olá."))
    assert cliente.encerrado and conexao.encerrado


def test_limita_memoria_do_audio(monkeypatch, configuracao):
    monkeypatch.setattr(narracao, "LIMITE_AUDIO_BYTES", 2)
    provedor(monkeypatch, [delta(b"\x00" * 4), fim()])
    with pytest.raises(narracao.FalhaNarracao, match="limite"):
        asyncio.run(narracao.narrar("Olá."))


@pytest.mark.parametrize("erro", [TimeoutError("privado"), RuntimeError("segredo-do-provedor")])
def test_falhas_do_provedor_nao_expoem_detalhes(monkeypatch, configuracao, erro):
    _, cliente, conexao = provedor(monkeypatch, erro=erro)
    with pytest.raises(narracao.FalhaNarracao) as exc:
        asyncio.run(narracao.narrar("Olá."))
    assert str(erro) not in exc.value.mensagem
    assert cliente.encerrado and conexao.encerrado


def test_timeout_total_interrompe_conexao(monkeypatch, configuracao):
    monkeypatch.setattr(configuracao, "narracao_timeout_s", 0.01)
    _, cliente, conexao = provedor(monkeypatch)

    async def lento(**_):
        await asyncio.sleep(1)

    conexao.response.create.side_effect = lento
    with pytest.raises(narracao.FalhaNarracao, match="demorou demais"):
        asyncio.run(narracao.narrar("Olá."))
    assert cliente.encerrado and conexao.encerrado


def test_rota_publica_devolve_audio_sem_cache(client, monkeypatch, configuracao):
    provedor(monkeypatch, [delta(b"\x00\x00"), fim()])
    limite = Mock()
    monkeypatch.setattr("app.api.v1.chat.ratelimit.verificar", limite)

    r = client.post("/api/v1/chat/narracao", json={"texto": "Olá."})

    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content.startswith(b"RIFF") and r.headers["cache-control"] == "no-store"
    limite.assert_called_once_with("chat-narracao:testclient", configuracao.rate_limit_narracao_por_minuto)


@pytest.mark.parametrize("dados", [{}, {"texto": ""}, {"texto": "   "}, {"texto": "a" * 12001}])
def test_rota_valida_texto_antes_de_chamar_provedor(client, monkeypatch, dados):
    gerar = AsyncMock()
    monkeypatch.setattr(narracao, "narrar", gerar)
    assert client.post("/api/v1/chat/narracao", json=dados).status_code == 422
    gerar.assert_not_called()


def test_rota_sem_chave_retorna_503(client, monkeypatch, configuracao):
    monkeypatch.setattr(configuracao, "openai_api_key", None)
    r = client.post("/api/v1/chat/narracao", json={"texto": "Olá."})
    assert r.status_code == 503 and r.json()["erro"]["codigo"] == "narracao_indisponivel"


def test_rota_respeita_rate_limit(client, monkeypatch):
    monkeypatch.setattr("app.api.v1.chat.ratelimit.verificar", Mock(side_effect=LimiteExcedido("Aguarde.")))
    gerar = AsyncMock()
    monkeypatch.setattr(narracao, "narrar", gerar)
    assert client.post("/api/v1/chat/narracao", json={"texto": "Olá."}).status_code == 429
    gerar.assert_not_called()
