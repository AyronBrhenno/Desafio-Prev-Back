"""Publica o painel local pela API do Superset. Reexecutar atualiza o mesmo painel."""

import json
import os

import requests
from sqlalchemy.engine import URL


BASE = "http://127.0.0.1:8088"
SCHEMA = "bi_tchapia"
SLUG = "tchapia-indicadores"
PAINEL = "TchapIA · Indicadores locais"
BANCO = "TchapIA · Visões analíticas"

TABELAS = {
    "tempo_custo_diarios": ("IA · Tempo, tokens e custo por etapa", ["dia", "servico", "origem", "etapa", "modelo",
        "medicoes", "chamadas_com_tokens", "chamadas_com_custo", "tokens_entrada", "tokens_saida", "tokens_totais",
        "custo_estimado_usd", "mediana_ms", "p90_ms"]),
    "falhas_chat_diarias": ("Chat · Motivos das falhas de fundamentação", ["dia", "servico", "motivo", "ocorrencias", "sem_fontes"]),
    "chat_diario": ("Chat · Cobertura por serviço", ["dia", "servico", "canal", "interacoes",
        "conversas_autenticadas_no_dia", "orientacoes", "orientacoes_com_fonte", "orientacoes_sem_fonte", "cobertura_percentual"]),
    "fontes_diarias": ("Chat · Fontes mais citadas", ["dia", "servico", "fonte", "url", "respostas_que_citaram"]),
    "workflows_diarios": ("Workflows · n8n, recuperação e latência", ["dia", "servico", "jobs", "concluidos",
        "concluidos_n8n", "n8n_primeira_tentativa", "recuperados_python", "jobs_com_falha", "mediana_s", "p90_s"]),
    "erros_workflow_diarios": ("Workflows · Erros por classe", ["dia", "servico", "classe_erro", "falhas"]),
    "pedidos_diarios": ("Pedidos · Situação e tempo até revisão", ["dia", "servico", "situacao", "pedidos", "revisados",
        "aguardando_revisao", "mediana_ate_revisao_h", "p90_ate_revisao_h"]),
    "pendencias_diarias": ("Pedidos · Pendências por tipo", ["dia", "servico", "tipo", "situacao", "pendencias"]),
    "referencia_diaria": ("Qualidade · Perguntas de referência", ["dia", "servico", "rodada", "casos",
        "com_fonte_esperada", "revisados", "respostas_validadas"]),
    "referencia_casos": ("Qualidade · Resultado por pergunta", ["dia", "servico", "rodada", "caso", "fonte_esperada_ok", "resposta_validada"]),
    "acervo_atual": ("Acervo · Fontes, verificação e indexação", ["dia", "servico", "fonte", "url", "situacao_vigencia",
        "estado_monitoramento", "ultima_verificacao", "ultima_indexacao", "dias_desde_indexacao", "estado_indexacao"]),
    "jornada_diaria": ("Jornada · Formulários até o envio", ["dia", "servico", "iniciados", "campos_completos",
        "abertos_no_portal", "enviados", "cancelados"]),
}


def requisitar(sessao, metodo, rota, **kwargs):
    resposta = sessao.request(metodo, BASE + "/api/v1/" + rota, timeout=45, **kwargs)
    if not resposta.ok:
        # A resposta da API pode incluir parâmetros da conexão. Mantenha a saída restrita.
        raise RuntimeError(f"Superset {metodo} {rota} retornou HTTP {resposta.status_code}.")
    return resposta.json()


def obter_ou_criar(sessao, rota, corpo, corresponde, atualizar=False):
    tamanho = 100
    pagina = 0
    while True:
        resposta = requisitar(sessao, "GET", rota, params={"q": f"(page:{pagina},page_size:{tamanho})"})
        existente = next((obj for obj in resposta["result"] if corresponde(obj)), None)
        if existente:
            ident = existente["id"]
            if atualizar:
                requisitar(sessao, "PUT", f"{rota}{ident}", json=corpo)
            return ident
        pagina += 1
        if pagina * tamanho >= resposta["count"]:
            break
    return requisitar(sessao, "POST", rota, json=corpo)["id"]


def layout(ids):
    pos = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"id": "ROOT_ID", "type": "ROOT", "children": ["GRID_ID"]},
        "GRID_ID": {"id": "GRID_ID", "type": "GRID", "parents": ["ROOT_ID"], "children": []},
        "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": PAINEL}},
    }
    for index, grupo in enumerate([ids[:4], ids[4:8], *[[grafico] for grafico in ids[8:]]]):
        linha = f"ROW-tchapia-{index}"
        pais = ["ROOT_ID", "GRID_ID"]
        pos["GRID_ID"]["children"].append(linha)
        pos[linha] = {"id": linha, "type": "ROW", "parents": pais, "children": [], "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        for ident, titulo in grupo:
            item = f"CHART-{ident}"
            pos[linha]["children"].append(item)
            pos[item] = {"id": item, "type": "CHART", "children": [], "parents": [*pais, linha],
                         "meta": {"chartId": ident, "sliceName": titulo, "width": 3 if index < 2 else 12,
                                  "height": 18 if index < 2 else 35}}
    return pos


def filtros(dataset):
    base = {"defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}},
            "cascadeParentIds": [], "scope": {"rootPath": ["ROOT_ID"], "excluded": []}, "type": "NATIVE_FILTER"}
    return [
        {**base, "id": "NATIVE_FILTER-periodo", "name": "Período", "filterType": "filter_time", "targets": [{}],
         "controlValues": {"enableEmptyFilter": False}},
        {**base, "id": "NATIVE_FILTER-servico", "name": "Serviço", "filterType": "filter_select",
         "targets": [{"datasetId": dataset, "column": {"name": "servico"}}],
         "controlValues": {"multiSelect": True, "inverseSelection": False, "defaultToFirstItem": False,
                           "enableEmptyFilter": False, "searchAllOptions": False}},
    ]


def main():
    with requests.Session() as sessao:
        token = requisitar(sessao, "POST", "security/login", json={
            "username": "tchapia_admin", "password": os.environ["SUPERSET_ADMIN_PASSWORD"], "provider": "db",
        })["access_token"]
        sessao.headers["Authorization"] = f"Bearer {token}"
        sessao.headers["X-CSRFToken"] = requisitar(sessao, "GET", "security/csrf_token/")["result"]
        sessao.headers["Referer"] = BASE + "/"
        uri = URL.create("postgresql+psycopg2", username="tchapia_bi", password=os.environ["MTPREV_BI_PASSWORD"],
                         host=os.getenv("MTPREV_BI_HOST", "db"), port=int(os.getenv("MTPREV_BI_PORT", "5432")),
                         database=os.environ["MTPREV_BI_DATABASE"])
        banco = obter_ou_criar(sessao, "database/", {"database_name": BANCO,
            "sqlalchemy_uri": uri.render_as_string(hide_password=False), "expose_in_sqllab": False, "allow_dml": False},
            lambda d: d["database_name"] == BANCO, atualizar=True)
        datasets = {tabela: obter_ou_criar(sessao, "dataset/", {"database": banco, "schema": SCHEMA, "table_name": tabela},
                    lambda d: d["table_name"] == tabela and d["schema"] == SCHEMA) for tabela in TABELAS}
        painel = obter_ou_criar(sessao, "dashboard/", {"dashboard_title": PAINEL, "slug": SLUG, "published": True},
                               lambda d: d["slug"] == SLUG)

        def grafico(titulo, tabela, tipo, params):
            dataset = datasets[tabela]
            config = {"datasource": f"{dataset}__table", "viz_type": tipo, "granularity_sqla": "dia", "time_range": "No filter", **params}
            ident = obter_ou_criar(sessao, "chart/", {"slice_name": titulo, "viz_type": tipo, "datasource_type": "table",
                "datasource_id": dataset, "params": json.dumps(config, ensure_ascii=False), "dashboards": [painel]},
                lambda d: d["slice_name"] == titulo, atualizar=True)
            return ident, titulo

        indicadores = [
            ("Tokens de entrada", "tempo_custo_diarios", "SUM(tokens_entrada)", ",d"),
            ("Tokens de saída", "tempo_custo_diarios", "SUM(tokens_saida)", ",d"),
            ("Tokens totais", "tempo_custo_diarios", "SUM(tokens_totais)", ",d"),
            ("Custo estimado (USD)", "tempo_custo_diarios", "SUM(custo_estimado_usd)", ".6f"),
            ("Pedidos recebidos", "pedidos_diarios", "SUM(pedidos)", ",d"),
            ("Respostas com fontes (%)", "chat_diario", "100.0 * SUM(orientacoes_com_fonte) / NULLIF(SUM(orientacoes), 0)", ".1f"),
            ("n8n na primeira tentativa (%)", "workflows_diarios", "100.0 * SUM(n8n_primeira_tentativa) / NULLIF(SUM(jobs), 0)", ".1f"),
            ("Aguardando revisão", "pedidos_diarios", "SUM(aguardando_revisao)", ",d"),
        ]
        ids = [grafico(titulo, tabela, "big_number_total", {"metric": {"expressionType": "SQL", "sqlExpression": sql,
                "label": titulo, "optionName": tabela + str(indice)}, "y_axis_format": formato})
               for indice, (titulo, tabela, sql, formato) in enumerate(indicadores)]
        ids.extend(grafico(titulo, tabela, "table", {"query_mode": "raw", "all_columns": colunas, "row_limit": 100,
                      "order_by_cols": [json.dumps(["dia", False])], "page_length": 10})
                   for tabela, (titulo, colunas) in TABELAS.items())
        requisitar(sessao, "PUT", f"dashboard/{painel}", json={"position_json": json.dumps(layout(ids), ensure_ascii=False),
            "json_metadata": json.dumps({"native_filter_configuration": filtros(datasets["chat_diario"])}, ensure_ascii=False)})
        print(f"Painel publicado com {len(ids)} gráficos e {len(datasets)} conjuntos de dados em /superset/dashboard/{SLUG}/")


if __name__ == "__main__":
    main()
