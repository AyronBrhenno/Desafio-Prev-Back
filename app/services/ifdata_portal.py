"""Canal oficial usado pelo site IF.data; converte seus metadados para o contrato do robô.

Sem executar as expressões JavaScript dos relatórios: usa somente IDs, áreas e valores publicados.
"""
from __future__ import annotations

import math
import re
from datetime import date

PORTAL = "https://www3.bcb.gov.br/ifdata/rest"
TIPO_PRUDENCIAL = 1009


def _colunas(colunas):
    for c in colunas:
        yield c
        yield from _colunas(c.get("sc", []))


def selecionar(catalogo: list[dict], hoje: date) -> dict:
    datas = [d for d in catalogo if 202503 <= int(d["dt"]) <= int(hoje.strftime("%Y%m"))
             and any(f"cadastro{d['dt']}_{TIPO_PRUDENCIAL}.json" in f["f"] for f in d["files"])]
    if not datas:
        raise ValueError("O portal IF.data não publicou uma data-base compatível.")
    return max(datas, key=lambda d: int(d["dt"]))


def referencias(data: dict, infos: list[dict], nomes: dict[str, str]) -> dict[int, dict]:
    metadados = {int(i["id"]): i for i in infos}
    relatorios = [f["trel"] for f in data["files"] if f.get("trel")
                 and any(int(t["id"]) == TIPO_PRUDENCIAL for t in f["trel"].get("s", []))]
    selecionadas = {}
    for rel in relatorios:
        if rel["n"] != "Resumo" and not rel["n"].endswith("de Capital"):
            continue
        for col in _colunas(rel["c"]):
            info = metadados.get(int(col["ifd"]))
            if info is None:
                continue
            chave = next((k for k, prefixo in nomes.items() if info["n"].startswith(prefixo)), None)
            if chave:
                selecionadas[int(info["id"])] = {"nome": info["n"], "chave": chave,
                    "area": int(info["a"]), "lid": int(info.get("lid") or info["id"])}
    if not {"ativo_total", "patrimonio_liquido", "basileia"} <= {x["chave"] for x in selecionadas.values()}:
        raise ValueError("Metadados do IF.data não contêm os indicadores necessários.")
    return selecionadas


def normalizar(data: dict, cadastro: list[dict], refs: dict[int, dict], areas: dict[int, dict],
               individuais: list[dict]) -> dict:
    # TCB do conglomerado pode ser B1 mesmo quando a líder é uma DTVM/IP/financeira.
    # Relacione o tipo da líder (c27) à categoria das instituições individuais (c26/c3).
    tipos: dict[str, set[str]] = {}
    for c in individuais:
        tipos.setdefault(c["c26"], set()).add(c["c3"].upper())
    elegiveis = {t for t, classes in tipos.items() if classes and classes <= {"B1", "B2", "B4"}}
    cadastro = [c for c in cadastro if c.get("c27") in elegiveis]
    entidades = {str(c["c0"]): c for c in cadastro}
    cadastro_saida = [{"CodInst": str(c.get("c33") or c["c0"]), "NomeInstituicao": c["c2"],
        "Tcb": c["c3"].upper(), "Sr": c.get("c32") or c.get("c12"), "Uf": c.get("c10"),
        "SegmentoTb": {"B1": "Banco comercial ou múltiplo", "B2": "Banco de investimento ou câmbio",
                       "B4": "Banco de desenvolvimento"}.get(c["c3"].upper(), c["c3"]),
        "CodConglomeradoPrudencial": None, "CnpjInstituicaoLider": None} for c in cadastro]
    linhas = []
    for area_id in {ref["area"] for ref in refs.values()}:
        if area_id not in areas:
            raise ValueError("Arquivo de indicadores ausente: atualização não concluída.")
        metadados_area = [(i, r) for i, r in refs.items() if r["area"] == area_id]
        for entidade in areas[area_id]["values"]:
            cad = entidades.get(str(entidade["e"]))
            if cad is None:
                continue
            valores = {int(v["i"]): v.get("v") for v in entidade["v"]}
            for _, ref in metadados_area:
                valor = valores.get(ref["lid"])
                if valor is not None:
                    valor = float(valor)
                    if not math.isfinite(valor):
                        raise ValueError("Indicador não finito retornado pelo IF.data.")
                    linhas.append({"CodInst": str(cad.get("c33") or cad["c0"]), "NomeColuna": ref["nome"], "Saldo": valor})
    if not linhas:
        raise ValueError("O IF.data não retornou indicadores utilizáveis.")
    return {"anomes": str(data["dt"]), "cadastro": cadastro_saida, "resumo": linhas, "capital": [],
            "canal_coleta": "portal_ifdata", "url_catalogo": PORTAL + "/relatorios2025a2030"}


def coletar(cliente, obter_json, hoje: date, nomes: dict[str, str]) -> dict:
    catalogo = obter_json(cliente, PORTAL + "/relatorios2025a2030")
    data = selecionar(catalogo, hoje)

    def arquivo(nome):
        caminho = next(f["f"] for f in data["files"] if f["f"].endswith("/" + nome))
        if ".." in caminho or not re.fullmatch(r"[\w/.-]+\.json", caminho):
            raise ValueError("Referência de arquivo IF.data inválida.")
        return obter_json(cliente, PORTAL + "/arquivos", params={"nomeArquivo": caminho})

    cadastro = arquivo(f"cadastro{data['dt']}_{TIPO_PRUDENCIAL}.json")
    individuais = arquivo(f"cadastro{data['dt']}_1006.json")
    infos = arquivo(f"info{data['dt']}.json")
    refs = referencias(data, infos, nomes)
    areas = {a: arquivo(f"dados{data['dt']}_{a}.json") for a in sorted({r["area"] for r in refs.values()})}
    return normalizar(data, cadastro, refs, areas, individuais)
