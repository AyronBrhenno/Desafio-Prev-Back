"""Robô de solidez bancária: cálculo do ranking com dados sintéticos no formato do IF.data (sem rede)."""

from __future__ import annotations

from datetime import date

from app.services import robo_bancos


def _cad(cod, nome, tcb="B1", sr="S1", cong=None):
    return {"CodInst": cod, "NomeInstituicao": nome, "Tcb": tcb, "Sr": sr, "SegmentoTb": "Banco Múltiplo", "Uf": "MT",
            "CodConglomeradoPrudencial": cong, "CnpjInstituicaoLider": cod if cong else None}


def _val(cod, **v):
    nomes = {"ativo_total": "Ativo Total", "patrimonio_liquido": "Patrimônio Líquido", "lucro_liquido": "Lucro Líquido",
             "basileia": "Índice de Basileia", "imobilizacao": "Índice de Imobilização",
             "capital_principal": "Índice de Capital Principal \n(l) = (a) / (j)", "alavancagem": "Razão de Alavancagem \n(o) = (c) / (k)"}
    return [{"CodInst": cod, "NomeColuna": nomes[k], "Saldo": x} for k, x in v.items()]


def _bruto():
    forte = dict(ativo_total=1e12, patrimonio_liquido=1e11, lucro_liquido=1e10, basileia=0.18, imobilizacao=0.1,
                 capital_principal=0.14, alavancagem=0.08)
    medio = dict(ativo_total=1e11, patrimonio_liquido=1e10, lucro_liquido=5e8, basileia=0.14, imobilizacao=0.3,
                 capital_principal=0.11, alavancagem=0.06)
    fraco = dict(ativo_total=1e10, patrimonio_liquido=1e9, lucro_liquido=-1e8, basileia=0.09, imobilizacao=0.6,
                 capital_principal=0.07, alavancagem=0.025)
    return {
        "anomes": "202606",
        "cadastro": [_cad("11111111", "BANCO FORTE S.A.", cong="C0000001"), _cad("22222222", "BANCO MEDIO S.A.", sr="S2"),
                     _cad("33333333", "BANCO FRACO S.A.", sr="S3"), _cad("44444444", "COOPERATIVA X", tcb="B3S", sr="S3"),
                     _cad("55555555", "BANCO PEQUENO S.A.", sr="S5")],
        "resumo": _val("C0000001", **forte) + _val("22222222", **medio) + _val("33333333", **fraco)
                  + _val("44444444", **forte) + _val("55555555", **forte),
        "capital": [],
        "selic_meta": {"data": "01/12/2026", "valor": 13.75},
        "ipca_12m": None,
    }


def test_ranking_ordena_por_solidez_e_marca_alertas():
    r = robo_bancos.ranquear(_bruto())
    nomes = [b["nome"] for b in r["bancos"]]
    assert nomes == ["BANCO FORTE S.A.", "BANCO MEDIO S.A.", "BANCO FRACO S.A."]  # cooperativa e S5 ficam de fora
    forte, medio, fraco = r["bancos"]
    assert forte["codigo"] == "C0000001" and forte["nota"] == 100.0 and forte["alertas"] == []
    assert abs(forte["roe"] - 0.2) < 1e-9  # lucro semestral anualizado (×2)
    assert fraco["situacao"] == "atencao" and fraco["nota"] == 0.0
    assert {"Prejuízo no período", "Razão de alavancagem abaixo de 3%", "Imobilização acima de 50%"} <= set(fraco["alertas"])
    assert any(a.startswith("Basileia abaixo") for a in fraco["alertas"])
    assert medio["posicao"] == 2 and r["data_base"] == "06/2026" and r["total_bancos"] == 3


def test_percentis_com_empate():
    p = robo_bancos._percentis({"a": 1.0, "b": 1.0, "c": 2.0}, maior=True)
    assert p == {"a": 0.25, "b": 0.25, "c": 1.0}


def test_datas_base_candidatas():
    assert robo_bancos._datas_base_candidatas(date(2026, 12, 10), 4) == ["202612", "202609", "202606", "202603"]
    assert robo_bancos._datas_base_candidatas(date(2027, 1, 5), 2) == ["202703", "202612"]


def test_ultima_data_nao_consulta_trimestre_aberto_e_recupera_500():
    import httpx
    consultadas = []
    def responder(request):
        am = request.url.params["@AnoMes"]
        consultadas.append(am)
        return httpx.Response(500 if am == "202609" else 200, json={"value": [{"ok": True}]}, request=request)
    with httpx.Client(transport=httpx.MockTransport(responder)) as c:
        assert robo_bancos._ultima_data_base(c, date(2026, 12, 11)) == "202606"
    assert consultadas == ["202609", "202606"]


def test_indisponibilidade_total_e_http_nao_sao_apresentados_como_sucesso():
    import httpx
    import pytest
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500, request=request))) as c:
        with pytest.raises(httpx.HTTPStatusError):
            robo_bancos._ultima_data_base(c, date(2026, 12, 11))


def test_ultimo_usa_retrato_inicial_quando_nao_ha_consulta(tmp_path, monkeypatch):
    monkeypatch.setattr(robo_bancos, "_arquivo", lambda: tmp_path / "ranking.json")
    r = robo_bancos.ultimo()
    assert r["origem"] == "snapshot" and r["total_bancos"] > 50 and r["bancos"][0]["posicao"] == 1
