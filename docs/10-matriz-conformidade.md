# 10. Matriz de conformidade

Rastreabilidade entre os requisitos do enunciado e a implementação: onde cada item está no
código, como é testado e qual evidência comprova. Complementa a
[matriz de testes](06-matriz-de-testes.md), que detalha os testes por requisito.

**Legenda:** ✅ Atendido · ⚠️ Atendido com ressalva (ver [limitações](07-relatorio-tecnico.md#3-limitações)).

## Requisitos funcionais

| Req. | Descrição | Situação | Onde está (código) | Evidência |
| --- | --- | --- | --- | --- |
| **RF01** | Recepção da solicitação com protocolo único | ✅ | [`services/solicitacoes.py`](../app/services/solicitacoes.py), [`api/v1/solicitacoes.py`](../app/api/v1/solicitacoes.py) | `test_api`, `test_resiliencia`; [`exemplos/01`](exemplos/01-dicionario-resposta.json) |
| **RF02** | Entrada em múltiplos formatos (PDF, DOCX, XLSX, CSV, imagem, áudio) | ✅ | [`processors/extracao.py`](../app/processors/extracao.py), [`ai/transcricao.py`](../app/ai/transcricao.py) | `test_processadores`, `test_api` |
| **RF03** | Extração, normalização e validação dos dados | ✅ | [`processors/`](../app/processors/) (`extracao`, `normalizacao`, `validacao`) | `test_processadores` |
| **RF04** | Persistência, retomada após falha e auditoria imutável | ✅ | [`services/processamento.py`](../app/services/processamento.py), [`services/auditoria.py`](../app/services/auditoria.py), Celery + Redis | `test_resiliencia`; [`exemplos/16–17`](exemplos/16-auditoria-trilha-da-solicitacao.json) |
| **RF05** | RAG com fundamentação, vigência, autorização e proteção de PII | ✅ | [`rag/`](../app/rag/) (`chunking`, `indexador`, `recuperacao`, `geracao`) + pgvector | `test_rag` (11), `test_admin`; [`exemplos/00`](exemplos/00-importacao-acervo.json) |
| **RF06** | Chatbot (TchapIA) com fontes, isolamento, anti-injeção, memória de perfil e condução progressiva | ✅ | [`chat/conversas.py`](../app/chat/conversas.py), [`chat/perfil.py`](../app/chat/perfil.py) | `test_api`, `test_conducao_chat`; [`exemplos/10`](exemplos/10-chat-tchapia.json) |
| **RF07** | Dashboard gerencial (5 gráficos + 5 tabelas + indicadores) | ✅ | [`services/dashboard.py`](../app/services/dashboard.py), [`pages/painel-gestao.tsx`](../../frontend/src/pages/painel-gestao.tsx) | `test_api`; [`exemplos/11–13`](exemplos/11-dashboard-indicadores.json) |
| **RF08** | Minuta do relatório gerencial com snapshot congelado | ✅ | [`services/relatorios.py`](../app/services/relatorios.py) | `test_api`, `test_guardrails_llm`; [`exemplos/14`](exemplos/14-minuta-relatorio-gerencial.json) |
| **RF09** | Revisão humana do relatório pelo Gestor, com nova aprovação após edição | ✅ | [`services/relatorios.py`](../app/services/relatorios.py), [`api/v1/relatorios.py`](../app/api/v1/relatorios.py) | `test_api`, `test_admin`; [`exemplos/15`](exemplos/15-decisoes-relatorio-gerencial.json) |
| **RF10** | Dicionário de resposta e entrega só após aprovação da mesma versão | ✅ | [`domain/dicionario.py`](../app/domain/dicionario.py), [`services/revisao_individual.py`](../app/services/revisao_individual.py) | `test_dominio` (7), `test_api`; [`exemplos/02–08`](exemplos/02-decisao-aprovacao-individual.json) |
| **RF11** | Agente com ferramentas por contrato e especificação PEAS | ✅ | [`agents/orquestrador.py`](../app/agents/orquestrador.py), [`tools/`](../app/tools/) (`ferramentas`, `registry`) | `test_resiliencia`, `test_admin`; [`exemplos/20`](exemplos/20-agente-especificacao-peas.json) |
| **RF12** | Auditoria das execuções e tratamento de falhas do LLM | ✅ | [`services/auditoria.py`](../app/services/auditoria.py), [`ai/llm.py`](../app/ai/llm.py) | `test_resiliencia`, `test_guardrails_llm`; [`exemplos/18–19`](exemplos/18-agente-monitoramento.json) |

## Regras de negócio

| Item | Descrição | Situação | Onde está | Evidência |
| --- | --- | --- | --- | --- |
| Simulação previdenciária | Regra geral, pontos, pedágio de 100% e professores; determinística; não concede direito | ⚠️ | [`rules/aposentadoria.py`](../app/rules/aposentadoria.py) | `test_regras` (8); [`exemplos/09`](exemplos/09-simulacao-previdenciaria.json) |

> **Ressalva:** policiais, atividade especial, pessoa com deficiência e cálculo de proventos
> não estão implementados — ver [limitações](07-relatorio-tecnico.md#3-limitações).

## Requisitos não funcionais

| Item | Descrição | Situação | Onde está | Evidência |
| --- | --- | --- | --- | --- |
| Segurança | Argon2id, JWT curto + refresh rotativo, dois perfis (Cidadão e Gestor), isolamento dos cidadãos, limite de tentativas, mascaramento de PII | ✅ | [`services/autenticacao.py`](../app/services/autenticacao.py), [`core/`](../app/core/) | `test_seguranca`, `test_api`, `test_admin`, `test_perfis` |
| Acessibilidade e operação | Preferências de acessibilidade, VLibras, health check, OpenAPI | ✅ | [`frontend/src/`](../../frontend/src/), [`main.py`](../app/main.py) | `test_admin`, `test_api` |
| Qualidade | 214 testes backend, 31 frontend, ruff, mypy | ✅ | `backend/tests/`, `frontend/` | [`evidencias/testes-mtprev-ai-backend.txt`](evidencias/testes-mtprev-ai-backend.txt), [`frontend`](evidencias/testes-mtprev-ai-frontend.txt) |

## Entregáveis do enunciado

| Entregável | Situação | Onde está |
| --- | --- | --- |
| Ficha de contexto e regras de negócio | ✅ | [`docs/01`](01-ficha-de-contexto.md) |
| Arquitetura | ✅ | [`docs/02`](02-arquitetura.md) |
| Especificação PEAS do agente | ✅ | [`docs/03`](03-agente-tchapia.md), [`exemplos/20`](exemplos/20-agente-especificacao-peas.json) |
| Contrato de dados (dicionário + JSON Schema) | ✅ | [`docs/04`](04-contrato-de-dados.md) |
| Acervo e indexação (inventário) | ✅ | [`docs/05`](05-acervo-e-indexacao.md), [`inventario_acervo.csv`](inventario_acervo.csv) |
| Matriz de testes e evidências | ✅ | [`docs/06`](06-matriz-de-testes.md), [`evidencias/`](evidencias/) |
| Relatório técnico (limitações, custos, riscos) | ✅ | [`docs/07`](07-relatorio-tecnico.md) |
| Mapeamento dos serviços MTP01–MTP05 | ✅ | [`docs/08`](08-mapeamento-servicos-mtp01-mtp05.md) |
| Código, testes e exemplos reais | ✅ | `backend/`, `frontend/`, [`exemplos/`](exemplos/) |

## Funcionalidades complementares (além do mínimo)

| Item | Situação | Onde está |
| --- | --- | --- |
| MTPREV.AI e n8n (13 workflows novos) | ✅ | [`docs/11`](11-mtprev-ai-command-center.md), [`n8n/workflows/ai`](../n8n/workflows/ai/), contratos Pydantic e testes independentes |
| Central de IA ao vivo, memória e supervisão | ✅ | [`docs/11`](11-mtprev-ai-command-center.md), [`roteiro e evidências`](12-roteiro-banca-ai.md), SSE autenticado, PostgreSQL e validação Python |
| Robô de solidez bancária | ✅ | [`services/robo_bancos.py`](../app/services/robo_bancos.py), `test_robo_bancos` (4) |
| Painel de gestão atuarial | ✅ | [`frontend/src/pages/gestao-atuarial.tsx`](../../frontend/src/pages/gestao-atuarial.tsx) |

---

**Observações de escopo:**

- O projeto é um **protótipo acadêmico não oficial** (FIC_DEV), sem vínculo com a Mato Grosso
  Previdência, usando apenas dados públicos e dados fictícios de demonstração.
- O catálogo foi reduzido de 10 para **5 serviços (MTP01–MTP05)** para dar profundidade com
  rastreabilidade — ver o [mapeamento](08-mapeamento-servicos-mtp01-mtp05.md).
- A integração nova usa `AI_WORKFLOWS_N8N`; `AI_N8N_USE_MODEL` ativa o AI Agent. Para execução Python, desative ambos e `N8N_HABILITADO`; a alternativa é identificada explicitamente.
