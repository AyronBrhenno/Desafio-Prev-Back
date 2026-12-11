"""Habilita a integração local, sem imprimir nem versionar credenciais."""
from pathlib import Path
import re
import secrets

from dotenv import dotenv_values

raiz = Path(__file__).resolve().parents[1]
arquivo = raiz / ".env"
if not arquivo.exists():
    arquivo.write_text((raiz / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
config = dotenv_values(arquivo)
texto = arquivo.read_text(encoding="utf-8")
valores = {"AI_WORKFLOWS_N8N": "true", "AI_FALLBACK_LOCAL": "true",
    "AI_N8N_USE_MODEL": "true" if config.get("OPENAI_API_KEY") and config.get("LLM_PROVEDOR") == "openai" else "false"}
if not config.get("N8N_SECRET"):
    valores["N8N_SECRET"] = secrets.token_urlsafe(48)
for chave, valor in valores.items():
    if re.search(rf"(?m)^{chave}=.*$", texto):
        texto = re.sub(rf"(?m)^{chave}=.*$", f"{chave}={valor}", texto)
    else:
        texto += f"\n{chave}={valor}\n"
arquivo.write_text(texto, encoding="utf-8")
print("MTPREV.AI configurado. Credenciais preservadas no .env local.")
