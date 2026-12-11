"""Memória de perfil do atendimento conversacional (RF06, seções de inteligência contextual/memória).

Extrai de forma DETERMINÍSTICA os fatos que o próprio cidadão informa (idade, tempo de
contribuição/serviço, categoria funcional, sexo, ano de ingresso) e os acumula na memória
isolada por usuário/sessão. Com base nisso, o assistente:

- acusa o que já foi informado (nunca pergunta de novo o que já sabe);
- pergunta apenas o que ainda falta, um item de cada vez (condução progressiva);
- quando tem o essencial, oferece a simulação orientativa (MTP02).

Este módulo NÃO calcula direito, NÃO afirma regra e NÃO infere dados ausentes. Toda
afirmação factual previdenciária vem do RAG; o cálculo vem exclusivamente da tool MTP02
validada. Aqui só tratamos fatos declarados pela pessoa e qual é a próxima pergunta útil.
"""

from __future__ import annotations

import re
from datetime import date

from app.rules.catalogo import normalizar

# Serviços para os quais a condução progressiva faz sentido (aposentadoria/simulação).
FOCOS_APOSENTADORIA = ("MTP01", "MTP02")

# Slots reconhecidos e seus rótulos legíveis (para acusar recebimento com naturalidade).
ROTULOS = {
    "sexo": "sexo",
    "idade": "idade",
    "tempo_contribuicao_anos": "tempo de contribuição",
    "tempo_servico_publico_anos": "tempo de serviço público",
    "tempo_cargo_anos": "tempo no cargo",
    "categoria": "categoria funcional",
    "ano_ingresso": "ano de ingresso no serviço público",
}

CATEGORIA_ROTULO = {
    "geral": "servidor(a) em geral",
    "professor": "professor(a)",
    "policial": "policial/militar",
    "agentes_nocivos": "exposição a agentes nocivos",
    "pessoa_com_deficiencia": "pessoa com deficiência",
}

# "N anos de <algo>" — classifica o tempo pelo complemento imediato.
_ANOS_COMPLEMENTO = re.compile(r"(\d{1,2}(?:[.,]\d+)?)\s*anos?\s+de\s+([a-z\s]{3,30})")
# "N anos" sem complemento, mas com pista de idade antes (tenho/idade/estou com/com).
# O lookahead evita capturar "tenho 30 anos de contribuição/serviço/cargo" como se fosse idade.
_IDADE_PISTA = re.compile(
    r"(?:tenho|idade|estou com|com|fiz|faco|completo)\s+(\d{2,3})\s*anos?\b(?!\s+de\s+(?:contribu|servi|cargo|magist|docenc))")
_IDADE_EXPLICITA = re.compile(r"(\d{2,3})\s*anos?\s+de\s+idade\b")
# Ano de ingresso: "desde 2002", "ingressei em 2002", "entrei em 2002", "posse em 2002"...
_ANO_INGRESSO = re.compile(
    r"(?:desde|em|posse em|nomead[oa] em|ingress\w* em|entrei em|servidor[a]? desde|trabalho desde)\s+((?:19|20)\d{2})")
_ANO_ABSOLUTO = re.compile(r"\b((?:19|20)\d{2})\b")


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def extrair(texto: str) -> dict:
    """Extrai os fatos declarados em UMA mensagem. Retorna só o que foi encontrado; nunca supõe."""
    t = normalizar(texto)
    achados: dict = {}

    # Tempos com complemento explícito ("30 anos de contribuição", "10 anos de serviço público").
    for valor, complemento in _ANOS_COMPLEMENTO.findall(t):
        comp = complemento.strip()
        if "contribu" in comp:
            achados["tempo_contribuicao_anos"] = _num(valor)
        elif "servico publico" in comp or "servico efetivo" in comp or comp.startswith("servico"):
            achados["tempo_servico_publico_anos"] = _num(valor)
        elif "cargo" in comp:
            achados["tempo_cargo_anos"] = _num(valor)
        elif "idade" in comp:
            achados.setdefault("idade", int(_num(valor)))
        elif "magisterio" in comp or "docencia" in comp or "sala de aula" in comp:
            achados["tempo_contribuicao_anos"] = _num(valor)

    # Idade: forma explícita ("58 anos de idade") ou com pista ("tenho 58 anos").
    m = _IDADE_EXPLICITA.search(t) or _IDADE_PISTA.search(t)
    if m:
        idade = int(m.group(1))
        if 14 <= idade <= 110:
            achados["idade"] = idade

    # Categoria funcional (palavras-chave; sem inferência a partir do serviço mencionado).
    if re.search(r"\bprofessor|\bprofessora|magisterio|docente|professora?\b", t):
        achados["categoria"] = "professor"
    elif re.search(r"policial|\bpm\b|militar|bombeir", t):
        achados["categoria"] = "policial"
    elif "deficien" in t:
        achados["categoria"] = "pessoa_com_deficiencia"
    elif re.search(r"insalubr|nociv|periculos|agentes? noci", t):
        achados["categoria"] = "agentes_nocivos"
    elif re.search(r"servidor|servidora|funcionari[oa] public|cargo efetivo", t):
        achados["categoria"] = "geral"

    # Sexo: só quando declarado de forma inequívoca (formas femininas explícitas ou "homem/mulher").
    if re.search(r"\bmulher\b|\bfeminino\b|sou servidora|sou professora|aposentada\b|segurada\b", t):
        achados["sexo"] = "feminino"
    elif re.search(r"\bhomem\b|\bmasculino\b|sou servidor\b|sou professor\b|aposentado\b|segurado\b", t):
        achados["sexo"] = "masculino"

    # Ano de ingresso no serviço público.
    mi = _ANO_INGRESSO.search(t)
    if mi:
        ano = int(mi.group(1))
        if 1960 <= ano <= date.today().year:
            achados["ano_ingresso"] = ano
    elif ("ingress" in t or "servidor" in t or "posse" in t or "comecei" in t or "entrei" in t):
        ma = _ANO_ABSOLUTO.search(t)
        if ma and 1960 <= int(ma.group(1)) <= date.today().year:
            achados["ano_ingresso"] = int(ma.group(1))

    return achados


def mesclar(perfil: dict | None, novos: dict) -> dict:
    """Mescla fatos novos sobre os já conhecidos. Valores vazios nunca sobrescrevem o que já existe."""
    base = dict(perfil or {})
    for chave, valor in novos.items():
        if valor in (None, ""):
            continue
        base[chave] = valor
    return base


# Ordem de prioridade do que perguntar a seguir (uma pergunta por vez).
_SEQUENCIA = ["sexo", "categoria", "ano_ingresso", "idade", "tempo_contribuicao_anos"]

_PERGUNTAS = {
    "sexo": "As regras mudam conforme o sexo (as idades mínimas são diferentes): você é homem ou mulher?",
    "categoria": "Você é professor(a) da educação básica, policial/militar ou servidor(a) em geral?",
    "ano_ingresso": "Em que ano você ingressou no serviço público? Isso define se valem as regras de transição.",
    "idade": "Qual é a sua idade hoje?",
    "tempo_contribuicao_anos": "Qual é o seu tempo total de contribuição, em anos (somando vínculos anteriores, se houver)?",
}

# Sugestões curtas de resposta rápida, por slot, para facilitar a conversa (não são afirmações factuais).
_SUGESTOES = {
    "sexo": ["Sou mulher", "Sou homem"],
    "categoria": ["Servidor(a) em geral", "Professor(a)", "Policial/militar"],
    "ano_ingresso": ["Ingressei antes de 2020", "Ingressei depois de 2020"],
    "idade": [],
    "tempo_contribuicao_anos": [],
}


def faltantes(perfil: dict) -> list[str]:
    """Slots essenciais ainda não informados, na ordem em que convém perguntar."""
    return [s for s in _SEQUENCIA if perfil.get(s) in (None, "")]


def tem_dados_aposentadoria(perfil: dict) -> bool:
    """Há ao menos um fato relevante para aposentadoria já declarado?"""
    return any(perfil.get(s) not in (None, "") for s in _SEQUENCIA)


def completo(perfil: dict) -> bool:
    return not faltantes(perfil)


def _fmt_idade(v) -> str:
    return f"{int(v)} anos de idade"


def _anos_meses(v) -> str:
    v = float(v)
    anos = int(v)
    meses = int(round((v - anos) * 12))
    return f"{anos} ano(s)" + (f" e {meses} mês(es)" if meses else "")


def _fmt_tempo(rotulo: str, v) -> str:
    return f"{_anos_meses(v)} de {rotulo}"


def resumo(perfil: dict) -> str:
    """Frase natural com o que a pessoa já informou — para acusar recebimento e não repetir perguntas."""
    partes: list[str] = []
    if perfil.get("sexo"):
        partes.append("mulher" if perfil["sexo"] == "feminino" else "homem")
    if perfil.get("categoria"):
        partes.append(CATEGORIA_ROTULO.get(perfil["categoria"], perfil["categoria"]))
    if perfil.get("idade"):
        partes.append(_fmt_idade(perfil["idade"]))
    if perfil.get("tempo_contribuicao_anos"):
        partes.append(_fmt_tempo("contribuição", perfil["tempo_contribuicao_anos"]))
    if perfil.get("tempo_servico_publico_anos"):
        partes.append(_fmt_tempo("serviço público", perfil["tempo_servico_publico_anos"]))
    if perfil.get("ano_ingresso"):
        partes.append(f"ingresso no serviço público em {perfil['ano_ingresso']}")
    return "; ".join(partes)


def proxima_pergunta(perfil: dict) -> tuple[str | None, list[str]]:
    """Retorna (pergunta, sugestões) para o próximo dado faltante, ou (None, []) se completo."""
    pend = faltantes(perfil)
    if not pend:
        return None, []
    slot = pend[0]
    return _PERGUNTAS[slot], _SUGESTOES.get(slot, [])


def para_exibicao(perfil: dict) -> list[dict]:
    """Perfil estruturado para a interface mostrar a memória do atendimento (rótulo + valor)."""
    itens: list[dict] = []
    if perfil.get("sexo"):
        itens.append({"rotulo": "Sexo", "valor": "mulher" if perfil["sexo"] == "feminino" else "homem"})
    if perfil.get("categoria"):
        itens.append({"rotulo": "Categoria", "valor": CATEGORIA_ROTULO.get(perfil["categoria"], perfil["categoria"])})
    if perfil.get("idade"):
        itens.append({"rotulo": "Idade", "valor": f"{int(perfil['idade'])} anos"})
    if perfil.get("tempo_contribuicao_anos"):
        itens.append({"rotulo": "Tempo de contribuição", "valor": _anos_meses(perfil["tempo_contribuicao_anos"])})
    if perfil.get("tempo_servico_publico_anos"):
        itens.append({"rotulo": "Serviço público", "valor": _anos_meses(perfil["tempo_servico_publico_anos"])})
    if perfil.get("ano_ingresso"):
        itens.append({"rotulo": "Ingresso", "valor": str(perfil["ano_ingresso"])})
    return itens


def bloco_conducao(perfil: dict) -> tuple[str, list[str]]:
    """Monta o texto de condução (acusa o conhecido + pergunta o que falta) e sugestões de resposta.

    Retorna (texto, sugestoes). O texto é procedimental (acolhe e pergunta dados); não contém
    afirmação factual previdenciária — essa parte vem sempre do RAG.
    """
    linhas: list[str] = []
    res = resumo(perfil)
    if res:
        linhas.append(f"📌 Anotei o que você já me contou: {res}.")
    pergunta, sugestoes = proxima_pergunta(perfil)
    if pergunta:
        linhas.append(f"Para orientar com precisão, ainda preciso saber de um ponto: {pergunta}")
    else:
        linhas.append("Com esses dados já consigo preparar uma **simulação orientativa** (sem valor de "
                      "direito, apenas para você se planejar). Quer que eu abra o simulador já com essas "
                      "informações? A análise oficial de cada caso é sempre feita por um servidor do MTPrev.")
    return "\n\n".join(linhas), sugestoes
