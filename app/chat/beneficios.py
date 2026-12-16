"""Roteamento e fontes institucionais para pensão por morte e incapacidade permanente."""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.rag import geracao
from app.rag.recuperacao import buscar
from app.rules import catalogo
from app.rules.aposentadoria import FONTE

PAGINA_PENSAO = "https://www.mtprev.mt.gov.br/-/5939591-regras-de-pensao-por-morte"
REQUERIMENTO_PENSAO = ("https://www.mtprev.mt.gov.br/documents/5342163/7815495/"
                     "Requerimento+Pens%C3%A3o+Por+Morte.pdf/7acf3a8a-ec0d-942a-b69c-0bd29af8b33c")
PAGINA_INCAPACIDADE = "https://www.mtprev.mt.gov.br/aposentadoria-por-incapacidade-permanente"

PENSAO_RE = re.compile(r"\bpensao\b(?! alimenticia)")
FALECIMENTO_RE = re.compile(r"\b(falec\w*|obito|morte|viuv[oa])\b")
RELATO_PERDA_RE = re.compile(r"\b(meu|minha)\s+(marido|esposa|companheir[oa]|mae|pai|filh[oa]|irma[oa]?|conjuge|parente)\b")
INCAPACIDADE_RE = re.compile(r"\b(?:incapacidade permanente|aposent\w*\b.{0,45}\b(?:incapacidade|invalidez))\b")
PROCEDIMENTO_RE = re.compile(r"\b(pedir|pedido|solicit\w*|requer\w*|protocol\w*|procedimento|onde|document\w*|anex\w*)\b")
DOCUMENTOS_RE = re.compile(r"\b(document\w*|anex\w*|checklist|papeis)\b")
VALOR_DURACAO_RE = re.compile(r"\b(valor|calcul\w*|duracao|vitalici[ao]|quanto (?:tempo|receb\w*)|cotas?)\b")


def pensao(texto: str) -> bool:
    normalizado = catalogo.normalizar(texto)
    return bool(PENSAO_RE.search(normalizado) or (FALECIMENTO_RE.search(normalizado) and RELATO_PERDA_RE.search(normalizado)))


def incapacidade(texto: str) -> bool:
    return bool(INCAPACIDADE_RE.search(catalogo.normalizar(texto)))


def orientar_pensao(db: Session, texto: str, contexto: str, usar_n8n: bool) -> geracao.RespostaFundamentada:
    pergunta = catalogo.normalizar(texto)
    procedimento = bool(PROCEDIMENTO_RE.search(pergunta))
    consulta = f"{contexto} pensão por morte dependentes do servidor falecido"
    urls = (PAGINA_PENSAO,)
    recorte = None
    if procedimento:
        consulta += " requerimento documentação certidão de óbito onde solicitar protocolo"
        if DOCUMENTOS_RE.search(pergunta):
            urls += (REQUERIMENTO_PENSAO,)
    elif VALOR_DURACAO_RE.search(pergunta):
        recorte = (FONTE, (34,))
    else:
        consulta += " quem pode solicitar beneficiários dependentes cônjuge companheiro filhos"
    busca = buscar(db, consulta, urls_fontes=urls, recorte_fonte=recorte)
    orientacao = (
        "O tema é pensão por morte no MTPrev. Responda à última pergunta sobre quem pode solicitar, "
        "onde pedir ou o que reunir, conforme o assunto. Separe a documentação básica dos comprovantes "
        "que dependem do vínculo e indique a lista correspondente na página oficial para os detalhes. "
        "Para canais de protocolo, siga a seção ‘Onde solicitar?’ da página oficial do serviço. "
        "Mencione cálculo e duração apenas se perguntarem. Não confunda a pensão com a declaração de dependentes "
        "ou a comunicação de óbito. "
        "Não confirme direito individual e só ofereça condolências se houver relato de perda própria."
    )
    resposta = geracao.gerar(texto, busca, contexto_extra=orientacao, usar_n8n=usar_n8n, consulta_extrativa=consulta)
    if FALECIMENTO_RE.search(pergunta) and RELATO_PERDA_RE.search(pergunta):
        if not resposta.texto.lower().lstrip().startswith("sinto muito"):
            resposta.texto = f"Sinto muito pela sua perda.\n\n{resposta.texto}"
    return resposta


def orientar_incapacidade(db: Session, texto: str, contexto: str, usar_n8n: bool) -> geracao.RespostaFundamentada:
    procedimento = bool(PROCEDIMENTO_RE.search(catalogo.normalizar(texto)))
    consulta = f"{contexto} aposentadoria por incapacidade permanente invalidez perícia médica estadual"
    if procedimento:
        consulta += " requerimento laudos documentos procedimento órgão de origem"
    else:
        consulta += " requisitos capacidade para o trabalho servidor civil readaptação"
    busca = buscar(db, consulta, urls_fontes=(PAGINA_INCAPACIDADE,),
                   recorte_fonte=None if procedimento else (FONTE, (18,)))
    orientacao = (
        "O tema é aposentadoria por incapacidade permanente. Trate aposentadoria por invalidez como o nome anterior. "
        "Priorize a avaliação pericial, a condição e a readaptação ao explicar os requisitos. Para documentos ou "
        "procedimento, use a página oficial desta modalidade e identifique exigências condicionais. "
        "Responda à pergunta sem presumir diagnóstico nem decidir a concessão. Explique o cálculo dos proventos "
        "apenas se perguntarem. Mencione reforma militar apenas se a pergunta indicar vínculo militar ou pedir a distinção."
    )
    return geracao.gerar(texto, busca, contexto_extra=orientacao, usar_n8n=usar_n8n,
                         consulta_extrativa=consulta, servico_codigo="MTP01")
