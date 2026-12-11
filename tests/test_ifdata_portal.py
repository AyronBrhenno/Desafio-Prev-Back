"""Contrato oficial do portal IF.data: IDs lógicos, líder, unidades e falhas de esquema."""
from datetime import date

import pytest

from app.services import ifdata_portal as portal
from app.services import robo_bancos


def dados():
    cadastro = [{"c0": "100000001", "c33": "C0000001", "c2": "Banco Fictício - Prudencial", "c3": "b1",
                 "c27": "U", "c32": "S1", "c10": "MT"},
                {"c0": "100000002", "c33": "C0000002", "c2": "DTVM Fictícia - Prudencial", "c3": "b1",
                 "c27": "T", "c32": "S4", "c10": "MT"}]
    individuais = [{"c26": "U", "c3": "b1"}, {"c26": "T", "c3": "n2"}]
    infos = [{"id": 11, "n": "Ativo Total", "a": 1, "lid": 111},
             {"id": 12, "n": "Patrimônio Líquido", "a": 1, "lid": 112},
             {"id": 13, "n": "Lucro Líquido", "a": 1, "lid": 113},
             {"id": 14, "n": "Índice de Basileia", "a": 5, "lid": 114}]
    data = {"dt": 202606, "files": [{"f": "pasta/cadastro202606_1009.json"},
        {"f": "pasta/trel.json", "trel": {"n": "Resumo", "s": [{"id": 1009}],
         "c": [{"ifd": i["id"]} for i in infos]}}]}
    areas = {1: {"values": [{"e": 100000001, "v": [{"i": 111, "v": 1e12}, {"i": 112, "v": 1e11}, {"i": 113, "v": 1e10}]},
                             {"e": 100000002, "v": [{"i": 111, "v": 1e12}, {"i": 112, "v": 1e11}]}]},
             5: {"values": [{"e": 100000001, "v": [{"i": 114, "v": 0.18}]},
                             {"e": 100000002, "v": [{"i": 114, "v": 0.18}]}]}}
    return data, infos, cadastro, individuais, areas


def test_portal_preserva_unidades_resolve_lid_e_exclui_lider_nao_bancaria():
    d, infos, cad, individuais, areas = dados()
    refs = portal.referencias(d, infos, robo_bancos.COLUNAS)
    r = robo_bancos.ranquear(portal.normalizar(d, cad, refs, areas, individuais))
    assert r["total_bancos"] == 1 and r["canal_coleta"] == "portal_ifdata"
    banco = r["bancos"][0]
    assert banco["ativo_total"] == 1e12 and banco["basileia"] == 0.18
    assert banco["roe"] == 0.2 and banco["codigo"] == "C0000001"


def test_somente_datas_publicadas_e_nao_futuras_sao_selecionadas():
    d, *_ = dados()
    futuro = {"dt": 202703, "files": [{"f": "pasta/cadastro202703_1009.json"}]}
    assert portal.selecionar([d, futuro], date(2026, 12, 11))["dt"] == 202606
    with pytest.raises(ValueError):
        portal.selecionar([futuro], date(2026, 12, 11))


def test_arquivo_ausente_ou_valores_invalidos_nao_geram_sucesso():
    d, infos, cad, individuais, areas = dados()
    refs = portal.referencias(d, infos, robo_bancos.COLUNAS)
    with pytest.raises(ValueError):
        portal.normalizar(d, cad, refs, {1: areas[1]}, individuais)
    areas[1]["values"][0]["v"][0]["v"] = float("nan")
    with pytest.raises(ValueError):
        portal.normalizar(d, cad, refs, areas, individuais)
