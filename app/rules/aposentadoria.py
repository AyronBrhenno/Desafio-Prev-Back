"""Motor determinístico de simulação de aposentadoria voluntária (MTP02). Nenhuma parte usa IA.

Fonte única: Cartilha MTPrev — Regras de Aposentadoria e Pensão por Morte, versão 12/02/2026
(EC 103/2019 e EC Estadual 92/2020), documento DOC-cartilha-regras-2026-02 do acervo.
Cada requisito carrega a página de origem. Categorias sem regra implementada retornam
"nao_concluida". Conflitos detectados na própria fonte são reportados como inconclusivos.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

FONTE = "DOC-cartilha-regras-2026-02"
FONTE_TITULO = "Cartilha MTPrev — Regras de Aposentadoria e Pensão por Morte (versão 12/02/2026)"
VERSAO_REGRAS = "cartilha-2026-02/motor-1.0"
VIGENCIA_INICIO = date(2026, 2, 12)
MARCO_REFORMA = date(2020, 8, 21)  # EC Estadual 92/2020: ingresso até 21.08.2020 → regras de transição
AVISO = ("Simulação acadêmica e orientativa, baseada na Cartilha MTPrev (fev/2026). Não constitui reconhecimento, "
         "concessão ou promessa de direito previdenciário. A análise oficial é feita exclusivamente pelo MTPrev.")

Sexo = Literal["feminino", "masculino"]
Categoria = Literal["geral", "professor", "policial", "agentes_nocivos", "pessoa_com_deficiencia"]
NAO_IMPLEMENTADAS = {"policial", "agentes_nocivos", "pessoa_com_deficiencia"}


class EntradaSimulacao(BaseModel):
    sexo: Sexo
    data_nascimento: date
    data_ingresso_servico_publico: date
    tempo_contribuicao_anos: float = Field(ge=0, le=60)
    tempo_servico_publico_anos: float = Field(ge=0, le=60)
    tempo_cargo_anos: float = Field(ge=0, le=60)
    categoria_servidor: Categoria = "geral"
    tempo_contribuicao_em_21_08_2020_anos: float | None = Field(default=None, ge=0, le=60)
    data_referencia: date | None = None

    @model_validator(mode="after")
    def _coerencia(self) -> EntradaSimulacao:
        ref = self.data_referencia or date.today()
        if self.data_nascimento >= ref:
            raise ValueError("Data de nascimento deve ser anterior à data de referência.")
        if self.data_ingresso_servico_publico > ref:
            raise ValueError("Data de ingresso não pode ser futura.")
        if self.tempo_cargo_anos > self.tempo_servico_publico_anos + 0.01:
            raise ValueError("Tempo no cargo não pode exceder o tempo de serviço público.")
        if self.tempo_servico_publico_anos > self.tempo_contribuicao_anos + 0.01:
            raise ValueError("Tempo de serviço público não pode exceder o tempo total de contribuição.")
        return self


@dataclass
class Requisito:
    nome: str
    exigido: str
    informado: str
    atende: bool | None  # None = inconclusivo
    pagina: int
    observacao: str | None = None


@dataclass
class ResultadoRegra:
    codigo: str
    nome: str
    fundamento: str
    atende: bool | None
    requisitos: list[Requisito]
    projecao_data: str | None = None
    observacoes: list[str] = field(default_factory=list)


@dataclass
class ResultadoSimulacao:
    situacao: Literal["concluida", "nao_concluida"]
    data_referencia: str
    grupo_regras: str
    regras: list[ResultadoRegra]
    premissas: list[str]
    limitacoes: list[str]
    fonte: dict
    versao_regras: str = VERSAO_REGRAS
    aviso: str = AVISO

    def to_dict(self) -> dict:
        return asdict(self)


def _idade(nasc: date, ref: date) -> float:
    return (ref - nasc).days / 365.25


def _anos(d1: date, d2: date) -> float:
    return max(0.0, (d2 - d1).days / 365.25)


def _fmt(x: float) -> str:
    anos = int(x)
    meses = int(round((x - anos) * 12))
    if meses == 12:
        anos, meses = anos + 1, 0
    return f"{anos} ano(s)" + (f" e {meses} mês(es)" if meses else "")


# --- Tabelas da Cartilha (fev/2026) -------------------------------------------------------------
# Pontuação mínima — Transição 1 (art. 4º EC 103/2019). Páginas 26 (geral) e 28 (professores).
PAGINAS_PONTUACAO = {"geral": 26, "professor": 28}
PONTOS = {
    ("geral", "masculino"): {2020: 97, 2021: 98, 2022: 99, 2023: 100, 2024: 101, 2025: 102, 2026: 103, 2027: 104},
    ("geral", "feminino"): {2020: 87, 2021: 88, 2022: 89, 2023: 90, 2024: 91, 2025: 92, 2026: 93, 2027: 94},
    ("professor", "masculino"): {2020: 92, 2021: 93, 2022: 94, 2023: 95, 2024: 96, 2025: 97, 2026: 98, 2027: 99},
    ("professor", "feminino"): {2020: 82, 2021: 83, 2022: 84, 2023: 85, 2024: 86, 2025: 87, 2026: 88, 2027: 89},
}
# "Após 2027": tabela da p. 26/28. Para (geral, feminino) a p. 26 indica 95, mas a p. 25 descreve
# a faixa "87 a 100" → conflito interno da fonte; tratado como inconclusivo (encaminhar à análise humana).
PONTOS_APOS_2027 = {("geral", "masculino"): 105, ("professor", "masculino"): 100, ("professor", "feminino"): 90}
CONFLITOS = {("geral", "feminino"): "A Cartilha indica 95 pontos após 2027 na tabela (p. 26) e a faixa 87 a 100 no quadro (p. 25)."}

REGRA_GERAL: dict[str, dict[str, Any]] = {  # p. 13 (geral) e p. 14 (professores)
    "geral": {"idade": {"masculino": 65, "feminino": 62}, "contrib": 25, "publico": 10, "cargo": 5, "pagina": 13},
    "professor": {"idade": {"masculino": 60, "feminino": 57}, "contrib": 25, "publico": 10, "cargo": 5, "pagina": 14},
}
TRANSICAO_PONTOS: dict[str, dict[str, Any]] = {  # p. 25 (geral) e p. 27 (professores)
    "geral": {"idade_ate_2021": {"masculino": 61, "feminino": 56}, "idade_2022": {"masculino": 62, "feminino": 57},
              "contrib": {"masculino": 35, "feminino": 30}, "publico": 20, "cargo": 5, "pagina": 25},
    "professor": {"idade_ate_2021": {"masculino": 56, "feminino": 51}, "idade_2022": {"masculino": 57, "feminino": 52},
                  "contrib": {"masculino": 30, "feminino": 25}, "publico": 20, "cargo": 5, "pagina": 27},
}
TRANSICAO_PEDAGIO: dict[str, dict[str, Any]] = {  # p. 25 (geral) e p. 27 (professores)
    "geral": {"idade": {"masculino": 60, "feminino": 57}, "contrib": {"masculino": 35, "feminino": 30}, "publico": 20, "cargo": 5, "pagina": 25},
    "professor": {"idade": {"masculino": 55, "feminino": 52}, "contrib": {"masculino": 30, "feminino": 25}, "publico": 20, "cargo": 5, "pagina": 27},
}


def _pontos_exigidos(cat: str, sexo: str, ano: int) -> int | None:
    if ano <= 2020:
        return PONTOS[(cat, sexo)][2020]
    if ano <= 2027:
        return PONTOS[(cat, sexo)][ano]
    return PONTOS_APOS_2027.get((cat, sexo))


class _Estado:
    """Projeção linear: a partir da referência, todos os tempos crescem 1:1 com o calendário."""

    def __init__(self, e: EntradaSimulacao, ref: date):
        self.e, self.ref = e, ref

    def em(self, d: date) -> dict:
        delta = _anos(self.ref, d)
        return {"idade": _idade(self.e.data_nascimento, d), "contrib": self.e.tempo_contribuicao_anos + delta,
                "publico": self.e.tempo_servico_publico_anos + delta, "cargo": self.e.tempo_cargo_anos + delta}


def _projetar(atende_em, ref: date, limite_anos: int = 45) -> str | None:
    d = ref
    for _ in range(limite_anos * 12):
        d = d + timedelta(days=30)
        r = atende_em(d)
        if r is None:
            return None
        if r:
            return d.isoformat()
    return None


def _regra_geral(e: EntradaSimulacao, ref: date) -> ResultadoRegra:
    cat = e.categoria_servidor
    p = REGRA_GERAL[cat]
    est = _Estado(e, ref)

    def avaliar(d: date) -> tuple[bool, list[Requisito]]:
        s = est.em(d)
        reqs = [
            Requisito("Idade mínima", f"{p['idade'][e.sexo]} anos", _fmt(s["idade"]), s["idade"] >= p["idade"][e.sexo], p["pagina"]),
            Requisito("Tempo de contribuição", f"{p['contrib']} anos" + (" de magistério" if cat == "professor" else ""),
                      _fmt(s["contrib"]), s["contrib"] >= p["contrib"], p["pagina"]),
            Requisito("Tempo de serviço público", f"{p['publico']} anos", _fmt(s["publico"]), s["publico"] >= p["publico"], p["pagina"]),
            Requisito("Tempo no cargo efetivo", f"{p['cargo']} anos", _fmt(s["cargo"]), s["cargo"] >= p["cargo"], p["pagina"]),
        ]
        return all(r.atende for r in reqs), reqs

    ok, reqs = avaliar(ref)
    return ResultadoRegra(
        codigo="REGRA_GERAL" if cat == "geral" else "REGRA_GERAL_PROFESSOR",
        nome="Regra geral" + (" — professores (ensino fundamental e médio)" if cat == "professor" else ""),
        fundamento="EC 103/2019 e EC Estadual 92/2020 — ingresso após 21/08/2020",
        atende=ok, requisitos=reqs, projecao_data=None if ok else _projetar(lambda d: avaliar(d)[0], ref))


def _transicao_pontos(e: EntradaSimulacao, ref: date) -> ResultadoRegra:
    cat, sexo = e.categoria_servidor, e.sexo
    p = TRANSICAO_PONTOS[cat]
    est = _Estado(e, ref)
    obs: list[str] = []

    def avaliar(d: date) -> tuple[bool | None, list[Requisito]]:
        s = est.em(d)
        idade_min = (p["idade_ate_2021"] if d.year <= 2021 else p["idade_2022"])[sexo]
        exig_pontos = _pontos_exigidos(cat, sexo, d.year)
        pontos = s["idade"] + s["contrib"]
        conflito = exig_pontos is None
        reqs = [
            Requisito("Idade mínima", f"{idade_min} anos", _fmt(s["idade"]), s["idade"] >= idade_min, p["pagina"]),
            Requisito("Tempo de contribuição", f"{p['contrib'][sexo]} anos", _fmt(s["contrib"]), s["contrib"] >= p["contrib"][sexo], p["pagina"]),
            Requisito("Tempo de serviço público", f"{p['publico']} anos", _fmt(s["publico"]), s["publico"] >= p["publico"], p["pagina"]),
            Requisito("Tempo no cargo efetivo", f"{p['cargo']} anos", _fmt(s["cargo"]), s["cargo"] >= p["cargo"], p["pagina"]),
            Requisito("Pontuação (idade + contribuição)", "inconclusivo (conflito na fonte)" if conflito else f"{exig_pontos} pontos em {d.year}",
                      f"{pontos:.1f} pontos", None if conflito else pontos >= exig_pontos, PAGINAS_PONTUACAO[cat],
                      CONFLITOS.get((cat, sexo)) if conflito else None),
        ]
        if any(r.atende is False for r in reqs):
            return False, reqs
        if any(r.atende is None for r in reqs):
            return None, reqs
        return True, reqs

    ok, reqs = avaliar(ref)
    projecao = None
    if ok is False:
        projecao = _projetar(lambda d: avaliar(d)[0], ref)
        if projecao is None and (cat, sexo) in CONFLITOS:
            obs.append("Projeção alcança período após 2027, em que a fonte apresenta valores conflitantes — encaminhar à análise humana.")
    return ResultadoRegra(codigo="TRANSICAO_PONTOS", nome="Regra de transição 1 — Pontuação",
                          fundamento="Art. 4º da EC 103/2019 (ingresso até 21/08/2020)", atende=ok, requisitos=reqs,
                          projecao_data=projecao, observacoes=obs)


def _transicao_pedagio(e: EntradaSimulacao, ref: date, premissas: list[str]) -> ResultadoRegra:
    cat, sexo = e.categoria_servidor, e.sexo
    p = TRANSICAO_PEDAGIO[cat]
    est = _Estado(e, ref)
    exigido = p["contrib"][sexo]
    if e.tempo_contribuicao_em_21_08_2020_anos is not None:
        tc_marco = e.tempo_contribuicao_em_21_08_2020_anos
    else:
        tc_marco = max(0.0, e.tempo_contribuicao_anos - _anos(MARCO_REFORMA, ref))
        premissas.append("Tempo de contribuição em 21/08/2020 estimado supondo contribuição contínua desde então "
                         "(informe o valor exato para maior precisão).")
    pedagio = max(0.0, exigido - tc_marco)  # 100% do tempo faltante em 21/08/2020

    def avaliar(d: date) -> tuple[bool, list[Requisito]]:
        s = est.em(d)
        reqs = [
            Requisito("Idade mínima", f"{p['idade'][sexo]} anos", _fmt(s["idade"]), s["idade"] >= p["idade"][sexo], p["pagina"]),
            Requisito("Tempo de contribuição + pedágio (100%)", f"{_fmt(exigido + pedagio)} ({exigido} + pedágio {_fmt(pedagio)})",
                      _fmt(s["contrib"]), s["contrib"] >= exigido + pedagio, p["pagina"]),
            Requisito("Tempo de serviço público", f"{p['publico']} anos", _fmt(s["publico"]), s["publico"] >= p["publico"], p["pagina"]),
            Requisito("Tempo no cargo efetivo", f"{p['cargo']} anos", _fmt(s["cargo"]), s["cargo"] >= p["cargo"], p["pagina"]),
        ]
        return all(r.atende for r in reqs), reqs

    ok, reqs = avaliar(ref)
    return ResultadoRegra(codigo="TRANSICAO_PEDAGIO", nome="Regra de transição 2 — Pedágio 100%",
                          fundamento="Art. 20 da EC 103/2019 (ingresso até 21/08/2020)", atende=ok, requisitos=reqs,
                          projecao_data=None if ok else _projetar(lambda d: avaliar(d)[0], ref))


def simular(entrada: EntradaSimulacao) -> ResultadoSimulacao:
    ref = entrada.data_referencia or date.today()
    fonte = {"id": FONTE, "titulo": FONTE_TITULO, "vigencia_inicio": VIGENCIA_INICIO.isoformat()}
    limitacoes = ["Não calcula o valor dos proventos.",
                  "Não considera averbações, abonos, licenças ou tempos especiais não informados.",
                  "Regras para policiais, agentes nocivos e pessoa com deficiência não implementadas nesta versão.",
                  "Projeções supõem continuidade da contribuição no mesmo cargo."]
    if entrada.categoria_servidor in NAO_IMPLEMENTADAS:
        return ResultadoSimulacao("nao_concluida", ref.isoformat(), "nao_implementado", [], [],
                                  limitacoes + [f"A categoria '{entrada.categoria_servidor}' possui regras específicas "
                                                "ainda não implementadas — a simulação não pode ser concluída e o pedido "
                                                "deve ser encaminhado à análise humana."], fonte)
    premissas = [f"Data de referência: {ref.isoformat()}."]
    if entrada.data_ingresso_servico_publico > MARCO_REFORMA:
        regras = [_regra_geral(entrada, ref)]
        grupo = "regra_geral"
    else:
        regras = [_transicao_pontos(entrada, ref), _transicao_pedagio(entrada, ref, premissas)]
        grupo = "regras_transicao"
        premissas.append("Ingresso no serviço público até 21/08/2020: aplicam-se as regras de transição (Cartilha, p. 24).")
    return ResultadoSimulacao("concluida", ref.isoformat(), grupo, regras, premissas, limitacoes, fonte)
