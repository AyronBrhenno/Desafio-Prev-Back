"""Demonstração REAL via HTTP. Não injeta eventos nem aprova respostas automaticamente.

Uso: .venv/Scripts/python scripts/demonstrar_ai.py [--audio caminho.wav]
Cria somente um pedido fictício de Diego. Credenciais são lidas do .env e não são impressas.
"""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audio", type=Path)
    p.add_argument("--base", default="http://127.0.0.1:8000/api/v1")
    p.add_argument("--incompleto", action="store_true")
    args = p.parse_args()
    env = dotenv_values(ROOT / ".env")
    senha = env.get("SEED_SENHA_DEMO") or "Demo@MTPrev2026"
    clientes = []
    for email in ("diego@demo.mtprev.example", "gestor@demo.mtprev.example"):
        c = httpx.Client(base_url=args.base, timeout=30, headers={"X-Requested-With": "XMLHttpRequest"})
        r = c.post("/auth/login", json={"email": email, "senha": senha})
        r.raise_for_status()
        c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
        clientes.append(c)
    cid, gestor = clientes
    chave = str(uuid.uuid4())
    dados = {"tipo_aposentadoria": "voluntaria", "email_contato": "diego@demo.mtprev.example",
        "telefone_contato": "65 90000-0000", "orgao_origem": "Secretaria Fictícia",
        "sexo": "masculino", "data_nascimento": "1964-05-10", "data_ingresso_servico_publico": "1995-01-02",
        "tempo_contribuicao_anos": 35, "tempo_servico_publico_anos": 30, "tempo_cargo_anos": 10,
        "categoria_servidor": "geral", "regime_origem": "INSS", "periodo_inicio": "1985-01-01",
        "periodo_fim": "1994-12-31", "funcao_magisterio": False, "servico_referencia": "MTP01",
        "servicos_adicionais": ["MTP02", "MTP03", "MTP04", "MTP05"]}
    textos = {
        "ctc": "Certidão de Tempo de Contribuição (CTC). Destinação: Mato Grosso Previdência MTPrev. Relação das remunerações a partir de julho de 1994.",
        "requerimento_averbacao": "Requerimento para averbação de tempo de contribuição.",
        "termo_consentimento_dados": "Termo de ciência e consentimento de uso de dados pessoais.",
        "vida_funcional": "Vida Funcional emitida pelo órgão de origem.",
        "declaracao_ferias_licenca": "Declaração Negativa de Férias e Licença-Prêmio emitida pelo órgão de origem.",
    }
    arquivos = [("arquivos", (f"{nome}.txt", f"{texto}\nDOCUMENTO FICTÍCIO SEM VALIDADE.\nCaso: {chave}".encode(), "text/plain"))
                for nome, texto in textos.items() if not args.incompleto or nome != "ctc"]
    if args.audio:
        arquivos.append(("arquivos", (args.audio.name, args.audio.read_bytes(), "audio/wav")))
    cursor = gestor.get("/agente/command-center").json()["cursor"]
    inicio = time.perf_counter()
    r = cid.post("/solicitacoes", data={"servico": "MTP01", "descricao": "Diego, servidor fictício: quero análise da aposentadoria, simulação, averbação, conferir documentos e consultar o protocolo deste pedido.",
        "dados": json.dumps(dados)}, files=arquivos, headers={"Idempotency-Key": chave})
    r.raise_for_status()
    sol = r.json()["solicitacao"]
    ident = sol["id"]
    print(json.dumps({"protocolo": sol["protocolo"], "central": f"http://localhost:8080/painel/inteligencia?solicitacao={ident}"}, ensure_ascii=False), flush=True)
    for _ in range(150):
        sol = cid.get(f"/solicitacoes/{ident}").json()
        if sol["situacao"] not in ("RECEBIDA", "EM_PROCESSAMENTO"):
            break
        time.sleep(2)
    stream = gestor.get(f"/agente/command-center/eventos?once=true&after={cursor}&solicitacao_id={ident}").text
    eventos = [json.loads(l[6:]) for l in stream.splitlines() if l.startswith("data: ")]
    snap = gestor.get("/agente/command-center").json()
    jobs = [j for j in snap["workflows"] if j["solicitacao_id"] == ident]
    resposta = cid.get(f"/solicitacoes/{ident}/resposta")
    evidencia = {"coletado_em": datetime.now(UTC).isoformat(), "ambiente": "Docker local, HTTP real; sem mocks",
        "solicitacao_id": ident, "protocolo": sol["protocolo"], "situacao": sol["situacao"],
        "duracao_observada_s": round(time.perf_counter() - inicio, 2), "resposta_antes_aprovacao_http": resposta.status_code,
        "audio_enviado": bool(args.audio), "modo_incompleto": args.incompleto,
        "tipos_eventos": sorted({e["tipo"] for e in eventos}), "eventos": eventos,
        "workflows": [{k: j[k] for k in ("id", "ferramenta", "situacao", "tentativas", "workflows")} for j in jobs]}
    destino = ROOT / "docs/evidencias" / f"ai-execucao-{sol['protocolo']}.json"
    destino.write_text(json.dumps(evidencia, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"estado": sol["situacao"], "resposta_bloqueada": resposta.status_code,
        "n8n_confirmados": sum(bool(j["workflows"]) for j in jobs), "eventos": len(eventos), "evidencia": str(destino)}, ensure_ascii=False))
    for c in clientes:
        c.close()


if __name__ == "__main__":
    main()
