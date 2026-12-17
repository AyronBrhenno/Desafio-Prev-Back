$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (!(Test-Path -LiteralPath '.env')) {
        $db = (docker exec mtprev-digital-db-1 printenv POSTGRES_DB | Out-String).Trim()
        if ($LASTEXITCODE -ne 0 -or $db -notmatch '^[a-zA-Z0-9_]+$') { throw 'Inicie o PostgreSQL do TchapIA primeiro.' }
        $envLines = foreach ($name in @('SUPERSET_SECRET_KEY','SUPERSET_DB_PASSWORD','SUPERSET_ADMIN_PASSWORD','MTPREV_BI_PASSWORD')) {
            $bytes = [System.Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
            "$name=$([Convert]::ToHexString($bytes).ToLowerInvariant())"
        }
        $envLines += "MTPREV_BI_DATABASE=$db"
        [IO.File]::WriteAllLines((Join-Path $PSScriptRoot '.env'), $envLines, [Text.UTF8Encoding]::new($false))
    }

    $biPassword = (Get-Content -LiteralPath '.env' | Where-Object { $_ -like 'MTPREV_BI_PASSWORD=*' }) -replace '^MTPREV_BI_PASSWORD=', ''
    if ($biPassword -notmatch '^[0-9a-f]{64}$') { throw 'Credencial analítica inválida no .env local.' }
    $grants = @'
\getenv bi_password MTPREV_BI_PASSWORD
SELECT 'CREATE ROLE tchapia_bi LOGIN' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tchapia_bi') \gexec
SELECT format('ALTER ROLE tchapia_bi PASSWORD %L', :'bi_password') \gexec
ALTER ROLE tchapia_bi SET default_transaction_read_only = on;
ALTER ROLE tchapia_bi SET statement_timeout = '30s';
GRANT USAGE ON SCHEMA bi_tchapia TO tchapia_bi;
GRANT SELECT ON bi_tchapia.chat_diario, bi_tchapia.fontes_diarias, bi_tchapia.workflows_diarios,
    bi_tchapia.erros_workflow_diarios, bi_tchapia.pedidos_diarios, bi_tchapia.pendencias_diarias,
    bi_tchapia.referencia_diaria, bi_tchapia.referencia_casos, bi_tchapia.tempo_custo_diarios,
    bi_tchapia.falhas_chat_diarias, bi_tchapia.acervo_atual, bi_tchapia.jornada_diaria TO tchapia_bi;
'@
    $install = (Get-Content -Raw -LiteralPath 'visoes.sql') + [char]10 + $grants
    $install | docker exec -i -e "MTPREV_BI_PASSWORD=$biPassword" mtprev-digital-db-1 sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
    if ($LASTEXITCODE -ne 0) { throw 'A instalação das visões analíticas falhou.' }

    docker compose up -d --build --wait --wait-timeout 240
    if ($LASTEXITCODE -ne 0) { throw 'O Superset não concluiu a inicialização.' }
    docker compose exec -T superset python /opt/tchapia/publicar.py
    if ($LASTEXITCODE -ne 0) { throw 'A publicação do painel falhou.' }
} finally {
    Pop-Location
}
