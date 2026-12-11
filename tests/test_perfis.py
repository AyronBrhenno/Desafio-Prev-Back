"""Migração dos perfis legados e isolamento do cadastro público."""

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


def test_migracao_consolida_perfis_preservando_contas(db):
    caminho = Path(__file__).resolve().parents[1] / "alembic/versions/0004_dois_perfis_academicos.py"
    spec = importlib.util.spec_from_file_location("migracao_perfis", caminho)
    migracao = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migracao)
    with Operations.context(MigrationContext.configure(db.connection())):
        migracao.downgrade()
        cid, gestor = db.execute(text("SELECT id FROM operacional.perfis ORDER BY codigo")).scalars().all()
        legados = {}
        for codigo in ("ANALISTA", "REVISOR", "ADMINISTRADOR"):
            ident = uuid.uuid4()
            db.execute(text("INSERT INTO operacional.perfis (id, codigo, nome) VALUES (:id, :codigo, :codigo)"),
                       {"id": ident, "codigo": codigo})
            legados[codigo] = ident
        casos = [("CIDADAO", [cid]), ("GESTOR", [legados["ANALISTA"]]),
                 ("GESTOR", [legados["REVISOR"]]), ("GESTOR", [legados["ADMINISTRADOR"]]),
                 ("GESTOR", [cid, gestor, legados["REVISOR"]]), ("CIDADAO", [])]
        usuarios = []
        for esperado, perfis in casos:
            uid = uuid.uuid4()
            db.execute(text("""INSERT INTO operacional.usuarios (id, nome, email, senha_hash)
                VALUES (:id, 'Teste migração', :email, 'hash-ficticio')"""),
                       {"id": uid, "email": f"{uid}@demo.mtprev.example"})
            for pid in perfis:
                db.execute(text("INSERT INTO operacional.usuario_perfis (usuario_id, perfil_id) VALUES (:uid, :pid)"),
                           {"uid": uid, "pid": pid})
            usuarios.append((uid, esperado))
        migracao.upgrade()
    assert set(db.execute(text("SELECT codigo FROM operacional.perfis")).scalars()) == {"CIDADAO", "GESTOR"}
    for uid, esperado in usuarios:
        assert db.execute(text("""SELECT p.codigo FROM operacional.usuario_perfis up
            JOIN operacional.perfis p ON p.id = up.perfil_id WHERE up.usuario_id = :uid"""),
                          {"uid": uid}).scalars().all() == [esperado]
    # Restrições também são impostas pelo banco, mesmo fora da API.
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("INSERT INTO operacional.perfis (id, codigo, nome) VALUES (:id, 'REVISOR', 'Legado')"),
                   {"id": uuid.uuid4()})
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(text("INSERT INTO operacional.usuario_perfis (usuario_id, perfil_id) VALUES (:uid, :pid)"),
                   {"uid": usuarios[0][0], "pid": gestor})


def test_cadastro_publico_nao_permite_elevar_perfil(client, como):
    email = f"cadastro-{uuid.uuid4()}@demo.mtprev.example"
    dados = {"nome": "Novo cidadão fictício", "email": email, "senha": "Cadastro12345",
             "aceite_privacidade": True, "perfis": ["GESTOR"]}
    r = client.post("/api/v1/auth/cadastro", json=dados, headers={"X-Requested-With": "XMLHttpRequest"})
    assert r.status_code == 201 and r.json()["perfis"] == ["CIDADAO"]
    assert como("diego").post("/admin/usuarios", json=dados).status_code == 403
