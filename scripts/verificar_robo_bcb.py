"""Atualiza o robô pela API real e registra o resultado, sem substituir dados por fixtures."""
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dotenv import dotenv_values

root = Path(__file__).resolve().parents[1]
env = dotenv_values(root / ".env")
with httpx.Client(base_url="http://127.0.0.1:8000/api/v1", timeout=30,
                  headers={"X-Requested-With": "XMLHttpRequest"}) as c:
    r = c.post("/auth/login", json={"email": "gestor@demo.mtprev.example",
        "senha": env.get("SEED_SENHA_DEMO") or "Demo@MTPrev2026"})
    r.raise_for_status()
    c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
    inicio = time.perf_counter()
    r = c.post("/investimentos/bancos/atualizar")
    r.raise_for_status()
    print("Consulta real ao BCB iniciada.", flush=True)
    for _ in range(110):
        time.sleep(3)
        r = c.get("/investimentos/bancos")
        r.raise_for_status()
        d = r.json()
        if not d["execucao"]["executando"]:
            break
    ranking = d.get("ranking") or {}
    resultado = {"verificado_em": datetime.now(UTC).isoformat(), "api": "HTTP real no Docker local",
        "execucao": d["execucao"], "duracao_observada_s": round(time.perf_counter() - inicio, 2),
        "data_base": ranking.get("data_base"), "bancos": ranking.get("total_bancos"),
        "origem": ranking.get("origem"), "canal_coleta": ranking.get("canal_coleta"),
        "ranking_gerado_em": ranking.get("gerado_em"), "fontes": ranking.get("fontes")}
    (root / "docs/evidencias/bcb-consulta-real.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(resultado, ensure_ascii=False), flush=True)
    if d["execucao"]["erro"] or d["execucao"]["executando"]:
        raise SystemExit(1)
