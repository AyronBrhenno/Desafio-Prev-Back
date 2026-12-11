"""Crawler dos dados públicos do site do MTPREV (www.mtprev.mt.gov.br).

Saída:
  dados/paginas/<slug>.md        texto de cada página do portal
  documentos_originais/<...>     arquivos anexados originais (pdf, docx, xlsx, ...)
  dados/indice.jsonl           um registro por página/documento (url, título, origem, arquivo)

Uso:  python scripts/crawl_mtprev.py [--max-paginas 3000] [--delay 0.3]
É retomável: arquivos já baixados são pulados.
"""
import argparse
import hashlib
import json
import re
import sys
import time
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote, urlunparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.mtprev.mt.gov.br"
HOSTS = {"www.mtprev.mt.gov.br", "mtprev.mt.gov.br"}
SEEDS = ["/", "/inicio", "/transparencia", "/mapa-do-site", "/noticias", "/legislacao", "/servicos"]
SKIP_PREFIXES = ("/en/", "/es/", "/o/", "/combo", "/c/", "/image/", "/api/", "/web/guest/login", "/group/")
SKIP_EXT = (".css", ".js", ".ico", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".woff", ".woff2", ".ttf")
DOC_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".csv", ".ods", ".odt", ".ppt", ".pptx", ".zip", ".rar", ".txt", ".json", ".xml")

PROJ = Path(__file__).resolve().parent.parent
ROOT = PROJ / "dados"
PAGES = ROOT / "paginas"
DOCS = PROJ / "documentos_originais"

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; mtprev-dados-publicos/1.0)"


def norm(url: str) -> str | None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or p.hostname not in HOSTS:
        return None
    path = re.sub(r"/+", "/", p.path) or "/"
    if path.startswith("/web/mt-prev/"):
        path = path[len("/web/mt-prev"):]
    # /pt/, /pt_BR/, /pt-BR/ servem o mesmo conteúdo da raiz
    path = re.sub(r"^/pt(?:[_-]BR)?(?=/|$)", "", path, flags=re.I) or "/"
    # parâmetros de portlet do Liferay geram infinitas variações; mantemos só paginação simples
    query = p.query
    if any(k in query for k in ("p_p_", "p_auth", "_com_liferay", "redirect")):
        query = ""
    # "delta" (itens por página) duplica listagens; paginamos só com o tamanho padrão
    query = "&".join(sorted(kv for kv in query.split("&") if kv and not kv.startswith("delta=")))
    return urlunparse(("https", "www.mtprev.mt.gov.br", path, "", query, ""))


def is_document(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.startswith("/documents/") or path.endswith(DOC_EXT)


def safe_name(s: str, maxlen: int = 120) -> str:
    s = re.sub(r"[^\w.\-]+", "_", unquote(s).replace("+", " "), flags=re.UNICODE).strip("_")
    return s[:maxlen] or "index"


def doc_path(url: str, content_disposition: str | None) -> Path:
    path = unquote(urlparse(url).path)
    parts = [p for p in path.split("/") if p]
    name = None
    if content_disposition:
        m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", content_disposition)
        if m:
            name = unquote(m.group(1))
    # /documents/<grupo>/<pasta>/<arquivo>/<uuid>
    if not name:
        cand = [p for p in parts if "." in p and not re.fullmatch(r"[0-9a-f\-]{36}", p)]
        name = cand[-1] if cand else parts[-1]
    folder = parts[2] if len(parts) > 3 and parts[0] == "documents" else "outros"
    h = hashlib.md5(urlparse(url).path.encode()).hexdigest()[:8]
    stem, dot, ext = unquote(name).rpartition(".")
    if dot and 1 <= len(ext) <= 5:
        fname = f"{safe_name(stem)}_{h}.{safe_name(ext).lower()}"
    else:
        fname = f"{safe_name(name)}_{h}"
    return DOCS / folder / fname


def extract(html: str):
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.get_text(strip=True) if soup.title else "").replace(" - MTPREV", "")
    links = [a.get("href") for a in soup.find_all("a", href=True)]
    links += [f.get("src") for f in soup.find_all(["iframe", "embed"], src=True)]
    main = soup.select_one("#content") or soup.select_one("#main-content") or soup.body or soup
    for tag in main.select("script, style, noscript, header, footer, nav, form, .portlet-topper, #banner, #footer, .cookies-banner"):
        tag.decompose()
    lines = []
    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li", "td", "th", "a"]):
        if el.find(["p", "li", "table", "h1", "h2", "h3"]):
            continue
        txt = " ".join(el.get_text(" ", strip=True).split())
        if not txt:
            continue
        if el.name.startswith("h"):
            txt = "#" * int(el.name[1]) + " " + txt
        elif el.name == "li":
            txt = "- " + txt
        elif el.name == "a" and el.get("href"):
            if el.find_parent(["p", "li", "td", "th"]):
                continue
            txt = f"[{txt}]({el['href']})"
        if not lines or lines[-1] != txt:
            lines.append(txt)
    return title, "\n\n".join(lines), links


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-paginas", type=int, default=3000)
    ap.add_argument("--delay", type=float, default=0.3)
    args = ap.parse_args()

    PAGES.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    # documentos já baixados em execuções anteriores (evita nova requisição)
    known = {}
    old_index = ROOT / "indice.jsonl"
    if old_index.exists():
        for line in old_index.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("tipo") == "documento" and (PROJ / rec["arquivo"]).exists():
                known[urlparse(norm(rec["url"]) or rec["url"]).path] = rec["arquivo"]
    index = open(old_index, "w", encoding="utf-8")

    queue = deque(norm(BASE + s) for s in SEEDS)
    seen_pages, seen_docs = set(queue), {}
    n_pages = n_docs = 0

    while queue and n_pages < args.max_paginas:
        url = queue.popleft()
        try:
            r = session.get(url, timeout=40)
        except requests.RequestException as e:
            print(f"[erro] {url}: {e}", flush=True)
            continue
        time.sleep(args.delay)
        ctype = r.headers.get("content-type", "")
        if r.status_code != 200 or "text/html" not in ctype:
            continue
        final = norm(r.url) or url
        title, text, links = extract(r.text)
        slug = safe_name(urlparse(final).path.strip("/").replace("/", "__") or "inicio")
        if urlparse(final).query:
            slug += "_" + hashlib.md5(final.encode()).hexdigest()[:6]
        (PAGES / f"{slug}.md").write_text(f"---\nurl: {final}\ntitulo: {title}\n---\n\n# {title}\n\n{text}\n", encoding="utf-8")
        index.write(json.dumps({"tipo": "pagina", "url": final, "titulo": title, "arquivo": f"dados/paginas/{slug}.md"}, ensure_ascii=False) + "\n")
        n_pages += 1
        print(f"[pag {n_pages}] {final}  (fila {len(queue)}, docs {n_docs})", flush=True)

        for href in links:
            if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue
            absu = urljoin(final, href)
            u = norm(absu)
            if not u:
                continue
            path = urlparse(u).path
            if is_document(u):
                key = path
                if key in seen_docs:
                    continue
                seen_docs[key] = True
                if key in known:
                    n_docs += 1
                    index.write(json.dumps({"tipo": "documento", "url": absu, "pagina_origem": final, "titulo_origem": title,
                                            "arquivo": known[key]}, ensure_ascii=False) + "\n")
                    continue
                try:
                    with session.get(absu, timeout=120, stream=True) as d:
                        if d.status_code != 200 or "text/html" in d.headers.get("content-type", ""):
                            continue
                        dest = doc_path(u, d.headers.get("content-disposition"))
                        if not dest.exists():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            tmp = dest.with_suffix(dest.suffix + ".part")
                            with open(tmp, "wb") as f:
                                for chunk in d.iter_content(1 << 16):
                                    f.write(chunk)
                            tmp.replace(dest)
                    n_docs += 1
                    index.write(json.dumps({"tipo": "documento", "url": absu, "pagina_origem": final, "titulo_origem": title,
                                            "arquivo": dest.relative_to(PROJ).as_posix()}, ensure_ascii=False) + "\n")
                    index.flush()
                    time.sleep(args.delay)
                except requests.RequestException as e:
                    print(f"[erro doc] {absu}: {e}", flush=True)
            elif u not in seen_pages and not path.startswith(SKIP_PREFIXES) and not path.lower().endswith(SKIP_EXT):
                seen_pages.add(u)
                queue.append(u)

    index.close()
    print(f"FIM: {n_pages} páginas, {n_docs} documentos em {ROOT}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
