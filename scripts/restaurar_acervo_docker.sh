#!/bin/sh
set -eu

cd /pacote
if ! sha256sum -c SHA256SUMS; then
    echo 'Confira os arquivos do pacote com git lfs pull antes de subir o acervo.' >&2
    exit 1
fi

temporario=$(mktemp -d)
trap 'rm -f -- "$temporario"/*.sql; rmdir -- "$temporario"' EXIT

# As migrações já criaram as tabelas e suas chaves. Carregue os pais primeiro.
for tabela in documentos_acervo versoes_documentos chunks_documentos embeddings; do
    pg_restore --data-only --no-owner --no-acl --schema=acervo --table="$tabela" \
        --file="$temporario/$tabela.sql" mtprev-acervo.dump
done

cat > "$temporario/restaurar.sql" <<'SQL'
LOCK TABLE acervo.documentos_acervo, acervo.versoes_documentos,
    acervo.chunks_documentos, acervo.embeddings IN ACCESS EXCLUSIVE MODE;

SELECT EXISTS (SELECT FROM acervo.documentos_acervo)
    OR EXISTS (SELECT FROM acervo.versoes_documentos)
    OR EXISTS (SELECT FROM acervo.chunks_documentos)
    OR EXISTS (SELECT FROM acervo.embeddings) AS acervo_preenchido \gset

\if :acervo_preenchido
    \echo 'Acervo já preenchido. Mantendo os dados existentes.'
\else
    \ir documentos_acervo.sql
    \ir versoes_documentos.sql
    \ir chunks_documentos.sql
    \ir embeddings.sql
    \echo 'Backup do acervo autorizado restaurado.'
\endif

DO $verificar$
BEGIN
    IF NOT EXISTS (
        SELECT FROM acervo.embeddings
        WHERE modelo = 'local:multilingual-e5-base-int8-v1:768' AND dimensao = 768
    ) THEN
        RAISE EXCEPTION 'Acervo sem vetores multilingual-e5-base-int8-v1. Gere os vetores com scripts.reindexar_embeddings.';
    END IF;
END
$verificar$;
SQL

psql -X --no-password --set=ON_ERROR_STOP=1 --single-transaction --file="$temporario/restaurar.sql"
