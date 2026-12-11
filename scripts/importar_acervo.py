"""Importa para o acervo RAG os dados JÁ EXTRAÍDOS do portal MTPrev (pasta `dados/`).

Fontes: `dados/indice.jsonl` (URL → arquivo), `dados/paginas/*.md` (páginas) e `dados/texto/*.txt` (texto dos PDFs).

Perfis:
- `curado` (padrão): fontes citadas no catálogo de serviços + páginas e documentos sobre os temas
  previdenciários atendidos (aposentadoria, pensão, averbação, CTC, censo, prova de vida, requerimentos...).
- `completo`: todo o material extraído (inclui licitações, diários oficiais etc.).

Garantias:
- Idempotente: (documento, hash do texto) e (chunk, modelo de embedding) são únicos.
- Documentos com CPF válido são registrados como `nao_autorizado`, com texto mascarado e SEM indexação
  (o README da coleta alerta que parte dos documentos contém CPFs reais).
- Versões antigas da Cartilha e materiais de censos anteriores ficam como `substituido`/`historico`
  e só aparecem na consulta histórica.

Uso:  python -m scripts.importar_acervo [--perfil curado|completo] [--dir ./dados] [--limite N]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import time
import unicodedata
import urllib.parse
from datetime import date
from pathlib import Path

from sqlalchemy import func, select

from app.ai import embeddings
from app.core.config import get_settings
from app.core.database import sessao
from app.models.acervo import ChunkDocumento, DocumentoAcervo
from app.rag import indexador
from app.rules import catalogo
from app.security import pii

log = logging.getLogger("mtprev.importar_acervo")

# Fontes do catálogo cujo URL não consta do índice da coleta (URLs com sufixo de versão do Liferay).
FALLBACK_CATALOGO = {
    "DOC-checklist-pensao-ex-conjuge": "texto/18975255__CHECKLIST_PENSÃO_-_Beneficiário_-_Ex-conjuge_f6864e59.pdf.txt",
    "DOC-passo-a-passo-averbacao": "texto/16397391__Atualizado_10.2023_-_Passo_a_Passo_-_Averbação_Tempo_de_Contribuição_640be3bc.pdf.txt",
    "PAG-censo-2027": "paginas/censo-previdenciário-2027.md",
}

TEMAS = ("aposentadoria", "aposentar", "pensao", "averbacao", "tempo-de-contribuicao", "tempo_de_contribuicao", "ctc", "dtc",
         "certidao", "censo", "recadastramento", "prova-de-vida", "requerimento", "dependente", "pericia", "abono",
         "isencao", "beneficio", "cartilha", "passo", "checklist", "obito", "atualizacao-cadastral", "reversao",
         "consignacao", "compensacao-previdenciaria", "perguntas", "duvidas", "faq", "servidor", "regras")
# "/w/" = notícias do portal (citam pessoas reais e não são fonte normativa de serviço).
EXCLUIR = ("/w/", "licitac", "dispensa", "pregao", "contrato", "apr__", "diario_oficial", "/apr", "ata_", "ata-", "investiment",
           "balancete", "credenciamento", "etica", "asset_publisher", "document_library", "feriados", "comite", "conselho",
           "folha-de-pagamento", "transparencia", "agenda-executiva", "noticia", "edital_pericia", "edital-pericia",
           "impugnacao", "impungnacao", "proposta", "termo_de_referencia")

# (padrão no nome do arquivo normalizado, situação de vigência, rótulo de versão)
VIGENCIA = [
    ("versao_12_02_2026", "vigente", "12/02/2026"),
    ("versao_08_01_2026", "substituido", "08/01/2026"),
    ("julho_2024_-_cartilha", "substituido", "jul/2024"),
    ("14673518__cartilha", "substituido", "anterior a 2024"),
    ("censo_2023", "historico", "Censo 2023"),
    ("censo-previdenciario-2020", "historico", "Censo 2020"),
    ("censo_cadastral_obrigatorio", "historico", "Censo 2020"),
    ("recadastramento-mt-ms-2023", "historico", "2023"),
    ("recadastramento-mt-ms-uniao-2025", "historico", "2025"),
]

TIPOS = [("checklist", "checklist"), ("cartilha", "cartilha"), ("passo", "manual"), ("manual", "manual"),
         ("tutorial", "manual"), ("requerimento", "formulario"), ("declaracao", "formulario"), ("portaria", "normativo"),
         ("resolucao", "normativo"), ("decreto", "normativo"), ("instrucao_normativa", "normativo"), ("lei_", "normativo"),
         ("edital", "edital"), ("perguntas", "perguntas_frequentes"), ("faq", "perguntas_frequentes")]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _ler_pagina(p: Path) -> tuple[str, str]:
    bruto = p.read_text(encoding="utf-8", errors="replace")
    corpo = re.sub(r"\A---\n.*?\n---\n", "", bruto, flags=re.S)
    titulo = ""
    for linha in corpo.splitlines():
        t = linha.strip().lstrip("#").strip()
        if t and t.upper() != "MT PREV":
            titulo = t
            break
    corpo = re.sub(r"^# MT PREV\s*$", "", corpo, count=1, flags=re.M).strip()
    return titulo[:200], corpo


def _ler_texto(p: Path) -> tuple[str, str]:
    bruto = p.read_text(encoding="utf-8", errors="replace")
    corpo = re.sub(r"\Aarquivo: .*\n", "", bruto).strip()
    nome = re.sub(r"_[0-9a-f]{8}\.\w+\.txt$", "", p.name)
    nome = nome.split("__", 1)[-1].replace("_", " ").strip()
    return nome[:200], corpo


def _titulo_url(url: str) -> str:
    seg = urllib.parse.unquote(url.rstrip("/").rsplit("/", 1)[-1])
    seg = re.sub(r"^\d+-", "", seg).replace("-", " ").strip()
    return seg[:1].upper() + seg[1:] if seg else "Página MTPrev"


def _caminho_texto(base: Path, arquivo: str) -> Path:
    if arquivo.startswith("dados/"):
        return base / arquivo.removeprefix("dados/")
    partes = arquivo.split("/")  # documentos_originais/<pasta>/<arquivo>
    return base / "texto" / f"{partes[1]}__{partes[-1]}.txt"


def _vigencia(chave: str) -> tuple[str, str | None]:
    for padrao, sit, rot in VIGENCIA:
        if padrao in chave:
            return sit, rot
    return "vigente", None


def _tipo(chave: str, pagina: bool) -> str:
    if pagina:
        return "pagina_institucional"
    for padrao, tipo in TIPOS:
        if padrao in chave:
            return tipo
    return "documento_institucional"


def _servicos(titulo: str, texto: str) -> list[str]:
    _, ranking = catalogo.classificar_servico(f"{titulo} {titulo} {texto[:4000]}")
    return [c for c, pts in ranking if c not in ("MTP05",) and pts >= 2][:3]


def coletar(base: Path, perfil: str) -> list[dict]:
    indice = base / "indice.jsonl"
    if not indice.exists():
        raise SystemExit(f"Índice não encontrado: {indice}")
    por_url: dict[str, dict] = {}
    entradas: dict[str, dict] = {}
    with indice.open(encoding="utf-8") as fh:
        for linha in fh:
            r = json.loads(linha)
            por_url.setdefault(r["url"], r)
            por_url.setdefault(urllib.parse.unquote(r["url"]), r)
            caminho = _caminho_texto(base, r["arquivo"])
            entradas.setdefault(str(caminho), {"url": r["url"], "pagina": r["tipo"] == "pagina", "caminho": caminho,
                                               "pagina_origem": r.get("pagina_origem")})
    # 1) Fontes do catálogo: identificador estável, título e serviços definidos pelo catálogo.
    forcados: dict[str, dict] = {}
    for s in catalogo.servicos():
        for f in s.get("fontes", []):
            item = forcados.setdefault(f["id"], {"identificador": f["id"], "titulo": f["titulo"], "url": f["url"],
                                                 "servicos": set(), "catalogo": True})
            item["servicos"].add(s["codigo"])
            if "caminho" not in item:
                r = por_url.get(f["url"]) or por_url.get(urllib.parse.unquote(f["url"]))
                if r:
                    item["caminho"] = _caminho_texto(base, r["arquivo"])
                    item["pagina"] = r["tipo"] == "pagina"
                elif f["id"] in FALLBACK_CATALOGO:
                    item["caminho"] = base / FALLBACK_CATALOGO[f["id"]]
                    item["pagina"] = FALLBACK_CATALOGO[f["id"]].startswith("paginas/")
    selecionados = []
    usados = set()
    for item in forcados.values():
        if item.get("caminho") and item["caminho"].exists():
            usados.add(str(item["caminho"]))
            selecionados.append({**item, "servicos": sorted(item["servicos"])})
        else:
            log.warning("fonte do catálogo sem arquivo extraído: %s", item["identificador"])
    # 2) Demais páginas/documentos.
    for chave, e in entradas.items():
        if chave in usados or not e["caminho"].exists():
            continue
        alvo = _norm(f"{e['url']} {e['caminho'].name}")
        if perfil == "curado" and (not any(t in alvo for t in TEMAS) or any(x in alvo for x in EXCLUIR)):
            continue
        prefixo = "PAG" if e["pagina"] else "DOC"
        slug = re.sub(r"[^a-z0-9]+", "-", _norm(e["caminho"].stem))[:50].strip("-")
        ident = f"{prefixo}-{hashlib.sha1(chave.encode()).hexdigest()[:10]}-{slug}"[:80]  # noqa: S324 — identificador, não segurança
        selecionados.append({"identificador": ident, "url": e["url"], "caminho": e["caminho"], "pagina": e["pagina"],
                             "pagina_origem": e.get("pagina_origem"), "catalogo": False})
        usados.add(chave)
    return selecionados


def importar(perfil: str = "curado", base: Path | None = None, limite: int | None = None, min_chars: int = 200) -> dict:
    base = (base or get_settings().acervo_dir).resolve()
    itens = coletar(base, perfil)
    if limite:
        itens = itens[:limite]
    stats = {"perfil": perfil, "selecionados": len(itens), "documentos": 0, "versoes_novas": 0, "indexados": 0,
             "bloqueados_dados_pessoais": 0, "ignorados_curtos": 0, "falhas": 0}
    inicio = time.perf_counter()
    for n, it in enumerate(itens, 1):
        try:
            titulo_arq, texto = (_ler_pagina if it["pagina"] else _ler_texto)(it["caminho"])
            if len(texto) < min_chars:
                stats["ignorados_curtos"] += 1
                continue
            chave = _norm(f"{it['caminho'].name} {it['url']}")
            situacao, rotulo = _vigencia(chave)
            titulo = it.get("titulo") or (titulo_arq if it["pagina"] and len(titulo_arq) > 3 else None) \
                or (_titulo_url(it["url"]) if it["pagina"] else titulo_arq)
            servicos = it.get("servicos") or _servicos(titulo, texto)
            meta = {"titulo": titulo, "tipo_documental": _tipo(chave, it["pagina"]),
                    "formato": "html" if it["pagina"] else it["caminho"].name.rsplit(".", 2)[-2].lower()[:20],
                    "url": it["url"][:1000], "pagina_origem": (it.get("pagina_origem") or "")[:1000] or None,
                    "data_acesso": date.fromtimestamp(it["caminho"].stat().st_mtime), "situacao_vigencia": situacao,
                    "versao_rotulo": rotulo, "servicos_relacionados": servicos,
                    "finalidade": "Fonte institucional pública do portal MTPrev (coleta automatizada).",
                    "caminho_local": str(it["caminho"].relative_to(base)).replace("\\", "/")[:600]}
            with sessao() as db:
                doc = indexador.registrar_documento(db, it["identificador"], meta, status_autorizacao="autorizado")
                if pii.lista_de_pessoas(texto):
                    # Lista nominal de terceiros: nunca entra; se já entrou (importação anterior), é expurgada.
                    indexador.expurgar_dados_pessoais(db, doc)
                    db.commit()
                    stats["bloqueados_dados_pessoais"] += 1
                    continue
                paginas = len(re.findall(r"^\[página \d+\]", texto, flags=re.M)) or None
                versao, nova = indexador.registrar_versao(db, doc, texto, paginas)
                stats["documentos"] += 1
                stats["versoes_novas"] += int(nova)
                if doc.contem_dados_pessoais:
                    stats["bloqueados_dados_pessoais"] += 1
                elif versao.status_indexacao != "indexada" or versao.modelo_embeddings != embeddings.nome_modelo():
                    r = indexador.indexar_versao(db, versao)
                    stats["indexados"] += int(not r.get("bloqueado"))
                db.commit()
        except Exception as e:  # um arquivo problemático não interrompe a importação
            stats["falhas"] += 1
            log.error("falha ao importar %s: %s", it["caminho"], e)
        if n % 50 == 0:
            log.info("progresso %s/%s", n, len(itens))
    if perfil == "curado" and not limite:
        # Sincroniza: documentos importados antes e que saíram do filtro curado são desativados (nunca os cadastrados à mão).
        ids = {it["identificador"] for it in itens}
        with sessao() as db:
            antigos = db.scalars(select(DocumentoAcervo).where(DocumentoAcervo.ativo, DocumentoAcervo.cadastrado_por_id.is_(None),
                                                               DocumentoAcervo.identificador.not_in(ids))).all()
            for doc in antigos:
                indexador.desativar(db, doc, "Fora do perfil curado de importação.")
            stats["desativados_fora_do_perfil"] = len(antigos)
    with sessao() as db:
        stats["total_documentos_acervo"] = db.scalar(select(func.count()).select_from(DocumentoAcervo))
        stats["total_chunks"] = db.scalar(select(func.count()).select_from(ChunkDocumento))
    stats["duracao_s"] = round(time.perf_counter() - inicio, 1)
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--perfil", choices=["curado", "completo"], default="curado")
    ap.add_argument("--dir", type=Path, default=None, help="pasta 'dados' (padrão: ACERVO_DIR)")
    ap.add_argument("--limite", type=int, default=None)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print(json.dumps(importar(a.perfil, a.dir, a.limite), ensure_ascii=False, indent=2))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
