"""Memória contextual, eventos duráveis e execução idempotente de workflows MTPREV.AI."""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("memoria_agente", sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("usuario_id", sa.UUID(), sa.ForeignKey("operacional.usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sessao_id", sa.UUID(), nullable=False), sa.Column("contexto", pg.JSONB(), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("usuario_id", "sessao_id", name="uq_memoria_usuario_sessao"), schema="operacional")
    op.create_table("eventos_agente", sa.Column("seq", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("execucao_id", sa.UUID()), sa.Column("solicitacao_id", sa.UUID()), sa.Column("tipo", sa.String(80), nullable=False),
        sa.Column("dados", pg.JSONB(), nullable=False),
        sa.Column("ocorrido_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), schema="auditoria")
    for campo in ("execucao_id", "solicitacao_id", "tipo"):
        op.create_index(f"ix_auditoria_eventos_agente_{campo}", "eventos_agente", [campo], schema="auditoria")
    op.create_table("jobs_workflow", sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("chave", sa.String(160), unique=True, nullable=False), sa.Column("ferramenta", sa.String(30), nullable=False),
        sa.Column("usuario_id", sa.UUID(), nullable=False), sa.Column("sessao_id", sa.UUID(), nullable=False),
        sa.Column("solicitacao_id", sa.UUID()), sa.Column("execucao_id", sa.UUID()),
        sa.Column("situacao", sa.String(20), nullable=False), sa.Column("entrada", pg.JSONB(), nullable=False),
        sa.Column("resultado", pg.JSONB()), sa.Column("workflows", pg.JSONB()), sa.Column("tentativas", sa.Integer(), nullable=False),
        sa.Column("erro", sa.String(200)), sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), schema="operacional")
    op.create_table("monitor_institucional", sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("documento_id", sa.UUID(), sa.ForeignKey("acervo.documentos_acervo.id", ondelete="CASCADE"), unique=True, nullable=False),
        sa.Column("estado", sa.String(30), nullable=False), sa.Column("hash_conteudo", sa.String(64)),
        sa.Column("verificado_em", sa.DateTime(timezone=True)), sa.Column("erro", sa.String(200)), schema="operacional")


def downgrade():
    for schema, nome in (("operacional", "monitor_institucional"), ("operacional", "jobs_workflow"),
                         ("auditoria", "eventos_agente"), ("operacional", "memoria_agente")):
        op.drop_table(nome, schema=schema)
