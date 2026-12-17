BEGIN;
CREATE SCHEMA IF NOT EXISTS bi_tchapia;

CREATE OR REPLACE VIEW bi_tchapia.chat_diario AS
WITH eventos AS (
    SELECT (ocorrido_em AT TIME ZONE 'America/Cuiaba')::date AS dia,
           coalesce(detalhes->>'servico', 'GERAL') AS servico,
           CASE WHEN acao = 'chat.mensagem_publica' THEN 'Público' ELSE 'Autenticado' END AS canal,
           recurso_id, etapa IN ('orientacao','orientacao_sensivel','sem_evidencia') AS orientacao,
           CASE WHEN jsonb_typeof(detalhes->'fontes') = 'array' THEN jsonb_array_length(detalhes->'fontes') > 0 ELSE false END AS com_fonte
    FROM auditoria.auditoria
    WHERE acao IN ('chat.mensagem','chat.mensagem_publica') AND resultado = 'sucesso'
)
SELECT dia, servico, canal, count(*) AS interacoes,
       count(DISTINCT recurso_id) FILTER (WHERE canal = 'Autenticado') AS conversas_autenticadas_no_dia,
       count(*) FILTER (WHERE orientacao) AS orientacoes,
       count(*) FILTER (WHERE orientacao AND com_fonte) AS orientacoes_com_fonte,
       count(*) FILTER (WHERE orientacao AND NOT com_fonte) AS orientacoes_sem_fonte,
       round(100.0 * count(*) FILTER (WHERE orientacao AND com_fonte) / nullif(count(*) FILTER (WHERE orientacao), 0), 1) AS cobertura_percentual
FROM eventos GROUP BY dia, servico, canal;

CREATE OR REPLACE VIEW bi_tchapia.fontes_diarias AS
SELECT (a.ocorrido_em AT TIME ZONE 'America/Cuiaba')::date AS dia,
       coalesce(a.detalhes->>'servico', 'GERAL') AS servico, d.titulo AS fonte, d.url,
       count(DISTINCT a.seq) AS respostas_que_citaram
FROM auditoria.auditoria a
CROSS JOIN LATERAL jsonb_array_elements_text(CASE WHEN jsonb_typeof(a.detalhes->'fontes') = 'array' THEN a.detalhes->'fontes' ELSE '[]'::jsonb END) f(identificador)
JOIN acervo.documentos_acervo d ON d.identificador = f.identificador
WHERE a.acao IN ('chat.mensagem','chat.mensagem_publica') AND a.resultado = 'sucesso'
  AND d.status_autorizacao = 'autorizado' AND NOT d.contem_dados_pessoais
GROUP BY dia, servico, d.titulo, d.url;

CREATE OR REPLACE VIEW bi_tchapia.workflows_diarios AS
WITH recuperados AS (
    SELECT DISTINCT dados->>'job_id' AS job_id FROM auditoria.eventos_agente
    WHERE tipo = 'RECOVERY_ATTEMPT' AND dados->>'modo' = 'python'
), jobs AS (
    SELECT (j.criado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, j.ferramenta AS servico,
           j.situacao, j.tentativas, coalesce(jsonb_path_exists(j.workflows, '$[*].execucao_n8n ? (@ != null)'), false) AS pelo_n8n,
           r.job_id IS NOT NULL AS recuperado, extract(epoch FROM (j.atualizado_em - j.criado_em)) AS duracao_s
    FROM operacional.jobs_workflow j LEFT JOIN recuperados r ON r.job_id = j.id::text
    WHERE j.ferramenta IN ('MTP01','MTP02','MTP03','MTP04','MTP05')
)
SELECT dia, servico, count(*) AS jobs,
       count(*) FILTER (WHERE situacao = 'concluida') AS concluidos,
       count(*) FILTER (WHERE situacao = 'concluida' AND pelo_n8n) AS concluidos_n8n,
       count(*) FILTER (WHERE situacao = 'concluida' AND pelo_n8n AND tentativas = 1 AND NOT recuperado) AS n8n_primeira_tentativa,
       count(*) FILTER (WHERE recuperado) AS recuperados_python,
       count(*) FILTER (WHERE situacao = 'falha') AS jobs_com_falha,
       round((percentile_cont(0.50) WITHIN GROUP (ORDER BY duracao_s) FILTER (WHERE situacao = 'concluida'))::numeric, 2) AS mediana_s,
       round((percentile_cont(0.90) WITHIN GROUP (ORDER BY duracao_s) FILTER (WHERE situacao = 'concluida'))::numeric, 2) AS p90_s
FROM jobs GROUP BY dia, servico;

CREATE OR REPLACE VIEW bi_tchapia.erros_workflow_diarios AS
SELECT (ocorrido_em AT TIME ZONE 'America/Cuiaba')::date AS dia,
       CASE WHEN dados->>'ferramenta' IN ('MTP01','MTP02','MTP03','MTP04','MTP05') THEN dados->>'ferramenta' ELSE 'ORQUESTRADOR' END AS servico,
       CASE WHEN dados->>'erro' ~ '^[A-Za-z_][A-Za-z0-9_]{0,79}$' THEN dados->>'erro' ELSE 'Sem classe registrada' END AS classe_erro,
       count(*) AS falhas
FROM auditoria.eventos_agente WHERE tipo = 'WORKFLOW_FAILED' GROUP BY dia, servico, classe_erro;

CREATE OR REPLACE VIEW bi_tchapia.pedidos_diarios AS
WITH primeira_revisao AS (
    SELECT m.solicitacao_id, min(r.criado_em) AS em
    FROM operacional.revisoes_individuais r JOIN operacional.minutas_individuais m ON m.id = r.minuta_id
    GROUP BY m.solicitacao_id
)
SELECT (p.criado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, p.categoria AS servico, p.situacao,
       count(*) AS pedidos, count(r.em) AS revisados,
       count(*) FILTER (WHERE p.situacao = 'AGUARDANDO_REVISAO') AS aguardando_revisao,
       round((percentile_cont(0.50) WITHIN GROUP (ORDER BY extract(epoch FROM (r.em - p.criado_em)) / 3600))::numeric, 2) AS mediana_ate_revisao_h,
       round((percentile_cont(0.90) WITHIN GROUP (ORDER BY extract(epoch FROM (r.em - p.criado_em)) / 3600))::numeric, 2) AS p90_ate_revisao_h
FROM operacional.solicitacoes p LEFT JOIN primeira_revisao r ON r.solicitacao_id = p.id
GROUP BY dia, servico, p.situacao;

CREATE OR REPLACE VIEW bi_tchapia.pendencias_diarias AS
SELECT (p.criado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, s.categoria AS servico,
       p.tipo, p.situacao, count(*) AS pendencias
FROM operacional.pendencias p JOIN operacional.solicitacoes s ON s.id = p.solicitacao_id
GROUP BY dia, servico, p.tipo, p.situacao;

CREATE TABLE IF NOT EXISTS bi_tchapia.testes_referencia (
    rodada text NOT NULL,
    caso text NOT NULL,
    executado_em timestamptz NOT NULL DEFAULT now(),
    servico text NOT NULL CHECK (servico IN ('MTP01','MTP02','MTP03','MTP04','MTP05','GERAL')),
    fonte_esperada_ok boolean NOT NULL,
    resposta_validada boolean,
    PRIMARY KEY (rodada, caso)
);

CREATE OR REPLACE VIEW bi_tchapia.referencia_diaria AS
SELECT (executado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, servico, rodada,
       count(*) AS casos, count(*) FILTER (WHERE fonte_esperada_ok) AS com_fonte_esperada,
       count(resposta_validada) AS revisados, count(*) FILTER (WHERE resposta_validada) AS respostas_validadas
FROM bi_tchapia.testes_referencia GROUP BY dia, servico, rodada;

CREATE OR REPLACE VIEW bi_tchapia.tempo_custo_diarios AS
WITH medicoes AS (
    SELECT a.ocorrido_em, coalesce(a.detalhes->>'servico', 'GERAL') AS servico, 'Chat' AS origem,
           e->>'etapa' AS etapa, e->>'modelo' AS modelo, (e->>'duracao_ms')::numeric AS duracao_ms,
           (e->>'tokens_entrada')::bigint AS tokens_entrada, (e->>'tokens_saida')::bigint AS tokens_saida,
           (e->>'custo_estimado_usd')::numeric AS custo_estimado_usd
    FROM auditoria.auditoria a
    CROSS JOIN LATERAL jsonb_array_elements(coalesce(a.detalhes->'metricas'->'etapas', '[]'::jsonb)) e
    WHERE a.acao IN ('chat.mensagem', 'chat.mensagem_publica')
    UNION ALL
    SELECT a.ocorrido_em, coalesce(a.detalhes->>'servico', 'GERAL'), 'Chat', 'turno_total', NULL,
           (a.detalhes->'metricas'->>'duracao_turno_ms')::numeric, NULL, NULL, NULL
    FROM auditoria.auditoria a WHERE a.acao IN ('chat.mensagem','chat.mensagem_publica')
      AND a.detalhes->'metricas'->>'duracao_turno_ms' IS NOT NULL
    UNION ALL
    SELECT e.ocorrido_em, coalesce(s.categoria, 'GERAL'), 'Pipeline',
           CASE e.tipo WHEN 'INTENT_CLASSIFIED' THEN 'planejamento_pipeline' WHEN 'ORQUESTRACAO_N8N_MEDIDA' THEN 'orquestracao_n8n'
                       ELSE e.dados->>'ferramenta' END,
           e.dados->>'modelo', (e.dados->>'duracao_ms')::numeric,
           (e.dados->>'tokens_entrada')::bigint, (e.dados->>'tokens_saida')::bigint,
           CASE WHEN e.dados->>'modelo' IS NOT NULL THEN (e.dados->>'custo_estimado_usd')::numeric END
    FROM auditoria.eventos_agente e LEFT JOIN operacional.solicitacoes s ON s.id = e.solicitacao_id
    WHERE e.tipo IN ('INTENT_CLASSIFIED','ORQUESTRACAO_N8N_MEDIDA','TOOL_COMPLETED')
      AND e.solicitacao_id IS NOT NULL AND e.dados->>'duracao_ms' IS NOT NULL
    UNION ALL
    SELECT e.iniciado_em, coalesce(s.categoria,'GERAL'), 'Pipeline','pipeline_total',NULL,e.duracao_ms,NULL,NULL,NULL
    FROM auditoria.execucoes_agente e LEFT JOIN operacional.solicitacoes s ON s.id = e.solicitacao_id
    WHERE e.solicitacao_id IS NOT NULL AND e.duracao_ms IS NOT NULL
)
SELECT (ocorrido_em AT TIME ZONE 'America/Cuiaba')::date AS dia, servico, origem, etapa, modelo,
       count(*) AS medicoes, count(tokens_entrada) FILTER (WHERE tokens_saida IS NOT NULL) AS chamadas_com_tokens,
       count(custo_estimado_usd) AS chamadas_com_custo,
       sum(tokens_entrada) AS tokens_entrada, sum(tokens_saida) AS tokens_saida,
       sum(tokens_entrada + tokens_saida) AS tokens_totais, sum(custo_estimado_usd) AS custo_estimado_usd,
       round((percentile_cont(.50) WITHIN GROUP (ORDER BY duracao_ms))::numeric, 2) AS mediana_ms,
       round((percentile_cont(.90) WITHIN GROUP (ORDER BY duracao_ms))::numeric, 2) AS p90_ms
FROM medicoes GROUP BY dia, servico, origem, etapa, modelo;

CREATE OR REPLACE VIEW bi_tchapia.falhas_chat_diarias AS
SELECT (ocorrido_em AT TIME ZONE 'America/Cuiaba')::date AS dia, coalesce(detalhes->>'servico','GERAL') AS servico,
       coalesce(detalhes->'metricas'->>'motivo_fontes', 'sem_diagnostico_historico') AS motivo,
       count(*) AS ocorrencias,
       count(*) FILTER (WHERE coalesce(detalhes->'fontes', '[]'::jsonb) = '[]'::jsonb) AS sem_fontes
FROM auditoria.auditoria WHERE acao IN ('chat.mensagem','chat.mensagem_publica')
  AND (etapa = 'sem_evidencia' OR detalhes->'metricas'->>'motivo_fontes' IS NOT NULL)
GROUP BY dia, servico, motivo;

CREATE OR REPLACE VIEW bi_tchapia.acervo_atual AS
SELECT (now() AT TIME ZONE 'America/Cuiaba')::date AS dia, coalesce(s.servico, 'GERAL') AS servico,
       d.titulo AS fonte, d.url, d.situacao_vigencia, coalesce(m.estado,'nao_monitorado') AS estado_monitoramento,
       m.verificado_em AS ultima_verificacao, v.indexada_em AS ultima_indexacao,
       extract(day FROM now() - v.indexada_em)::int AS dias_desde_indexacao,
       coalesce(v.status_indexacao, 'sem_versao') AS estado_indexacao
FROM acervo.documentos_acervo d
LEFT JOIN LATERAL unnest(d.servicos_relacionados) s(servico) ON true
LEFT JOIN acervo.versoes_documentos v ON v.documento_id=d.id AND v.atual
LEFT JOIN operacional.monitor_institucional m ON m.documento_id=d.id
WHERE d.ativo AND d.status_autorizacao = 'autorizado' AND NOT d.contem_dados_pessoais;

CREATE OR REPLACE VIEW bi_tchapia.jornada_diaria AS
WITH eventos AS (
    SELECT ocorrido_em, detalhes->'jornada'->>'id' AS jornada, detalhes->'jornada'->>'servico' AS servico,
           detalhes->'jornada'->>'etapa' AS etapa,
           detalhes->'jornada'->>'completo' = 'true' AS completo
    FROM auditoria.auditoria WHERE acao IN ('chat.mensagem','chat.mensagem_publica','chat.formulario_enviado')
      AND detalhes->'jornada'->>'id' IS NOT NULL
), jornadas AS (
    SELECT jornada, servico, (min(ocorrido_em) AT TIME ZONE 'America/Cuiaba')::date AS dia,
           bool_or(etapa = 'preenchendo') AS iniciado, bool_or(completo) AS campos_completos,
           bool_or(etapa = 'aberto_portal') AS aberto, bool_or(etapa = 'enviado') AS enviado,
           bool_or(etapa = 'cancelado') AS cancelado
    FROM eventos GROUP BY jornada, servico
)
SELECT dia, servico, count(*) FILTER (WHERE iniciado) AS iniciados,
       count(*) FILTER (WHERE iniciado AND campos_completos) AS campos_completos,
       count(*) FILTER (WHERE iniciado AND aberto) AS abertos_no_portal,
       count(*) FILTER (WHERE iniciado AND aberto AND enviado) AS enviados,
       count(*) FILTER (WHERE iniciado AND cancelado) AS cancelados
FROM jornadas WHERE iniciado GROUP BY dia, servico;

CREATE OR REPLACE VIEW bi_tchapia.referencia_casos AS
SELECT (executado_em AT TIME ZONE 'America/Cuiaba')::date AS dia, servico, rodada, caso,
       fonte_esperada_ok, resposta_validada
FROM bi_tchapia.testes_referencia;
COMMIT;
