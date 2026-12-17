"""Condução do preenchimento com os mesmos campos do formulário do portal."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.chat import navegacao
from app.rules import catalogo
from app.schemas.chat import FormularioChat
from app.security import injecao

INICIAR = re.compile(
    r"^(?:(?:eu )?(?:quero|preciso|gostaria de) (?:ajuda (?:para|com) )?|"
    r"(?:voce )?pode (?:me )?ajudar a |(?:me )?ajude a )"
    r"(?:preencher|preparar|montar|solicitar|pedir|registrar|dar entrada|fazer|simular|averbar|"
    r"analisar|conferir|o formulario|o pedido|uma (?:simulacao|averbacao|analise documental))\b"
)
PERGUNTA = re.compile(r"^(?:como|qual|quais|o que|onde|quando|por que|quem|posso|preciso|"
                      r"voce (?:pode|sabe)|me (?:explique|fale|diga)|(?:gostaria de|queria|quero) saber)\b")
ABRIR = "Abrir formulário"
ADIAR = "Deixar para depois"
CONTINUAR = "Continuar preenchimento"
RESUMO = "Usar uma descrição simples"
CANCELAR = {"parar preenchimento", "cancelar preenchimento", "cancelar o preenchimento"}
APRESENTAR = {
    "MTP01": "Posso ajudar a preparar seu pedido de aposentadoria.",
    "MTP02": "Vamos reunir os dados para a sua simulação previdenciária.",
    "MTP03": "Posso ajudar a montar seu pedido de averbação.",
    "MTP04": "Posso preparar o pedido de análise dos seus documentos.",
}
DESCRICOES = {
    "MTP01": "Gostaria de registrar um pedido de aposentadoria para análise.",
    "MTP02": "Gostaria de solicitar uma simulação previdenciária.",
    "MTP03": "Gostaria de solicitar a averbação do meu tempo de contribuição.",
    "MTP04": "Gostaria de pedir a análise dos documentos desta solicitação.",
}
PERGUNTAS = {
    "tipo_aposentadoria": "Qual tipo de aposentadoria você pretende solicitar?",
    "email_contato": "Qual e-mail podemos usar para contato sobre o pedido?",
    "telefone_contato": "Qual telefone com DDD podemos usar para contato?",
    "orgao_origem": "Em qual órgão você trabalha ou está lotado?",
    "sexo": "Qual opção você quer informar no campo de sexo da simulação?",
    "data_nascimento": "Qual é a sua data de nascimento? Pode enviar no formato dia/mês/ano.",
    "data_ingresso_servico_publico": "Em que data você entrou no serviço público?",
    "tempo_contribuicao_anos": "Quantos anos de contribuição você tem ao todo?",
    "tempo_servico_publico_anos": "Quantos anos você trabalhou no serviço público?",
    "tempo_cargo_anos": "Há quantos anos você está no cargo efetivo atual?",
    "categoria_servidor": "Qual destas categorias corresponde ao seu vínculo?",
    "regime_origem": "Qual órgão ou regime emitiu a sua Certidão de Tempo de Contribuição (CTC)?",
    "periodo_inicio": "Em que data começou o período que você quer averbar?",
    "periodo_fim": "Em que data terminou esse período?",
    "servico_referencia": "Você quer conferir os documentos de aposentadoria ou de averbação?",
    "descricao": "Como você quer descrever seu pedido? Uma frase já ajuda.",
}
CONFIRMACOES = {
    "tipo_aposentadoria": "Entendi qual tipo de aposentadoria você procura.",
    "regime_origem": "Certo, já tenho o órgão que emitiu a certidão.",
    "periodo_inicio": "Anotei a data de início.",
    "servico_referencia": "Entendi quais documentos você quer conferir.",
}
ROTULOS = {
    "voluntaria": "Voluntária", "compulsoria": "Compulsória",
    "incapacidade_permanente": "Incapacidade permanente", "pessoa_com_deficiencia": "Pessoa com deficiência",
    "nao_sei": "Não sei", "feminino": "Feminino", "masculino": "Masculino", "geral": "Servidor em geral",
    "professor": "Professor", "policial": "Policial", "agentes_nocivos": "Exposição a agentes nocivos",
    "MTP01": "Aposentadoria", "MTP03": "Averbação",
}
ALIASES = {
    "sexo": {"mulher": "feminino", "homem": "masculino"},
    "categoria_servidor": {"professora": "professor", "servidora em geral": "geral"},
}
DESCRICAO = {"nome": "descricao", "rotulo": "Descrição do pedido", "tipo": "texto_longo", "obrigatorio": True}


@dataclass
class Passo:
    texto: str
    formulario: FormularioChat | None
    sugestoes: list[str]


def _normalizar(texto: str) -> str:
    return catalogo.normalizar(texto).strip(" .!?")


def _valor(campo: dict, texto: str) -> str | None:
    bruto = texto.strip()
    valor = _normalizar(bruto)
    if not valor or injecao.suspeito(bruto):
        return None
    tipo = campo["tipo"]
    if tipo == "opcao":
        valor = ALIASES.get(campo["nome"], {}).get(valor, valor)
        return next((o for o in campo["opcoes"] if valor in {
            _normalizar(o), _normalizar(o.replace("_", " ")), _normalizar(ROTULOS.get(o, o)),
        }), None)
    if tipo == "data":
        valor = valor.removeprefix("em ")
        return navegacao.data_declarada(valor) if re.fullmatch(navegacao.DATA, valor) else None
    if tipo == "numero":
        m = re.fullmatch(r"(?:(?:tenho|sao|cerca de) )?(\d{1,3}(?:[.,]\d{1,2})?)(?: anos?)?", valor)
        return m[1].replace(",", ".") if m and float(m[1].replace(",", ".")) <= 100 else None
    if tipo == "email":
        return bruto if len(bruto) <= 200 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", bruto) else None
    if tipo == "telefone":
        digitos = re.sub(r"\D", "", bruto)
        return bruto if 10 <= len(digitos) <= 13 and re.fullmatch(r"\+?[\d() .-]+", bruto) else None
    if tipo == "booleano":
        return valor if valor in {"sim", "nao"} else None
    if tipo == "texto_longo":
        return bruto[:2000] if len(bruto) >= 10 else None
    return bruto if 2 <= len(bruto) <= 200 and any(c.isalpha() for c in bruto) else None


def _proximo(campos: list[dict], valores: dict[str, str], adiados: list[str]) -> dict | None:
    return next((c for c in campos if c["obrigatorio"] and c["nome"] not in valores and c["nome"] not in adiados), None)


def valores_confirmados(formulario: FormularioChat) -> dict[str, str]:
    dados = {**formulario.campos, "descricao": formulario.descricao}
    campos = [*catalogo.servico(formulario.servico)["campos"], DESCRICAO]
    return {c["nome"]: v for c in campos if (v := _valor(c, dados.get(c["nome"], "")))}


def avancar(texto: str, atual: FormularioChat | None, contexto: dict) -> Passo | None:
    normalizado = _normalizar(texto)
    if atual and normalizado in CANCELAR:
        return Passo("Certo, parei o preenchimento. Podemos começar outro pedido quando você quiser.", None, [])
    inicio = INICIAR.match(normalizado)
    servico = (navegacao.servico_mencionado(texto) or contexto.get("servico")) if inicio else None
    if inicio and re.search(r"\bsimular\b", normalizado):
        servico = "MTP02"
    if servico not in APRESENTAR:
        inicio = None
    if not inicio and (not atual or PERGUNTA.match(normalizado) or "?" in texto
                       or navegacao.destino(texto, atual.servico)):
        return None

    novo = bool(inicio and (atual is None or atual.servico != servico))
    if novo:
        atual = FormularioChat(servico=servico)
        declarados = {**contexto["dados"], "descricao": contexto["descricoes"].get(servico, "")}
    else:
        declarados = {}
    assert atual is not None
    campos = [*catalogo.servico(atual.servico)["campos"], DESCRICAO]
    valores = valores_confirmados(atual)
    adiados = [c["nome"] for c in campos if c["nome"] in atual.adiados]
    pendente = _proximo(campos, valores, adiados)
    declarados.update(navegacao.extrair(texto))
    coletados = {c["nome"]: v for c in campos if (v := _valor(c, declarados.get(c["nome"], "")))}
    abertura = APRESENTAR[atual.servico] if novo else ""
    retomando = normalizado in {"continuar", _normalizar(CONTINUAR), "retomar preenchimento"}
    if not pendente and not inicio and not coletados and not retomando:
        return None
    descrevendo = (inicio and pendente and pendente["nome"] == "descricao"
                   and set(coletados) <= {"tipo_aposentadoria", "servico_referencia"})
    if pendente and not novo and not retomando and (descrevendo or (not inicio and not coletados)):
        nome = pendente["nome"]
        valor = _valor(pendente, texto)
        if nome == "descricao" and normalizado == _normalizar(RESUMO):
            valor = DESCRICOES[atual.servico]
        if normalizado == _normalizar(ADIAR) or (normalizado == "nao sei" and not valor):
            adiados.append(nome)
            abertura = "Tudo bem. Você pode completar esse campo no portal."
        elif valor:
            coletados[nome] = valor
        else:
            abertura = "Ainda preciso de um valor válido para esse campo. Se preferir, pode deixar para depois."

    valores.update(coletados)
    for chave in ("periodo_inicio", "data_ingresso_servico_publico"):
        fim = "periodo_fim" if chave == "periodo_inicio" else "data_ingresso_cargo_efetivo"
        if valores.get(chave, "") > valores.get(fim, "9999"):
            ajustar = chave if chave in coletados and fim not in coletados else fim
            valores.pop(ajustar)
            abertura = ("A data de término precisa ser igual ou posterior à de início."
                        if chave == "periodo_inicio" else "A data de ingresso no cargo precisa ser posterior à de ingresso no serviço público ou no mesmo dia.")
    if len(coletados) == 1 and not abertura:
        abertura = CONFIRMACOES.get(next(iter(coletados)), "")
    proximo = _proximo(campos, valores, adiados)
    if proximo:
        pergunta = PERGUNTAS.get(proximo["nome"], f"Você pode me informar este campo? {proximo['rotulo']}")
        sugestoes = [ROTULOS.get(o, o) for o in proximo.get("opcoes", [])]
        if proximo["nome"] == "descricao":
            sugestoes.append(RESUMO)
        sugestoes.extend([ADIAR, ABRIR])
    else:
        incompleto = any(c["obrigatorio"] and c["nome"] not in valores for c in campos)
        pergunta = ("Seu rascunho está pronto para você revisar. Os campos que pulamos podem ser completados no portal."
                    if incompleto else "Reuni os dados do formulário. Agora você pode abrir o rascunho, revisar os dados e enviar.")
        sugestoes = [ABRIR]
    descricao = valores.pop("descricao", "")
    formulario = FormularioChat(servico=atual.servico, jornada_id=atual.jornada_id,
                                campos=valores, descricao=descricao, adiados=adiados)
    return Passo("\n\n".join(filter(None, [abertura, pergunta])), formulario, sugestoes)
