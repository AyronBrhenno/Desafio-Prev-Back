"""Auditoria somente-inserção: trigger bloqueia UPDATE/DELETE/TRUNCATE em auditoria.auditoria.

Revision ID: 0002
Revises: 0001
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION auditoria.bloquear_alteracao() RETURNS trigger AS $$
    BEGIN
      RAISE EXCEPTION 'Registros de auditoria são imutáveis (operação % bloqueada)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
    END; $$ LANGUAGE plpgsql;
    """)
    op.execute("""
    CREATE TRIGGER trg_auditoria_imutavel BEFORE UPDATE OR DELETE ON auditoria.auditoria
    FOR EACH ROW EXECUTE FUNCTION auditoria.bloquear_alteracao();
    """)
    op.execute("""
    CREATE TRIGGER trg_auditoria_sem_truncate BEFORE TRUNCATE ON auditoria.auditoria
    FOR EACH STATEMENT EXECUTE FUNCTION auditoria.bloquear_alteracao();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_auditoria_sem_truncate ON auditoria.auditoria")
    op.execute("DROP TRIGGER IF EXISTS trg_auditoria_imutavel ON auditoria.auditoria")
    op.execute("DROP FUNCTION IF EXISTS auditoria.bloquear_alteracao()")
