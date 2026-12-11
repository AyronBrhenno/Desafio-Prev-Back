"""Refatoração do catálogo para 5 serviços (MTP01–MTP05).

Remapeia, com rastreabilidade e sem colisões, os códigos de serviço do catálogo oficial
MTP01–MTP10 para o escopo refatorado MTP01–MTP05 especializado em aposentadoria.

Mapeamento (de↔para) — ver docs/08-mapeamento-servicos-mtp01-mtp05.md:
  MTP01 → MTP01  (Aposentadoria, mantido)
  MTP02 → MTP02  (Simulação previdenciária, mantido)
  MTP04 → MTP03  (Averbação)
  MTP09 → MTP04  (Análise documental)
  MTP10 → MTP05  (Consulta de protocolo)
Serviços fora do novo escopo — arquivados como ARQ-* (histórico preservado, marcados indisponíveis):
  MTP03 → ARQ-MTP03 (Pensão por morte)
  MTP05 → ARQ-MTP05 (Certidão de Tempo de Contribuição — vira apoio da Averbação)
  MTP06 → ARQ-MTP06 (Prova de vida)
  MTP07 → ARQ-MTP07 (Censo previdenciário)
  MTP08 → ARQ-MTP08 (Revisão de benefício)

Idempotente e reversível. Não apaga registros operacionais (RF04/RF12): preserva o histórico.

Revision ID: 0003
Revises: 0002
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# de → para (códigos mantidos renumerados)
RENOMEAR = {"MTP04": "MTP03", "MTP09": "MTP04", "MTP10": "MTP05"}
# de → para (serviços fora do escopo, arquivados)
ARQUIVAR = {"MTP03": "ARQ-MTP03", "MTP05": "ARQ-MTP05", "MTP06": "ARQ-MTP06", "MTP07": "ARQ-MTP07", "MTP08": "ARQ-MTP08"}
TODOS = {**RENOMEAR, **ARQUIVAR}


def _case_sql(coluna: str, mapa: dict[str, str]) -> str:
    """Monta um CASE que mapeia cada código; colunas sem unicidade podem ser atualizadas em um só passo."""
    ramos = " ".join(f"WHEN '{de}' THEN '{para}'" for de, para in mapa.items())
    return f"CASE {coluna} {ramos} ELSE {coluna} END"


def _remapear(mapa: dict[str, str]) -> None:
    chaves = ", ".join(f"'{k}'" for k in mapa)
    # 1) Colunas escalares sem restrição de unicidade — CASE em um passo é seguro.
    for tabela, coluna in (("operacional.solicitacoes", "categoria"),
                           ("operacional.solicitacoes", "categoria_sugerida"),
                           ("operacional.mensagens", "servico_codigo")):
        op.execute(f"UPDATE {tabela} SET {coluna} = {_case_sql(coluna, mapa)} WHERE {coluna} IN ({chaves})")
    # 2) Array de serviços relacionados do acervo — mapeia cada elemento (independente, sem colisão).
    ramos = " ".join(f"WHEN '{de}' THEN '{para}'" for de, para in mapa.items())
    op.execute(f"""
        UPDATE acervo.documentos_acervo
        SET servicos_relacionados = (
            SELECT COALESCE(array_agg(CASE elem {ramos} ELSE elem END), ARRAY[]::varchar[])
            FROM unnest(servicos_relacionados) AS elem)
        WHERE servicos_relacionados && ARRAY[{chaves}]::varchar[]
    """)
    # 3) Catálogo (servicos.codigo é UNIQUE) — fase temporária evita violação durante o UPDATE em lote.
    for de in mapa:
        op.execute(f"UPDATE operacional.servicos SET codigo = 'TMP::{de}' WHERE codigo = '{de}'")
    for de, para in mapa.items():
        op.execute(f"UPDATE operacional.servicos SET codigo = '{para}' WHERE codigo = 'TMP::{de}'")


def upgrade() -> None:
    _remapear(TODOS)
    # Serviços fora do escopo passam a indisponíveis (não aparecem como ativos; histórico preservado).
    arquivados = ", ".join(f"'{v}'" for v in ARQUIVAR.values())
    op.execute(f"UPDATE operacional.servicos SET disponibilidade = 'indisponivel' WHERE codigo IN ({arquivados})")


def downgrade() -> None:
    inverso = {para: de for de, para in TODOS.items()}
    _remapear(inverso)
