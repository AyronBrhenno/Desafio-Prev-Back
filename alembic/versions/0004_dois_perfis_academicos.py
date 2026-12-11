"""Dois perfis acadêmicos: Cidadão e Gestor (painel).

Preserva usuários, protocolos e auditoria. Contas internas antigas tornam-se gestores;
contas sem perfil tornam-se cidadãos. Em vínculos múltiplos, prevalece o acesso interno.
O downgrade remove as restrições, mas mantém as contas internas como gestores.

Revision ID: 0004
Revises: 0003
"""

import uuid

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

PERMISSOES = (
    "solicitacao:criar", "solicitacao:ler_propria", "solicitacao:ler_atribuida", "solicitacao:ler_todas",
    "solicitacao:complementar", "solicitacao:atribuir", "solicitacao:reprocessar", "dados:corrigir",
    "minuta:editar", "minuta:ler", "revisao_individual:decidir", "chat:usar", "dashboard:ver",
    "relatorio:solicitar", "relatorio:ler", "relatorio:revisar", "usuario:gerenciar", "servico:configurar",
    "acervo:gerenciar", "acervo:ler", "ia:administrar", "auditoria:ler", "processamento:monitorar",
    "parametros:configurar",
)
PERMISSOES_CIDADAO = {"solicitacao:criar", "solicitacao:ler_propria", "solicitacao:complementar", "chat:usar"}


def upgrade() -> None:
    conn = op.get_bind()
    for codigo, nome in (("CIDADAO", "Cidadão (servidor, aposentado, pensionista, dependente ou responsável legal)"),
                         ("GESTOR", "Gestor (painel)")):
        conn.execute(sa.text("""
            INSERT INTO operacional.perfis (id, codigo, nome) VALUES (:id, :codigo, :nome)
            ON CONFLICT (codigo) DO UPDATE SET nome = EXCLUDED.nome
        """), {"id": uuid.uuid4(), "codigo": codigo, "nome": nome})
    # Insere o vínculo consolidado antes de remover os anteriores, sem apagar contas.
    conn.execute(sa.text("""
        INSERT INTO operacional.usuario_perfis (usuario_id, perfil_id)
        SELECT u.id, destino.id FROM operacional.usuarios u
        JOIN operacional.perfis destino ON destino.codigo = CASE WHEN EXISTS (
            SELECT 1 FROM operacional.usuario_perfis up
            JOIN operacional.perfis p ON p.id = up.perfil_id
            WHERE up.usuario_id = u.id AND p.codigo IN ('GESTOR', 'ANALISTA', 'REVISOR', 'ADMINISTRADOR')
        ) THEN 'GESTOR' ELSE 'CIDADAO' END
        ON CONFLICT (usuario_id, perfil_id) DO NOTHING
    """))
    conn.execute(sa.text("""
        DELETE FROM operacional.usuario_perfis up USING operacional.perfis p
        WHERE up.perfil_id = p.id AND (p.codigo NOT IN ('CIDADAO', 'GESTOR') OR (
            p.codigo = 'CIDADAO' AND EXISTS (
                SELECT 1 FROM operacional.usuario_perfis outro
                JOIN operacional.perfis g ON g.id = outro.perfil_id
                WHERE outro.usuario_id = up.usuario_id AND g.codigo = 'GESTOR'
            )
        ))
    """))
    conn.execute(sa.text("DELETE FROM operacional.perfis WHERE codigo NOT IN ('CIDADAO', 'GESTOR')"))
    # A própria migração atualiza as permissões; não depende de executar o seed depois.
    conn.execute(sa.text("DELETE FROM operacional.perfil_permissoes"))
    for codigo in PERMISSOES:
        conn.execute(sa.text("""
            INSERT INTO operacional.permissoes (id, codigo, descricao) VALUES (:id, :codigo, :descricao)
            ON CONFLICT (codigo) DO NOTHING
        """), {"id": uuid.uuid4(), "codigo": codigo, "descricao": codigo})
        conn.execute(sa.text("""
            INSERT INTO operacional.perfil_permissoes (perfil_id, permissao_id)
            SELECT p.id, perm.id FROM operacional.perfis p CROSS JOIN operacional.permissoes perm
            WHERE perm.codigo = :codigo AND (p.codigo = 'GESTOR' OR :cidadao)
        """), {"codigo": codigo, "cidadao": codigo in PERMISSOES_CIDADAO})
    conn.execute(sa.text("DELETE FROM operacional.parametros_aplicacao WHERE chave = 'revisao.segregacao_funcoes'"))
    op.create_unique_constraint("uq_usuario_perfis_usuario_id", "usuario_perfis", ["usuario_id"], schema="operacional")
    op.create_check_constraint("perfil_academico", "perfis", "codigo IN ('CIDADAO', 'GESTOR')", schema="operacional")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_perfis_perfil_academico"), "perfis", schema="operacional", type_="check")
    op.drop_constraint("uq_usuario_perfis_usuario_id", "usuario_perfis", schema="operacional", type_="unique")
