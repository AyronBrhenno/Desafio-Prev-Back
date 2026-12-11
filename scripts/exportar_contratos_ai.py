"""Exporta os contratos reais Pydantic, sem conectar ao banco ou ler credenciais."""
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app.tools.especializadas import REGISTRO_MTP, EntradaMTP, SaidaMTP  # noqa: E402

for tool in REGISTRO_MTP.listar():
    contrato = {"ferramenta": tool.nome, "descricao": tool.descricao,
        "entrada": EntradaMTP.model_json_schema(), "saida": SaidaMTP.model_json_schema(),
        "autorizacao": "Backend: proprietário do pedido + capacidade assinada de curta duração para o workflow.",
        "efeitos": "Análise preliminar somente. Não aprova, publica nem concede benefícios."}
    (root / "docs/esquemas" / f"{tool.nome.lower()}.schema.json").write_text(
        json.dumps(contrato, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("Cinco contratos MTP exportados.")
