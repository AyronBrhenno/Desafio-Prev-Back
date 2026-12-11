"""Relaciona cada documento aos serviços do catálogo MTP01–MTP10 (situação-problema do projeto final).

Critério: termos característicos de cada serviço buscados no nome do arquivo, no caminho do portal
e no texto extraído (dados/texto/). Nome/caminho pesam mais que o texto.
"""
from __future__ import annotations

import re
import unicodedata

SERVICOS = {
    "MTP01": "Aposentadoria",
    "MTP02": "Simulação previdenciária",
    "MTP03": "Pensão por morte",
    "MTP04": "Averbação",
    "MTP05": "Certidão de Tempo de Contribuição",
    "MTP06": "Prova de vida",
    "MTP07": "Censo previdenciário",
    "MTP08": "Revisão de benefício",
    "MTP09": "Documentação previdenciária",
    "MTP10": "Andamento de solicitação",
}

# termos (sem acento, minúsculos). Expressões regulares simples.
TERMOS = {
    "MTP01": [r"aposentadoria (voluntaria|compulsoria|especial|por invalidez|por incapacidade)",
              r"requisitos? (para|de) aposentadoria", r"concessao de aposentadoria", r"abono de permanencia",
              r"regras? de aposentadoria", r"idade minima", r"aposentadoria"],
    "MTP02": [r"regras? de transicao", r"pedagio", r"\bpontos\b.{0,40}(idade|contribuicao)", r"simula(cao|dor)",
              r"calculo d[eo]s? proventos", r"integralidade", r"paridade(?! jeton)", r"media aritmetica",
              r"emenda constitucional n?.? ?103", r"\bec ?103\b", r"proventos proporcionais"],
    "MTP03": [r"pensao por morte", r"pensionistas?", r"obito", r"\bpensao\b", r"cotas? de pensao"],
    "MTP04": [r"averbacao", r"averbar", r"contagem reciproca", r"tempo de contribuicao (anterior|de outro)"],
    "MTP05": [r"certidao de tempo de contribuicao", r"\bctc\b", r"declaracao de tempo de contribuicao",
              r"emissao de certidao"],
    "MTP06": [r"prova de vida", r"comprovacao de vida", r"fe de vida", r"recadastramento"],
    "MTP07": [r"censo previdenciario", r"\bcenso\b", r"atualizacao cadastral", r"recadastramento",
              r"qualificacao cadastral", r"dados cadastrais"],
    "MTP08": [r"revisao d[eo]s? (beneficio|aposentadoria|pensao|proventos)", r"pedido de revisao",
              r"recurso administrativo", r"valores retroativos",
              r"manual de revisao"],
    "MTP09": [r"documentos? necessarios?", r"documentacao necessaria", r"check ?list", r"relacao de documentos",
              r"lista de documentos", r"requerimento", r"formulario", r"instrucao processual",
              r"documentos? (exigidos|obrigatorios)"],
    "MTP10": [r"andamento", r"acompanhamento do (processo|pedido|requerimento)", r"consulta (de|ao|do) processo",
              r"\bprotocolo\b", r"numero do processo", r"situacao do (pedido|processo)", r"portal do segurado",
              r"tramitacao"],
}
TERMOS_RE = {k: [re.compile(t) for t in v] for k, v in TERMOS.items()}

# grupos cujo texto é financeiro/contábil: palavras como "aposentadorias" aparecem como rubrica de despesa,
# então ali só nome do arquivo e caminho contam.
GRUPOS_SO_NOME = {"Investimentos", "Contabilidade, orçamento e finanças", "Gestão atuarial",
                  "Licitações, contratos e terceirizados"}


def normalizar(s: str) -> str:
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()
    return re.sub(r"[\s_\-]+", " ", s)


def pontuar(nome: str, caminho: str, texto: str, grupo: str) -> dict[str, float]:
    """Pontuação por serviço: 10 por termo no nome do arquivo, 5 no caminho do portal
    e até 9 pela densidade de termos no texto extraído."""
    nm, cm = normalizar(nome), normalizar(caminho)
    tx = "" if grupo in GRUPOS_SO_NOME else normalizar(texto)
    palavras = max(len(tx.split()), 1)
    pts = {}
    for cod, regs in TERMOS_RE.items():
        p = 10.0 * sum(1 for r in regs if r.search(nm))
        if cod != "MTP10":  # a seção "Requerimentos de protocolo" não indica andamento de pedido
            p += 5.0 * sum(1 for r in regs if r.search(cm))
        if tx:
            ocorr = sum(len(r.findall(tx)) for r in regs)
            dens = ocorr / palavras * 1000  # ocorrências por mil palavras
            p += min(dens, 9) if ocorr >= 3 else 0  # só o texto nunca chega a "Alta"
        if p:
            pts[cod] = round(p, 1)
    return pts


NIVEIS = ("Alta", "Média", "Baixa")


def classificar(pts: dict[str, float], grupo: str) -> dict[str, str]:
    """Relevância de cada serviço relacionado ao documento, do mais para o menos relevante.

    Alta  = o nome do arquivo trata do serviço (ou o texto é muito focado nele);
    Média = o caminho no portal ou o texto tratam do serviço;
    Baixa = menções esparsas, ou documento financeiro/atuarial que só cita o tema.
    """
    out = {}
    for cod in sorted((c for c, p in pts.items() if p >= 2), key=lambda c: -pts[c]):
        p = pts[cod]
        nivel = "Alta" if p >= 10 else "Média" if p >= 4 else "Baixa"
        out[cod] = "Baixa" if grupo in GRUPOS_SO_NOME else nivel
    return out
