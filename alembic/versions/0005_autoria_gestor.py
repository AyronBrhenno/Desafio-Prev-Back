"""Admite autoria do gestor nas novas minutas, preservando versões e hashes históricos."""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_minutas_individuais_autoria_minuta"), "minutas_individuais", schema="operacional", type_="check")
    op.create_check_constraint("autoria_minuta", "minutas_individuais",
                               "autoria IN ('agente','gestor','analista','revisor')", schema="operacional")


def downgrade() -> None:
    # Não reescreve autoria, dicionários ou hashes de versões já registradas.
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM operacional.minutas_individuais WHERE autoria = 'gestor'")):
        raise RuntimeError("Há versões de autoria do gestor. Preserve a migração para manter o histórico legível.")
    op.drop_constraint(op.f("ck_minutas_individuais_autoria_minuta"), "minutas_individuais", schema="operacional", type_="check")
    op.create_check_constraint("autoria_minuta", "minutas_individuais",
                               "autoria IN ('agente','analista','revisor')", schema="operacional")
