"""Reserva a criação de solicitações ao perfil Cidadão."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DELETE FROM operacional.perfil_permissoes pp
        USING operacional.perfis p, operacional.permissoes perm
        WHERE pp.perfil_id = p.id AND p.codigo = 'GESTOR'
          AND pp.permissao_id = perm.id AND perm.codigo = 'solicitacao:criar'
    """)


def downgrade() -> None:
    op.execute("""
        INSERT INTO operacional.perfil_permissoes (perfil_id, permissao_id)
        SELECT p.id, perm.id FROM operacional.perfis p CROSS JOIN operacional.permissoes perm
        WHERE p.codigo = 'GESTOR' AND perm.codigo = 'solicitacao:criar'
        ON CONFLICT DO NOTHING
    """)
