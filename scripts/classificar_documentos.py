"""Classifica e agrupa os arquivos de documentos_originais/ para revisão (manter / excluir).

Fontes usadas para classificar cada arquivo:
  - dados/indice.jsonl  -> página do portal onde o documento foi encontrado
  - dados/paginas/*.md  -> título da seção e caminho de pastas (breadcrumb) da biblioteca de documentos
  - nome do arquivo     -> tipo documental e ano
  - conteúdo (hash MD5) -> duplicatas exatas

Saída: dados/classificacao_documentos.xlsx (abas Resumo por grupo, Subgrupos, Inventário)
       dados/classificacao_documentos.csv  (inventário completo)

Uso: python scripts/classificar_documentos.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urlparse

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from servicos_mtp import NIVEIS, SERVICOS, classificar, pontuar

RAIZ = Path(__file__).resolve().parent.parent
DOCS = RAIZ / "documentos_originais"
DOCS_MTP = RAIZ / "documentos_mtp"  # documentos ligados a MTP01–MTP10, já separados por relevância
PAGINAS = RAIZ / "dados" / "paginas"
TEXTO = RAIZ / "dados" / "texto"
SAIDA_XLSX = RAIZ / "dados" / "classificacao_documentos.xlsx"
SAIDA_CSV = RAIZ / "dados" / "classificacao_documentos.csv"


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower()


# ---------------------------------------------------------------- grupos (seção do portal -> grupo temático)
# A ordem importa: o primeiro prefixo que casar vence.
GRUPOS = [
    ("Investimentos", [
        "/relatorios-de-desempenho", "/apr", "/composicao-detalhada", "/comite-de-investimentos",
        "/comitê-de-investimentos", "/dair", "/politica-anual-de-investimentos",
        "/credenciamento-das-instituicoes-financeiras", "/posição-da-carteira", "/alm",
        "/w/mtprev-publica-edital-para-seleção-de-membros-do-comitê-de-investimentos",
    ]),
    ("Contabilidade, orçamento e finanças", [
        "/demonstracoes-contabeis", "/receitas-e-despesas", "/prestacao-de-contas", "/passivo-judicial",
        "/bens-moveis", "/bens-imoveis", "/dipr",
    ]),
    ("Gestão atuarial", ["/gestao-autuarial"]),
    ("Conselhos (Previdência e Fiscal)", ["/conselho-de-previdencia", "/conselho-fiscal"]),
    ("Controle interno, conformidade e governança", [
        "/uniseci", "/conformidade", "/governanca-corporativa", "/codigo-de-etica", "/plano-de-integridade",
        "/lgpd", "/políticas", "/ouvidoria", "/progestao",
    ]),
    ("Licitações, contratos e terceirizados", [
        "/modalidade", "/fiscais-contratos", "/fiscais-de-contratos", "/relacao-terceirizados",
        "/relacao-de-terceirizados", "/plano-contratacao-anual", "/obra",
    ]),
    ("Legislação, normas e manuais", [
        "/legislacao", "/regimento-interno", "/manuais-procedimentos", "/instrumentos-tecnicos",
    ]),
    ("Planejamento, estrutura e relatórios de gestão", [
        "/planejamento-estrategico", "/plano-de-trabalho-anual", "/plano-plurianual",
        "/relatorio-acao-governamental", "/programas-e-acoes", "/projetos-inovadores",
        "/indicadores-e-lotacionogramas", "/transparencia/relatorios", "/estrutura", "/organograma",
        "/identidade-organizacional", "/contatos", "/relatorio-rpc", "/previdencia-complementar",
    ]),
    ("Serviços e atendimento ao segurado", [
        "/servicos", "/requerimentos-de-protocolo", "/certidoes-e-certificados", "/recadastramento",
        "/censo-previdenciario", "/aposentadoria", "/-/", "/eventos-esocial", "/ingresso-de-novos-servidores",
    ]),
    ("Capacitação, eventos e notícias", ["/capacitação-mtprev", "/w/", "/e-turmalina"]),
]

# ---------------------------------------------------------------- nome legível de cada seção do portal
SECOES = {
    "/": "Página inicial",
    "/alm": "ALM (gestão de ativos e passivos)",
    "/aposentadoria-compulsoria": "Aposentadoria compulsória",
    "/aposentadoria-voluntaria": "Aposentadoria voluntária",
    "/apr": "APR - Autorizações de aplicação e resgate",
    "/bens-imoveis": "Bens imóveis",
    "/bens-moveis": "Bens móveis",
    "/capacitação-mtprev": "Capacitação MTPrev",
    "/censo-previdenciario-mt": "Censo previdenciário",
    "/certidoes-e-certificados": "Certidões e certificados (CRP, Pró-Gestão)",
    "/codigo-de-etica": "Comissão e código de ética",
    "/comite-de-investimentos": "Comitê de Investimentos",
    "/comitê-de-investimentos": "Comitê de Investimentos",
    "/composicao-detalhada": "Composição detalhada da carteira",
    "/conformidade": "Conformidade previdenciária",
    "/conselho-de-previdencia": "Conselho de Previdência",
    "/conselho-fiscal": "Conselho Fiscal",
    "/contatos": "Contatos",
    "/credenciamento-das-instituicoes-financeiras": "Credenciamento de instituições financeiras",
    "/dair": "DAIR - Demonstrativo das aplicações e investimentos",
    "/demonstracoes-contabeis": "Demonstrações contábeis",
    "/dipr": "DIPR - Demonstrativo de informações previdenciárias",
    "/e-turmalina": "e-Turmalina",
    "/estrutura": "Estrutura organizacional",
    "/eventos-esocial": "Eventos eSocial",
    "/gestao-autuarial": "Gestão atuarial",
    "/governanca-corporativa": "Governança corporativa",
    "/identidade-organizacional": "Identidade organizacional",
    "/indicadores-e-lotacionogramas": "Indicadores e lotacionogramas",
    "/ingresso-de-novos-servidores": "Ingresso de novos servidores",
    "/instrumentos-tecnicos": "Instrumentos técnicos",
    "/legislacao": "Legislação",
    "/lgpd": "LGPD",
    "/manuais-procedimentos": "Manuais e procedimentos",
    "/organograma": "Organograma",
    "/ouvidoria1": "Ouvidoria",
    "/ouvidoria2": "Ouvidoria",
    "/passivo-judicial": "Passivo judicial",
    "/planejamento-estrategico-mt-prev": "Planejamento estratégico",
    "/plano-contratacao-anual": "Plano de contratação anual",
    "/plano-de-integridade": "Plano de integridade",
    "/plano-de-trabalho-anual-pta1": "Plano de Trabalho Anual (PTA)",
    "/plano-plurianual-ppa1": "Plano Plurianual (PPA)",
    "/politica-anual-de-investimentos": "Política anual de investimentos",
    "/políticas": "Políticas institucionais",
    "/posição-da-carteira": "Posição da carteira",
    "/prestacao-de-contas": "Prestação de contas",
    "/previdencia-complementar": "Previdência complementar",
    "/progestao": "Pró-Gestão",
    "/programas-e-acoes": "Programas e ações",
    "/projetos-inovadores": "Projetos inovadores",
    "/receitas-e-despesas": "Receitas e despesas",
    "/regimento-interno": "Regimento interno",
    "/relatorio-acao-governamental-relatorio-anual-de-gestao-rag": "RAG - Relatório anual de gestão",
    "/relatorio-rpc": "Relatório RPC",
    "/relatorios-de-desempenho": "Relatórios de desempenho dos investimentos",
    "/requerimentos-de-protocolo": "Requerimentos de protocolo",
    "/servicos": "Serviços",
    "/transparencia/relatorios": "Transparência - relatórios",
    "/uniseci": "UNISECI - Controle interno",
}
PREFIXOS_SECAO = [
    ("/modalidade/", "Licitações - "), ("/fiscais-contratos", "Fiscais de contratos"),
    ("/fiscais-de-contratos", "Fiscais de contratos"), ("/relacao-terceirizados", "Relação de terceirizados"),
    ("/relacao-de-terceirizados", "Relação de terceirizados"), ("/obra", "Obras"),
    ("/recadastramento", "Recadastramento"), ("/w/", "Notícias e eventos"), ("/-/", "Páginas de serviço"),
]


def nome_secao(path: str) -> str:
    raiz = path if path.startswith("/-/") else path.split("/-/")[0]
    raiz = raiz.rstrip("/") or "/"
    if raiz in SECOES:
        return SECOES[raiz]
    for pref, nome in PREFIXOS_SECAO:
        if raiz.startswith(pref):
            if pref == "/modalidade/":
                return nome + raiz.split("/")[2].replace("-", " ").capitalize()
            return nome
    return raiz


# pastas que só organizam por período: não servem para nomear subgrupo
PASTA_PERIODO = re.compile(
    r"^(anos anteriores|\d{4}|\d{1,4}|.*\b(janeiro|fevereiro|marco|abril|maio|junho|julho|agosto|setembro|"
    r"outubro|novembro|dezembro)\b.*|\d.{0,3}(trimestre|semestre|bimestre).*|exercicio.*)$"
)


def pasta_tematica(pastas: list[str]) -> str:
    for p in pastas:
        if not PASTA_PERIODO.match(sem_acento(p).strip()):
            return p
    return ""


# ---------------------------------------------------------------- tipo documental (pelo nome do arquivo)
TIPOS = [
    ("Extrato bancário / de aplicação", r"extrato|\bvinci\b|senha"),
    ("Apresentação de resultados (Comitê de Investimentos)", r"apresentacao de resul|reuniao comite de investimentos"),
    ("Nota técnica", r"nota tecnica"),
    ("Publicação no Diário Oficial", r"diario oficial|\bdoe\b"),
    ("Nota de empenho / resposta a impugnação", r"nota de empenho|impugnacao|mapa comparativo"),
    ("Lotacionograma / boletim de indicadores", r"lotacionograma|boletim de indicadores|\btrim\b"),
    ("Recibos eSocial", r"\bs ?1207\b|esocial"),
    ("Passivo judicial", r"passivo judicial"),
    ("Instrução normativa", r"instruc ?a ?o normativa"),
    ("Currículo / certificação de membro", r"graduacao|curriculo|totum|certifica(cao|do) (cpa|cga|anbima)|\bcpa\b"),
    ("Orientação técnica", r"orientacao tecnica"),
    ("Resultados DRP (receitas previdenciárias)", r"resultados drp"),
    ("Ata de reunião", r"\bata\b|\batas\b"),
    ("Calendário / cronograma de reuniões", r"calendario|cronograma"),
    ("Quadro de membros / nomeação", r"quadro.{0,4}de.{0,4}membros|nomeacao|composicao.{0,4}do.{0,4}conselho|membros"),
    ("APR (autorização de aplicação e resgate)", r"\bapr\b"),
    ("DAIR", r"\bdair\b"),
    ("DIPR", r"\bdipr\b"),
    ("Balancete", r"balancete"),
    ("Balanço / demonstração contábil", r"balanco|demonstra(cao|coes|tivo)|\bdre\b|\bdfc\b|\bdmpl\b|notas.explicativas"),
    ("Fluxo / memorial de aplicações", r"fluxo|memorial"),
    ("Composição / posição da carteira", r"composicao|carteira|fundo.capitalizado|fundo.financeiro|fundo.previdenciario"),
    ("Relatório de investimentos / desempenho", r"desempenho|rentabilidade|relatorio.{0,3}(mensal|de.investimento)|panorama|cenario"),
    ("Avaliação / relatório atuarial", r"atuari|\bdrraa\b|\balm\b"),
    ("Relatório de conformidade / controle interno", r"conformidade|\bpaaci\b|\braint\b|auditoria|controle.interno"),
    ("Relatório de governança", r"governanca"),
    ("Acórdão / parecer (TCE)", r"acordao|parecer"),
    ("Lei / lei complementar", r"\blei\b|\blc\b|lei.complementar"),
    ("Decreto", r"decreto"),
    ("Portaria", r"portaria"),
    ("Resolução", r"resolucao"),
    ("Instrução normativa", r"instrucao.normativa|\bin\b"),
    ("Edital / aviso", r"edital|aviso"),
    ("Contrato / aditivo / ata de registro", r"contrato|aditivo|ata.de.registro|\barp\b"),
    ("Termo de referência / ETP", r"termo.de.referencia|\betp\b|estudo.tecnico"),
    ("Termo / modelo processual", r"\btermo\b|modelo|despacho|etiqueta"),
    ("Requerimento / formulário", r"requerimento|formulario|declaracao|ficha|checklist|check.list"),
    ("Certidão / certificado", r"certidao|certificado|\bcrp\b"),
    ("Manual / cartilha / guia", r"manual|cartilha|guia|procedimento|\bpop\b"),
    ("Política / código / plano institucional", r"politica|codigo|plano|regimento|programa"),
    ("Receitas / despesas / orçamento", r"receita|despesa|orcament|projec|\bloa\b|\bldo\b|\bppa\b|execucao"),
    ("Relação de terceirizados / fiscais", r"terceirizad|fiscai?s|fiscal.de.contrato"),
    ("Relatório (geral)", r"relatorio|rag\b"),
    ("Apresentação / imagem / vídeo", r"\.(pptx|png|jpg|jpeg|mp4)$"),
    ("Planilha", r"\.xlsx?$"),
]
TIPOS_RE = [(nome, re.compile(rx)) for nome, rx in TIPOS]


def _tipo(texto: str) -> str | None:
    n = sem_acento(texto).replace("_", " ").replace("-", " ")
    n = re.sub(r"\s+", " ", n)
    for nome, rx in TIPOS_RE:
        if rx.search(n):
            return nome
    return None


# tipo inferido pela pasta do portal quando o nome do arquivo não diz nada (ex.: "811_Jan.pdf")
TIPO_POR_PASTA = [
    (r"extrato", "Extrato bancário / de aplicação"),
    (r"memoria|fluxo", "Fluxo / memorial de aplicações"),
    (r"instituicoes financeiras credenciadas|credenciamento", "Credenciamento de instituição financeira"),
    (r"membros", "Currículo / certificação de membro"),
    (r"resolucoes", "Resolução"),
    (r"atas", "Ata de reunião"),
    (r"orientacoes tecnicas", "Orientação técnica"),
    (r"fip|execucao", "Receitas / despesas / orçamento"),
]


def tipo_documental(nome_arq: str, caminho: str, secao: str) -> str:
    base = re.sub(r"_[0-9a-f]{8}(\.\w+)$", r"\1", nome_arq)  # remove o sufixo hash do coletor
    t = _tipo(re.sub(r"\.\w+$", "", base))
    if t:
        return t
    cam = sem_acento(caminho)
    for rx, nome in TIPO_POR_PASTA:
        if re.search(rx, cam):
            return nome
    t = _tipo(base)  # extensão (planilha, imagem...) e, por fim, o nome da seção
    return t or _tipo(secao) or "Outros / não identificado"


def ano(nome_arq: str, caminho: str) -> str:
    anos = re.findall(r"(?<!\d)(20[0-2]\d|19[89]\d)(?!\d)", nome_arq.replace("_", " ") + " " + caminho)
    return anos[0] if anos else ""


# ---------------------------------------------------------------- leitura das páginas do portal
def ler_pagina(url: str) -> str | None:
    """Converte a URL de uma página no nome do .md salvo pelo coletor."""
    p = urlparse(url).path.strip("/") or "inicio"
    nome = p.replace("/", "__") + ".md"
    arq = PAGINAS / nome
    if not arq.exists():
        arq = PAGINAS / unquote(nome)
    return arq.read_text(encoding="utf-8", errors="ignore") if arq.exists() else None


def breadcrumb(md: str) -> list[str]:
    """Itens '- X' que vêm depois de '- Início' numa página de pasta da biblioteca."""
    linhas = [l.strip() for l in md.splitlines()]
    if "- Início" not in linhas:
        return []
    i = len(linhas) - 1 - linhas[::-1].index("- Início")  # o último: antes pode haver menu lateral
    itens = []
    for l in linhas[i + 1:]:
        if not l:
            continue
        if l.startswith("- ") and not l.startswith("- Versão"):
            itens.append(l[2:].strip())
        else:
            break
    return itens


_cache_pasta: dict[str, list[str]] = {}


def caminho_biblioteca(url_view_file: str) -> list[str]:
    """Para um documento de biblioteca (view_file), devolve o caminho de pastas até ele."""
    md = ler_pagina(url_view_file)
    if not md:
        return []
    m = re.search(r"\]\((https://www\.mtprev\.mt\.gov\.br/[^)\s?]+/document_library/\w+/view/\d+)", md)
    if not m:
        return []
    url_pasta = m.group(1)
    if url_pasta not in _cache_pasta:
        mdp = ler_pagina(url_pasta)
        _cache_pasta[url_pasta] = breadcrumb(mdp) if mdp else []
    return _cache_pasta[url_pasta]


def grupo_por_caminho(path: str) -> str:
    p = unquote(path)
    for nome, prefixos in GRUPOS:
        if any(p.startswith(pref) for pref in prefixos):
            return nome
    return "Outros"


def md5(arq: Path) -> str:
    h = hashlib.md5()
    with arq.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def main() -> None:
    # documento -> páginas de origem
    origens: dict[str, list[str]] = defaultdict(list)
    for linha in (RAIZ / "dados" / "indice.jsonl").open(encoding="utf-8"):
        r = json.loads(linha)
        if r.get("tipo") == "documento" and r.get("arquivo"):
            origens[r["arquivo"]].append(r["pagina_origem"])

    sem_texto = set()
    st = TEXTO / "_sem_texto.txt"
    if st.exists():
        sem_texto = {l.strip() for l in st.read_text(encoding="utf-8").splitlines() if l.strip()}

    linhas = []
    # arquivos movidos para documentos_mtp/: o manifesto guarda o caminho original (usado no índice e em texto/)
    original_de: dict[str, str] = {}
    manifesto = DOCS_MTP / "manifesto.csv"
    if manifesto.exists():
        with manifesto.open(encoding="utf-8-sig") as f:
            for m in csv.DictReader(f, delimiter=";"):
                original_de[m["Novo caminho"]] = m["Caminho original"]

    arquivos = sorted(p for base in (DOCS, DOCS_MTP) for p in base.rglob("*")
                      if p.is_file() and p.name != "manifesto.csv")
    for n, arq in enumerate(arquivos, 1):
        atual = arq.relative_to(RAIZ).as_posix()
        rel = original_de.get(atual, atual)
        urls = sorted(set(origens.get(rel, [])), key=len)
        url = urls[0] if urls else ""
        path = unquote(urlparse(url).path) if url else ""

        pastas = caminho_biblioteca(url) if "/view_file/" in url else []
        grupo = grupo_por_caminho(path) if path != "/" else "Planejamento, estrutura e relatórios de gestão"
        secao = nome_secao(path) if url else "Sem página de origem"
        caminho = " > ".join([secao] + pastas)
        tipo = tipo_documental(arq.name, caminho, secao)
        tema = pasta_tematica(pastas)
        if tema:
            subgrupo = f"{secao} > {tema}"
        elif secao in ("Legislação", "Serviços", "Requerimentos de protocolo", "Manuais e procedimentos"):
            subgrupo = f"{secao} > {tipo}"
        else:
            subgrupo = secao

        txt = TEXTO / (rel.split("/", 1)[1].replace("/", "__") + ".txt")
        if rel in sem_texto:
            situacao_texto = "sem texto (escaneado/imagem)"
        elif txt.exists():
            situacao_texto = "texto extraído"
        else:
            situacao_texto = "não extraído (erro/senha ou formato)"

        texto = txt.read_text(encoding="utf-8", errors="ignore")[:300_000] if txt.exists() else ""
        pts = pontuar(arq.name, caminho, texto, grupo)
        servicos = classificar(pts, grupo)
        relevancia = min((servicos.values()), key=NIVEIS.index) if servicos else ""

        linhas.append({
            "Grupo": grupo,
            "Subgrupo": subgrupo,
            "Caminho no portal": caminho,
            "Tipo documental": tipo,
            "Ano": ano(arq.name, caminho),
            "Arquivo": arq.name,
            "Extensão": arq.suffix.lower().lstrip("."),
            "Tamanho (KB)": round(arq.stat().st_size / 1024, 1),
            "Texto": situacao_texto,
            "MD5": md5(arq),
            "Página de origem": url,
            "Caminho local": atual,
            "Serviços MTP": "; ".join(f"{c} {SERVICOS[c]} ({n})" for c, n in servicos.items()),
            "Relevância MTP": relevancia,
            "_servicos": servicos,
            "_pontos": pts,
        })
        if n % 500 == 0:
            print(f"{n}/{len(arquivos)} classificados...")

    # duplicatas exatas
    por_hash = Counter(l["MD5"] for l in linhas)
    vistos: set[str] = set()
    for l in sorted(linhas, key=lambda x: x["Caminho local"]):
        if por_hash[l["MD5"]] > 1:
            l["Duplicata"] = "cópia" if l["MD5"] in vistos else "original (tem cópias)"
            vistos.add(l["MD5"])
        else:
            l["Duplicata"] = ""

    linhas.sort(key=lambda l: (l["Grupo"], l["Subgrupo"], l["Tipo documental"], l["Ano"], l["Arquivo"]))
    colunas = ["Grupo", "Subgrupo", "Caminho no portal", "Tipo documental", "Serviços MTP", "Relevância MTP",
               "Ano", "Arquivo", "Extensão",
               "Tamanho (KB)", "Texto", "Duplicata", "Página de origem", "Caminho local", "MD5"]

    with SAIDA_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=colunas, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)

    gerar_xlsx(linhas, colunas)
    print(f"{len(linhas)} arquivos classificados -> {SAIDA_XLSX.relative_to(RAIZ)}")


def resumo(linhas, chave):
    agg = defaultdict(lambda: {"qtd": 0, "kb": 0.0, "tipos": Counter(), "anos": set(), "sem_txt": 0,
                               "dup": 0, "ex": [], "grupo": ""})
    for l in linhas:
        a = agg[chave(l)]
        a["grupo"] = l["Grupo"]
        a["qtd"] += 1
        a["kb"] += l["Tamanho (KB)"]
        a["tipos"][l["Tipo documental"]] += 1
        if l["Ano"]:
            a["anos"].add(l["Ano"])
        if l["Texto"] != "texto extraído":
            a["sem_txt"] += 1
        if l["Duplicata"] == "cópia":
            a["dup"] += 1
        if len(a["ex"]) < 3:
            a["ex"].append(l["Arquivo"])
    return agg


def estilo_cabecalho(ws, ncols):
    for c in range(1, ncols + 1):
        cel = ws.cell(row=1, column=c)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor="1B7A3A")
        cel.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def validacao_decisao(ws, col_letra, n):
    dv = DataValidation(type="list", formula1='"Manter,Excluir,Analisar"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{col_letra}2:{col_letra}{n + 1}")


def gerar_xlsx(linhas, colunas):
    wb = Workbook()

    # ---- Resumo por grupo
    ws = wb.active
    ws.title = "Resumo por grupo"
    cab = ["Grupo", "Qtd. arquivos", "Tamanho (MB)", "Período (anos)", "Principais tipos documentais",
           "Sem texto extraído", "Cópias duplicadas", "Relacionados a MTP01–MTP10 (alta / média / baixa)",
           "Decisão", "Observação"]
    ws.append(cab)
    agg = resumo(linhas, lambda l: l["Grupo"])
    mtp = defaultdict(Counter)
    for l in linhas:
        mtp[l["Grupo"]][l["Relevância MTP"]] += 1
    for g, a in sorted(agg.items(), key=lambda x: -x[1]["qtd"]):
        anos = sorted(a["anos"])
        ws.append([g, a["qtd"], round(a["kb"] / 1024, 1), f"{anos[0]}–{anos[-1]}" if anos else "",
                   "; ".join(f"{t} ({q})" for t, q in a["tipos"].most_common(5)), a["sem_txt"], a["dup"],
                   " / ".join(str(mtp[g][n]) for n in NIVEIS), "", ""])
    ws.append(["TOTAL", len(linhas), round(sum(l["Tamanho (KB)"] for l in linhas) / 1024, 1), "", "",
               sum(1 for l in linhas if l["Texto"] != "texto extraído"),
               sum(1 for l in linhas if l["Duplicata"] == "cópia"),
               " / ".join(str(sum(1 for l in linhas if l["Relevância MTP"] == n)) for n in NIVEIS), "", ""])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    estilo_cabecalho(ws, len(cab))
    validacao_decisao(ws, "I", len(agg))
    for col, w in zip("ABCDEFGHIJ", [42, 12, 13, 14, 90, 12, 12, 22, 12, 40]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        row[4].alignment = Alignment(wrap_text=True, vertical="top")

    # ---- Subgrupos
    ws = wb.create_sheet("Subgrupos")
    cab = ["Grupo", "Subgrupo", "Qtd. arquivos", "Tamanho (MB)", "Período (anos)", "Tipos documentais",
           "Sem texto extraído", "Cópias duplicadas", "Exemplos de arquivos", "Decisão", "Observação"]
    ws.append(cab)
    agg = resumo(linhas, lambda l: (l["Grupo"], l["Subgrupo"]))
    for (g, s), a in sorted(agg.items(), key=lambda x: (x[0][0], -x[1]["qtd"])):
        anos = sorted(a["anos"])
        ws.append([g, s, a["qtd"], round(a["kb"] / 1024, 1), f"{anos[0]}–{anos[-1]}" if anos else "",
                   "; ".join(f"{t} ({q})" for t, q in a["tipos"].most_common(4)), a["sem_txt"], a["dup"],
                   " | ".join(a["ex"]), "", ""])
    estilo_cabecalho(ws, len(cab))
    validacao_decisao(ws, "J", len(agg))
    for col, w in zip("ABCDEFGHIJK", [34, 60, 10, 11, 12, 60, 10, 10, 70, 11, 30]):
        ws.column_dimensions[col].width = w

    # ---- Tipos documentais
    ws = wb.create_sheet("Por tipo documental")
    cab = ["Tipo documental", "Qtd. arquivos", "Tamanho (MB)", "Grupos onde aparece", "Decisão"]
    ws.append(cab)
    tipos = defaultdict(lambda: [0, 0.0, Counter()])
    for l in linhas:
        t = tipos[l["Tipo documental"]]
        t[0] += 1
        t[1] += l["Tamanho (KB)"]
        t[2][l["Grupo"]] += 1
    for t, (q, kb, gs) in sorted(tipos.items(), key=lambda x: -x[1][0]):
        ws.append([t, q, round(kb / 1024, 1), "; ".join(f"{g} ({n})" for g, n in gs.most_common()), ""])
    estilo_cabecalho(ws, len(cab))
    validacao_decisao(ws, "E", len(tipos))
    for col, w in zip("ABCDE", [42, 12, 12, 110, 12]):
        ws.column_dimensions[col].width = w

    # ---- Inventário
    ws = wb.create_sheet("Inventário")
    cab = colunas + ["Decisão"]
    ws.append(cab)
    for l in linhas:
        ws.append([l[c] for c in colunas] + [""])
    estilo_cabecalho(ws, len(cab))
    validacao_decisao(ws, get_column_letter(len(cab)), len(linhas))
    larguras = [30, 45, 60, 32, 50, 11, 7, 60, 7, 10, 24, 18, 50, 60, 34, 11]
    for i, w in enumerate(larguras, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    abas_servicos(wb, linhas)
    wb.save(SAIDA_XLSX)


def abas_servicos(wb, linhas):
    """Abas ligadas ao catálogo MTP01–MTP10 da situação-problema (ficam no início da pasta de trabalho)."""
    pares = [(cod, nivel, l) for l in linhas for cod, nivel in l["_servicos"].items()]
    ordem = {n: i for i, n in enumerate(NIVEIS)}

    # ---- Resumo por serviço
    ws = wb.create_sheet("Serviços MTP", 0)
    cab = ["Código", "Serviço", "Docs relevância alta", "Docs relevância média", "Docs relevância baixa",
           "Total", "Grupos de origem (alta + média)", "Principais documentos (alta)"]
    ws.append(cab)
    for cod, nome in SERVICOS.items():
        ps = [(n, l) for c, n, l in pares if c == cod]
        cont = Counter(n for n, _ in ps)
        grupos = Counter(l["Grupo"] for n, l in ps if n != "Baixa")
        altos = sorted((l for n, l in ps if n == "Alta"), key=lambda l: -l["_pontos"][cod])
        nomes = list(dict.fromkeys(re.sub(r"_[0-9a-f]{8}(\.\w+)$", r"\1", l["Arquivo"]) for l in altos))
        resto = f"\n... e mais {len(nomes) - 8}" if len(nomes) > 8 else ""
        ws.append([cod, nome, cont["Alta"], cont["Média"], cont["Baixa"], len(ps),
                   "; ".join(f"{g} ({q})" for g, q in grupos.most_common()),
                   "\n".join(nomes[:8]) + resto])
    sem = sum(1 for l in linhas if not l["_servicos"])
    ws.append(["—", "Sem relação com MTP01–MTP10", "", "", "", sem, "", ""])
    estilo_cabecalho(ws, len(cab))
    for col, w in zip("ABCDEFGH", [9, 32, 11, 11, 11, 9, 60, 90]):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for cel in row:
            cel.alignment = Alignment(wrap_text=True, vertical="top")

    # ---- Um registro por par documento x serviço
    ws = wb.create_sheet("Documentos por serviço", 1)
    cab = ["Código", "Serviço", "Relevância", "Pontuação", "Grupo", "Subgrupo", "Tipo documental", "Ano",
           "Arquivo", "Texto", "Duplicata", "Caminho local", "Decisão"]
    ws.append(cab)
    pares.sort(key=lambda p: (p[0], ordem[p[1]], -p[2]["_pontos"][p[0]], p[2]["Arquivo"]))
    for cod, nivel, l in pares:
        ws.append([cod, SERVICOS[cod], nivel, l["_pontos"][cod], l["Grupo"], l["Subgrupo"], l["Tipo documental"],
                   l["Ano"], l["Arquivo"], l["Texto"], l["Duplicata"], l["Caminho local"], ""])
    estilo_cabecalho(ws, len(cab))
    validacao_decisao(ws, "M", len(pares))
    for col, w in zip("ABCDEFGHIJKLM", [9, 28, 10, 10, 34, 45, 32, 7, 70, 24, 18, 60, 11]):
        ws.column_dimensions[col].width = w
    cores = {"Alta": "C6EFCE", "Média": "FFEB9C", "Baixa": "F2F2F2"}
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        row[0].fill = PatternFill("solid", fgColor=cores[row[0].value])


if __name__ == "__main__":
    main()
