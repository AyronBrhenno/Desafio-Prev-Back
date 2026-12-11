"""Robô de solidez bancária — consulta o IF.data do Banco Central e ranqueia bancos como contraparte do RPPS.

Fontes públicas (sem autenticação):
- IF.data (Olinda/BCB): cadastro das instituições, relatório 1 (Resumo) e relatório 5 (Informações de Capital),
  por conglomerado prudencial (TipoInstituicao=1), na data-base trimestral mais recente publicada.
- SGS/BCB: meta Selic (série 432) e IPCA acumulado em 12 meses (série 13522), como contexto de mercado.

O resultado é APOIO À DECISÃO do Comitê de Investimentos: mede solidez/risco de contraparte do emissor
(capital, alavancagem, rentabilidade, porte). Não mede taxa oferecida (o BCB não publica taxas de CDB/LF por banco)
e não substitui o credenciamento, a Política de Investimentos nem a verificação de enquadramento na
Resolução CMN nº 4.963/2021 e na lista de instituições habilitadas publicada pelo Ministério da Previdência.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings

log = logging.getLogger("mtprev.robo_bancos")

OLINDA = "https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata"
SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{serie}/dados/ultimos/1?formato=json"
# O Olinda às vezes fica lento/fora do ar: cada chamada tem tempo limite e a execução inteira tem um prazo.
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
PRAZO_TOTAL_S = 300
SNAPSHOT = Path(__file__).parent / "dados" / "ranking_bancos_inicial.json"

# Colunas do IF.data (os nomes trazem sufixos como "\n(e)"; a comparação é por prefixo).
COLUNAS = {
    "ativo_total": "Ativo Total",
    "patrimonio_liquido": "Patrimônio Líquido",
    "lucro_liquido": "Lucro Líquido",
    "captacoes": "Captações",
    "basileia": "Índice de Basileia",
    "imobilizacao": "Índice de Imobilização",
    "capital_principal": "Índice de Capital Principal",
    "alavancagem": "Razão de Alavancagem",
}

# Critérios da nota (0–100): percentil do banco entre os elegíveis, ponderado. maior=True → quanto maior, melhor.
CRITERIOS = [
    {"chave": "basileia", "nome": "Índice de Basileia", "peso": 25, "maior": True},
    {"chave": "capital_principal", "nome": "Índice de Capital Principal", "peso": 20, "maior": True},
    {"chave": "alavancagem", "nome": "Razão de Alavancagem", "peso": 15, "maior": True},
    {"chave": "roe", "nome": "Rentabilidade (ROE anualizado)", "peso": 15, "maior": True},
    {"chave": "imobilizacao", "nome": "Índice de Imobilização", "peso": 5, "maior": False},
    {"chave": "porte", "nome": "Porte (ativo total, escala log)", "peso": 20, "maior": True},
]

# Sinais de alerta (referências prudenciais usuais; conferir a regulamentação vigente).
BASILEIA_MIN = 0.105  # PR mínimo de 8% + adicional de conservação de 2,5%
ALAVANCAGEM_MIN = 0.03
IMOBILIZACAO_MAX = 0.50
SEGMENTOS_PADRAO = ("S1", "S2", "S3", "S4")
# Bancos comerciais/múltiplos/CEF (B1), de investimento/câmbio (B2) e de desenvolvimento (B4); cooperativas (B3*) ficam fora.
TIPOS_BANCO = ("B1", "B2", "B4")


# ------------------------------------------------------------------ coleta
class PrazoEsgotado(RuntimeError):
    pass


_prazo: float | None = None


def _get_json(cliente: httpx.Client, url: str, params: dict | None = None) -> Any:
    if _prazo is not None and time.monotonic() > _prazo:
        raise PrazoEsgotado(f"O Banco Central não respondeu em {PRAZO_TOTAL_S // 60} minutos.")
    r = cliente.get(url, params=params)
    r.raise_for_status()
    return r.json()


def _valores(cliente: httpx.Client, anomes: str, relatorio: str) -> list[dict]:
    url = (f"{OLINDA}/IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,Relatorio=@Relatorio)"
           f"?@AnoMes={anomes}&@TipoInstituicao=1&@Relatorio='{relatorio}'&$format=json")
    return _get_json(cliente, url)["value"]


def _datas_base_candidatas(hoje: date, quantas: int = 6) -> list[str]:
    """Trimestres (03/06/09/12) do mais recente para o mais antigo."""
    ano, mes = hoje.year, hoje.month - (hoje.month - 1) % 3 + 2  # fim do trimestre corrente
    saida = []
    for _ in range(quantas):
        saida.append(f"{ano}{mes:02d}")
        mes -= 3
        if mes <= 0:
            mes += 12
            ano -= 1
    return saida


def _ultima_data_base(cliente: httpx.Client, hoje: date) -> str:
    ultima_falha = None
    for am in _datas_base_candidatas(hoje):
        # Um trimestre ainda em curso não tem demonstrativo fechado/publicado.
        if am >= hoje.strftime("%Y%m"):
            continue
        url = (f"{OLINDA}/IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,Relatorio=@Relatorio)"
               f"?@AnoMes={am}&@TipoInstituicao=1&@Relatorio='1'&$top=1&$format=json")
        try:
            if _get_json(cliente, url)["value"]:
                return am
        except httpx.HTTPStatusError as e:
            # IF.data também responde 500 para datas sem publicação; tente a anterior.
            if e.response.status_code not in (400, 404, 500):
                raise
            ultima_falha = e
            log.warning("ifdata_data_base_indisponivel data_base=%s http=%s", am, e.response.status_code)
    if ultima_falha is not None:
        raise ultima_falha
    raise RuntimeError("Nenhuma data-base do IF.data encontrada nos últimos trimestres.")


def _serie_sgs(cliente: httpx.Client, serie: int) -> dict | None:
    try:
        d = _get_json(cliente, SGS.format(serie=serie))
        return {"data": d[0]["data"], "valor": float(d[0]["valor"])} if d else None
    except Exception:  # contexto opcional: falha no SGS não derruba o ranking
        log.warning("sgs_indisponivel", extra={"serie": serie})
        return None


def coletar(hoje: date | None = None) -> dict:
    """Baixa os dados brutos do BCB (rede). Separado de `ranquear` para permitir teste sem rede."""
    hoje = hoje or date.today()
    with httpx.Client(timeout=TIMEOUT, headers={"Accept": "application/json"}, follow_redirects=True) as c:
        from app.services import ifdata_portal
        try:
            bruto = ifdata_portal.coletar(c, _get_json, hoje, COLUNAS)
        except (httpx.HTTPError, ValueError, KeyError, StopIteration, TypeError):
            log.warning("ifdata_portal_indisponivel_tentando_olinda")
            anomes = _ultima_data_base(c, hoje)
            cadastro = _get_json(c, f"{OLINDA}/IfDataCadastro(AnoMes=@AnoMes)?@AnoMes={anomes}&$format=json")["value"]
            bruto = {"anomes": anomes, "cadastro": cadastro, "resumo": _valores(c, anomes, "1"),
                     "capital": _valores(c, anomes, "5"), "canal_coleta": "olinda"}
        return {**bruto, "selic_meta": _serie_sgs(c, 432), "ipca_12m": _serie_sgs(c, 13522)}


# ------------------------------------------------------------------ cálculo
def _coluna(nome: str) -> str | None:
    for chave, prefixo in COLUNAS.items():
        if nome.startswith(prefixo):
            return chave
    return None


def _percentis(valores: dict[str, float], maior: bool) -> dict[str, float]:
    """Percentil (0–1) de cada instituição; empates recebem a média das posições."""
    ordem = sorted(valores.items(), key=lambda kv: kv[1], reverse=not maior)
    n = len(ordem)
    if n == 1:
        return {ordem[0][0]: 1.0}
    saida: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordem[j + 1][1] == ordem[i][1]:
            j += 1
        p = ((i + j) / 2) / (n - 1)
        for k in range(i, j + 1):
            saida[ordem[k][0]] = p
        i = j + 1
    return saida


def ranquear(bruto: dict, segmentos: tuple[str, ...] = SEGMENTOS_PADRAO) -> dict:
    anomes: str = bruto["anomes"]
    meses = 6 if anomes[-2:] in ("06", "12") else 3  # contas de resultado do IF.data: semestre (jun/dez) ou trimestre

    # Nome/segmento: conglomerado → instituição líder; instituição independente → o próprio cadastro.
    por_cod = {c["CodInst"]: c for c in bruto["cadastro"]}
    for c in bruto["cadastro"]:
        cong = c.get("CodConglomeradoPrudencial")
        if cong and c.get("CnpjInstituicaoLider") == c["CodInst"]:
            por_cod[cong] = c

    dados: dict[str, dict[str, float]] = {}
    for linha in bruto["resumo"] + bruto["capital"]:
        chave = _coluna(linha["NomeColuna"])
        if chave and linha.get("Saldo") is not None:
            dados.setdefault(linha["CodInst"], {})[chave] = float(linha["Saldo"])

    elegiveis: list[dict] = []
    for cod, v in dados.items():
        cad = por_cod.get(cod)
        if not cad or cad.get("Tcb") not in TIPOS_BANCO:
            continue
        if cad.get("Sr") not in segmentos:
            continue
        if not all(k in v for k in ("ativo_total", "patrimonio_liquido", "basileia")):
            continue
        pl = v["patrimonio_liquido"]
        roe = (v.get("lucro_liquido", 0.0) / pl) * (12 / meses) if pl > 0 else None
        elegiveis.append({
            "codigo": cod,
            "nome": cad["NomeInstituicao"],
            "segmento": cad.get("Sr"),
            "tipo": cad.get("SegmentoTb"),
            "uf": cad.get("Uf"),
            "ativo_total": v["ativo_total"],
            "patrimonio_liquido": pl,
            "lucro_liquido": v.get("lucro_liquido"),
            "captacoes": v.get("captacoes"),
            "basileia": v.get("basileia"),
            "capital_principal": v.get("capital_principal"),
            "alavancagem": v.get("alavancagem"),
            "imobilizacao": v.get("imobilizacao"),
            "roe": roe,
            "porte": math.log10(v["ativo_total"]) if v["ativo_total"] > 0 else None,
        })

    # Nota ponderada; critério ausente não pontua (peso redistribuído entre os presentes).
    notas: dict[str, dict[str, float]] = {b["codigo"]: {} for b in elegiveis}
    for crit in CRITERIOS:
        vals = {b["codigo"]: b[crit["chave"]] for b in elegiveis if b[crit["chave"]] is not None}
        for cod, p in _percentis(vals, crit["maior"]).items():
            notas[cod][crit["chave"]] = p
    pesos = {c["chave"]: c["peso"] for c in CRITERIOS}
    for b in elegiveis:
        n = notas[b["codigo"]]
        soma_pesos = sum(pesos[k] for k in n)
        b["nota"] = round(100 * sum(pesos[k] * p for k, p in n.items()) / soma_pesos, 1) if soma_pesos else 0.0
        b["notas_criterio"] = {k: round(100 * p, 1) for k, p in n.items()}
        alertas = []
        if b["patrimonio_liquido"] <= 0:
            alertas.append("Patrimônio líquido não positivo")
        if b["basileia"] is not None and b["basileia"] < BASILEIA_MIN:
            alertas.append(f"Basileia abaixo de {BASILEIA_MIN:.1%}".replace(".", ","))
        if b["alavancagem"] is not None and b["alavancagem"] < ALAVANCAGEM_MIN:
            alertas.append("Razão de alavancagem abaixo de 3%")
        if b["imobilizacao"] is not None and b["imobilizacao"] > IMOBILIZACAO_MAX:
            alertas.append("Imobilização acima de 50%")
        if (b["lucro_liquido"] or 0) < 0:
            alertas.append("Prejuízo no período")
        b["alertas"] = alertas
        b["situacao"] = "atencao" if alertas else "regular"

    elegiveis.sort(key=lambda b: (b["situacao"] != "regular", -b["nota"]))
    for i, b in enumerate(elegiveis, 1):
        b["posicao"] = i

    return {
        "data_base": f"{anomes[-2:]}/{anomes[:4]}",
        "anomes": anomes,
        "gerado_em": datetime.now(UTC).isoformat(),
        "segmentos": list(segmentos),
        "meses_resultado": meses,
        "total_bancos": len(elegiveis),
        "contexto": {"selic_meta": bruto.get("selic_meta"), "ipca_12m": bruto.get("ipca_12m")},
        "criterios": CRITERIOS,
        "referencias": {"basileia_min": BASILEIA_MIN, "alavancagem_min": ALAVANCAGEM_MIN, "imobilizacao_max": IMOBILIZACAO_MAX},
        "fontes": [
            {"nome": "IF.data — Banco Central do Brasil", "url": "https://www3.bcb.gov.br/ifdata/"},
            {"nome": "SGS — Banco Central do Brasil", "url": "https://www3.bcb.gov.br/sgspub/"},
        ],
        "bancos": elegiveis,
        "canal_coleta": bruto.get("canal_coleta", "olinda"),
    }


# ------------------------------------------------------------------ execução em segundo plano + cache em disco
def _arquivo() -> Path:
    return get_settings().storage_dir / "robo_bancos" / "ranking.json"


def atualizar() -> dict:
    """Executa o robô (coleta + ranking) e grava o resultado. Usado pela tarefa agendada e pela execução manual."""
    global _prazo
    _prazo = time.monotonic() + PRAZO_TOTAL_S
    try:
        resultado = ranquear(coletar())
    finally:
        _prazo = None
    resultado["origem"] = "bcb"
    destino = _arquivo()
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".tmp")
    tmp.write_text(json.dumps(resultado, ensure_ascii=False), encoding="utf-8")
    tmp.replace(destino)
    log.info("robo_bancos_atualizado", extra={"data_base": resultado["data_base"], "bancos": resultado["total_bancos"]})
    return resultado


def ultimo() -> dict | None:
    """Último ranking salvo; sem nenhum, devolve o retrato inicial que acompanha o sistema (IF.data 06/2026)."""
    arq = _arquivo()
    if arq.exists():
        return json.loads(arq.read_text(encoding="utf-8"))
    if SNAPSHOT.exists():
        return {**json.loads(SNAPSHOT.read_text(encoding="utf-8")), "origem": "snapshot"}
    return None


_execucao: dict[str, Any] = {"executando": False, "iniciado_em": None, "terminado_em": None, "erro": None}
_trava = threading.Lock()


def _rodar() -> None:
    erro = None
    try:
        atualizar()
    except Exception as e:  # falha do BCB: mantém o último ranking salvo e informa o erro na tela
        log.warning("robo_bancos_falhou", extra={"erro": f"{type(e).__name__}: {e}"})
        if isinstance(e, (PrazoEsgotado, httpx.TimeoutException)):
            erro = "A consulta ao Banco Central excedeu o tempo de espera. Tente novamente mais tarde."
        elif isinstance(e, httpx.HTTPStatusError):
            erro = f"O serviço IF.data retornou HTTP {e.response.status_code}. A atualização não foi concluída."
        elif isinstance(e, httpx.RequestError):
            erro = "Não foi possível conectar ao Banco Central. Tente novamente mais tarde."
        else:
            erro = "Falha no processamento da atualização. Consulte o registro técnico da operação."
    with _trava:
        _execucao.update(executando=False, terminado_em=datetime.now(UTC).isoformat(), erro=erro)


def iniciar() -> tuple[bool, dict]:
    """Dispara o robô em segundo plano. Retorna (iniciou?, estado)."""
    with _trava:
        if _execucao["executando"]:
            return False, dict(_execucao)
        _execucao.update(executando=True, iniciado_em=datetime.now(UTC).isoformat(), terminado_em=None, erro=None)
        estado = dict(_execucao)
    threading.Thread(target=_rodar, name="robo-bancos", daemon=True).start()
    return True, estado


def estado() -> dict:
    with _trava:
        return dict(_execucao)
