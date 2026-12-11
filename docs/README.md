# Documentação do Projeto Final — MTPrev Digital

Índice dos entregáveis pedidos na seção 11 do enunciado (FIC_DEV, *Programador de Sistemas com IA*, Projeto Final v1.0).

| Entregável (seção 11) | Onde está |
| --- | --- |
| Código-fonte e configurações sem segredos | [`backend/`](../), [`frontend/`](../../frontend/), [Compose da API](../docker-compose.yml), [Compose do portal](../../frontend/docker-compose.yml), [`.env.example`](../.env.example) (o `.env` real fica fora do git) |
| README com instalação e execução | [`README.md`](../../README.md) |
| Dependências | [`backend/pyproject.toml`](../pyproject.toml), [`frontend/package.json`](../../frontend/package.json), [`requirements.txt`](../requirements.txt) (scripts de coleta) |
| Ficha do contexto e regras de negócio | [01-ficha-de-contexto.md](01-ficha-de-contexto.md) |
| Dados fictícios e gabaritos | Usuários e solicitações de demonstração em [`backend/scripts/seed.py`](../scripts/seed.py); gabarito de cenários na [matriz de testes](06-matriz-de-testes.md#cenários-de-demonstração-manual-gabarito); saídas esperadas em [`exemplos/`](exemplos/) |
| Esquemas de dados | [04-contrato-de-dados.md](04-contrato-de-dados.md), [`esquemas/`](esquemas/) (JSON Schema), catálogo [`data/catalogo/servicos.json`](../data/catalogo/servicos.json), migrações em [`backend/alembic/versions/`](../alembic/versions/) |
| Acervo e instruções de indexação | [05-acervo-e-indexacao.md](05-acervo-e-indexacao.md), [inventario_acervo.csv](inventario_acervo.csv) |
| Documentação da arquitetura | [02-arquitetura.md](02-arquitetura.md) |
| Documentação do agente (PEAS) | [03-agente-tchapia.md](03-agente-tchapia.md) |
| Matriz de testes e evidências | [06-matriz-de-testes.md](06-matriz-de-testes.md), [`evidencias/`](evidencias/) |
| Exemplos de dashboard, minutas, decisões e respostas | [`exemplos/`](exemplos/) (descrição em [exemplos/README.md](exemplos/README.md)) |
| Logs | [`exemplos/16`–`19`](exemplos/) (trilha de auditoria, integridade, monitoramento e execução do agente) |
| Relatório técnico com limitações, custos e riscos | [07-relatorio-tecnico.md](07-relatorio-tecnico.md) |
| Mapeamento dos serviços MTP01–MTP05 | [08-mapeamento-servicos-mtp01-mtp05.md](08-mapeamento-servicos-mtp01-mtp05.md) |
| Integração n8n (automações, extra) | [09-integracao-n8n.md](09-integracao-n8n.md), [`n8n/workflows/`](../n8n/workflows/) |
| Matriz de conformidade (RF01–RF12 × evidências) | [10-matriz-conformidade.md](10-matriz-conformidade.md) |

## Requisitos funcionais → onde estão implementados

| Requisito | Implementação principal |
| --- | --- |
| RF01 Recepção | [`api/v1/solicitacoes.py`](../app/api/v1/solicitacoes.py), [`services/solicitacoes.py`](../app/services/solicitacoes.py), página do cidadão [`cidadao.tsx`](../../frontend/src/pages/cidadao.tsx) |
| RF02 / RF03 Formatos, extração e validação | [`processors/`](../app/processors/), [`ai/transcricao.py`](../app/ai/transcricao.py), [`services/processamento.py`](../app/services/processamento.py) |
| RF04 Persistência | [`models/`](../app/models/), [`alembic/`](../alembic/) |
| RF05 RAG | [`rag/`](../app/rag/), [`scripts/importar_acervo.py`](../scripts/importar_acervo.py) |
| RF06 Chatbot | [`chat/conversas.py`](../app/chat/conversas.py), [`PreviaWidget.tsx`](../../frontend/src/components/PreviaWidget.tsx) |
| RF07 Dashboard | [`services/dashboard.py`](../app/services/dashboard.py), [`painel-gestao.tsx`](../../frontend/src/pages/painel-gestao.tsx) |
| RF08 / RF09 Relatório e revisão | [`services/relatorios.py`](../app/services/relatorios.py) |
| RF10 Dicionário e entrega | [`domain/dicionario.py`](../app/domain/dicionario.py), [`services/revisao_individual.py`](../app/services/revisao_individual.py), [`atendimento-gestor.tsx`](../../frontend/src/pages/atendimento-gestor.tsx) |
| RF11 Agente | [`agents/orquestrador.py`](../app/agents/orquestrador.py), [`tools/`](../app/tools/) |
| RF12 Auditoria e falhas | [`services/auditoria.py`](../app/services/auditoria.py), [`tools/registry.py`](../app/tools/registry.py), [`workers/`](../app/workers/) |

- [MTPREV.AI e Intelligence Command Center](11-mtprev-ai-command-center.md) — PEAS, contratos, SSE, segurança, memória e 13 workflows.
- [Roteiro da banca](12-roteiro-banca-ai.md) — sete cenários, reprodução e evidências reais.
- [Consulta do Banco Central](13-recuperacao-consulta-bcb.md) — canal oficial do portal IF.data, recuperação da API e horário de Cuiabá.
