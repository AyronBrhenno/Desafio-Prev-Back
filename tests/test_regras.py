"""Motor determinístico de simulação (Cartilha MTPrev fev/2026)."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.rules.aposentadoria import FONTE, EntradaSimulacao, simular

REF = date(2026, 6, 1)


def _entrada(**kw):
    base = {"sexo": "feminino", "data_nascimento": date(1960, 1, 1), "data_ingresso_servico_publico": date(1990, 1, 1),
            "tempo_contribuicao_anos": 36, "tempo_servico_publico_anos": 36, "tempo_cargo_anos": 36,
            "categoria_servidor": "geral", "data_referencia": REF}
    base.update(kw)
    return EntradaSimulacao(**base)


def _req(regra, nome):
    return next(r for r in regra.requisitos if r.nome.startswith(nome))


def test_ingresso_apos_reforma_usa_regra_geral_p13():
    r = simular(_entrada(data_ingresso_servico_publico=date(2021, 3, 1), tempo_servico_publico_anos=5, tempo_cargo_anos=5,
                         data_nascimento=date(1970, 1, 1), tempo_contribuicao_anos=26))
    assert r.situacao == "concluida" and r.grupo_regras == "regra_geral"
    regra = r.regras[0]
    idade = _req(regra, "Idade")
    assert "62" in idade.exigido and idade.pagina == 13 and idade.atende is False
    assert regra.atende is False and regra.projecao_data  # projeção calculada
    assert r.fonte["id"] == FONTE


def test_professora_regra_geral_exige_57_anos_p14():
    r = simular(_entrada(categoria_servidor="professor", data_ingresso_servico_publico=date(2021, 3, 1),
                         data_nascimento=date(1968, 1, 1), tempo_contribuicao_anos=30, tempo_servico_publico_anos=5,
                         tempo_cargo_anos=5))
    idade = _req(r.regras[0], "Idade")
    assert "57" in idade.exigido and idade.pagina == 14


def test_transicao_pontos_e_pedagio_avaliados():
    r = simular(_entrada())
    assert r.grupo_regras == "regras_transicao"
    assert {x.codigo for x in r.regras} >= {"T1-PONTOS", "T2-PEDAGIO"} or len(r.regras) == 2
    pontos = r.regras[0]
    req = _req(pontos, "Pontuação")
    assert "2026" in req.exigido and req.pagina in (26, 28)


def test_pedagio_sem_tempo_em_2020_registra_premissa():
    r = simular(_entrada())
    assert any("pedágio" in p.lower() or "21/08/2020" in p for p in r.premissas)


@pytest.mark.parametrize("cat", ["policial", "agentes_nocivos", "pessoa_com_deficiencia"])
def test_categorias_nao_implementadas_nao_concluem(cat):
    r = simular(_entrada(categoria_servidor=cat))
    assert r.situacao == "nao_concluida" and r.regras == []
    assert any("análise humana" in x for x in r.limitacoes)


def test_resultado_e_deterministico():
    assert simular(_entrada()).to_dict() == simular(_entrada()).to_dict()


def test_aviso_nao_promete_direito():
    d = simular(_entrada()).to_dict()
    assert "não constitui" in d["aviso"].lower()


@pytest.mark.parametrize("kw", [
    {"data_nascimento": date(2030, 1, 1)},
    {"tempo_cargo_anos": 40, "tempo_servico_publico_anos": 36},
    {"tempo_servico_publico_anos": 37},
    {"tempo_contribuicao_anos": -1},
])
def test_entradas_incoerentes_rejeitadas(kw):
    with pytest.raises(ValidationError):
        _entrada(**kw)
