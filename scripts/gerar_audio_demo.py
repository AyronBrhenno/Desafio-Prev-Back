"""Gera áudio sintético de demonstração usando a chave OpenAI já configurada.

Opcional: também é possível gravar a própria voz pelo portal e dispensar este script.
Não enviar nomes/dados reais. Modelo configurável via --modelo.
"""
import argparse
from pathlib import Path

from dotenv import dotenv_values
from openai import OpenAI

root = Path(__file__).resolve().parents[1]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--modelo", default="gpt-4o-mini-tts")
args = p.parse_args()
env = dotenv_values(root / ".env")
destino = root / "docs/demonstracao/diego-fala-sintetica.wav"
destino.parent.mkdir(parents=True, exist_ok=True)
client = OpenAI(api_key=env.get("OPENAI_API_KEY"), timeout=90, max_retries=1)
with client.audio.speech.with_streaming_response.create(model=args.modelo, voice="alloy", response_format="wav",
    input="Sou Diego, servidor público fictício. Quero analisar minha aposentadoria, simular o tempo de contribuição e verificar a averbação do período do INSS. Anexei os documentos e quero acompanhar meu protocolo. Esta é uma fala sintética para demonstração acadêmica.") as r:
    r.stream_to_file(destino)
print(f"Áudio SINTÉTICO criado: {destino.name} ({destino.stat().st_size} bytes)")
