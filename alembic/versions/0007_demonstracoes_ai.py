"""Cenários reais, isolados e idempotentes para apresentação acadêmica."""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("demonstracoes_ai",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("gestor_id", sa.UUID(), sa.ForeignKey("operacional.usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("usuario_ficticio_id", sa.UUID()), sa.Column("solicitacao_id", sa.UUID()),
        sa.Column("cenario", sa.Integer(), nullable=False), sa.Column("chave", sa.String(80), nullable=False),
        sa.Column("estado", sa.String(30), nullable=False), sa.Column("tentativas", sa.Integer(), nullable=False),
        sa.Column("falha_induzida", sa.Boolean(), nullable=False), sa.Column("resultado", pg.JSONB(), nullable=False),
        sa.Column("criado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("gestor_id", "chave", name="uq_demo_gestor_chave"), schema="operacional")


def downgrade():
    op.drop_table("demonstracoes_ai", schema="operacional")
