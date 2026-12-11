"""Máquina de estados, dicionário RF10 e projeção pública."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.errors import TransicaoInvalida
from app.domain.dicionario import DicionarioResposta, ResultadoProposto, Revisao, projetar_publica
from app.domain.estados import TRANSICOES, Situacao, pode_transitar, validar_transicao

S = Situacao


@pytest.mark.parametrize("de,para", [
    (S.RECEBIDA, S.EM_PROCESSAMENTO), (S.EM_PROCESSAMENTO, S.AGUARDANDO_REVISAO), (S.AGUARDANDO_REVISAO, S.APROVADA),
    (S.APROVADA, S.RESPONDIDA), (S.EM_PROCESSAMENTO, S.ERRO_PROCESSAMENTO), (S.ERRO_PROCESSAMENTO, S.EM_PROCESSAMENTO),
])
def test_transicoes_validas(de, para):
    validar_transicao(de, para)


@pytest.mark.parametrize("de,para", [
    (S.RECEBIDA, S.APROVADA), (S.RECEBIDA, S.RESPONDIDA), (S.EM_PROCESSAMENTO, S.RESPONDIDA),
    (S.AGUARDANDO_REVISAO, S.RESPONDIDA), (S.REPROVADA, S.RESPONDIDA),
])
def test_transicoes_invalidas(de, para):
    with pytest.raises(TransicaoInvalida):
        validar_transicao(de, para)


def test_resposta_so_apos_aprovacao():
    """RESPONDIDA só é alcançável a partir de APROVADA (nenhum atalho)."""
    origens = [de for de, destinos in TRANSICOES.items() if S.RESPONDIDA in destinos]
    assert origens == [S.APROVADA]
    assert not pode_transitar(S.EM_PROCESSAMENTO, S.APROVADA)


def _dic(**kw):
    base = {"protocolo": "MTP-2026-000001", "categoria": "MTP03", "servico_nome": "Averbação",
            "minuta_resposta": "Texto da minuta.", "versao": 1, "gerado_em": datetime.now(UTC), "modelo": "m",
            "versao_prompt": "v1",
            "resultado_proposto": ResultadoProposto(tipo="orientacao_fundamentada", resumo="r", cobertura_evidencias="completa")}
    base.update(kw)
    return DicionarioResposta(**base)


def test_dicionario_rejeita_campos_extras_e_protocolo_invalido():
    with pytest.raises(ValidationError):
        _dic(campo_inventado=1)
    with pytest.raises(ValidationError):
        _dic(protocolo="ABC-1")


def test_dicionario_bloqueia_promessa_de_direito():
    with pytest.raises(ValidationError):
        _dic(minuta_resposta="Informamos que o benefício concedido será pago.")


def test_hash_estavel_e_sensivel_ao_conteudo():
    a, b = _dic(), _dic()
    assert a.hash_conteudo() == b.hash_conteudo()
    assert _dic(minuta_resposta="Outro texto.").hash_conteudo() != a.hash_conteudo()


def test_projecao_publica_exige_aprovacao_da_mesma_versao():
    d = _dic()
    with pytest.raises(ValueError):
        projetar_publica(d, datetime.now(UTC))
    d.revisao = Revisao(decisao="aprovar", revisor_id="r", data=datetime.now(UTC), versao_aprovada=2, justificativa="ok ok")
    with pytest.raises(ValueError):
        projetar_publica(d, datetime.now(UTC))
    d.revisao = Revisao(decisao="aprovar", revisor_id="r", data=datetime.now(UTC), versao_aprovada=1, justificativa="ok ok")
    pub = projetar_publica(d, datetime.now(UTC)).model_dump()
    assert pub["protocolo"] == "MTP-2026-000001"
    assert not {"verificacoes", "dados_extraidos", "modelo", "revisao"} & set(pub)
