# Integração com n8n — automações de atendimento

**Os seis fluxos de atendimento desta página são os exemplos anteriores. Os workflows MTPREV.AI em `n8n/workflows/ai` são instalados pelo bootstrap Docker. Veja [docs/11](11-mtprev-ai-command-center.md) e [roteiro da banca](12-roteiro-banca-ai.md).**

O n8n orquestra automações em torno do MTPrev Digital. A integração é **bidirecional** e desacoplada:

- **Saída (backend → n8n):** o backend emite eventos de domínio para *webhooks* do n8n, em thread
  separada (*best-effort*; falhas só são logadas e nunca derrubam a requisição). Os payloads carregam
  **apenas identificadores de negócio** (protocolo, serviço, situação) — **nunca dados pessoais**.
- **Entrada (n8n → backend):** workflows agendados (*cron*) chamam rotas `/api/v1/integracoes/n8n/*`,
  autenticadas pelo **segredo compartilhado** no header `X-MTPrev-Secret` (comparação em tempo constante).

Quando `N8N_HABILITADO=false` ou sem `N8N_WEBHOOK_BASE`, a emissão é *no-op* e o sistema segue normal.

## Configuração

No `backend/.env`:

```
N8N_HABILITADO=true
N8N_SECRET=<segredo aleatório forte>
```

No `docker-compose.yml` (já definido): `N8N_WEBHOOK_BASE=http://n8n:5678/webhook` (rede interna).
O serviço `n8n` recebe `MTPREV_API_BASE=http://api:8000/api/v1` e `MTPREV_SECRET` (do `.env`),
usados pelos workflows via `{{ $env.MTPREV_API_BASE }}` e `{{ $env.MTPREV_SECRET }}` — o segredo **não**
fica no JSON versionado.

## Agente do Robô de Investimento

A aba **Banco Central — Robô de Investimento** envia perguntas à rota autenticada
`POST /api/v1/investimentos/perguntas` com `{"pergunta":"Como a nota é calculada?"}`.
A API encaminha a pergunta e o último ranking salvo ao webhook `mtprev-investimentos-perguntas`.
O nó AI Agent pode consultar o ranking por meio da ferramenta `consultar_ranking` e devolve
`{"resposta":"..."}`. O workflow usa a credencial `MTPREV.AI OpenAI` instalada pelo bootstrap.

No Docker Compose, preencha `N8N_SECRET` e `OPENAI_API_KEY` no `.env`. Na raiz do backend, atualize os
serviços e aguarde os testes de saúde antes de enviar uma pergunta pela aba.

```bash
docker compose up -d --force-recreate --wait n8n
docker compose up -d --build --wait api
```

Se o n8n solicitar o cadastro do proprietário, conclua-o no editor local e execute
`docker compose up -d --force-recreate --wait n8n` para repetir a importação e a publicação.
O agente usa `LLM_MODELO` e as configurações existentes do webhook. `N8N_HABILITADO` controla a emissão
de eventos e `CHAT_N8N_HABILITADO` controla o TchapIA.

## Os 6 workflows (`n8n/workflows/`)

| # | Arquivo | Gatilho | O que faz |
|---|---------|---------|-----------|
| 1 | `01-nova-solicitacao.json` | Webhook `solicitacao-criada` | Prepara a confirmação de registro do protocolo ao cidadão. |
| 2 | `02-mudanca-situacao.json` | Webhook `solicitacao-situacao` | Em situações relevantes (RESPONDIDA, AGUARDANDO_COMPLEMENTACAO), prepara a notificação ao cidadão. |
| 3 | `03-encaminhamento-humano.json` | Webhook `chat-encaminhamento` | Abre alerta/tarefa para a equipe quando o TchapIA encaminha a conversa a um humano. |
| 4 | `04-lembrete-pendencias.json` | Cron diário | `GET /integracoes/n8n/pendencias-vencidas?dias=3` e desdobra um item por protocolo. |
| 5 | `05-relatorio-gerencial.json` | Cron semanal | `GET /integracoes/n8n/relatorio-resumo` e prepara o envio aos gestores. |
| 6 | `06-sincronizacao-acervo.json` | Cron diário | `POST /integracoes/n8n/sincronizar-acervo` enfileira a verificação real das fontes cadastradas. Não autoriza ou indexa novas versões automaticamente. |

Os nós finais são `Set`/`SplitOut` (pontos de extensão): basta plugar um nó de e-mail, Slack, Telegram
etc. conforme o canal desejado. Os workflows sobem **inativos** (`active: false`) — ative no editor.

## Eventos emitidos pelo backend

| Evento (path do webhook) | Origem | Payload |
|--------------------------|--------|---------|
| `solicitacao-criada` | `registrar_historico` (evento `registro`) | `protocolo`, `servico`, `situacao`, `evento` |
| `solicitacao-situacao` | `registrar_historico` (demais transições) | `protocolo`, `servico`, `situacao`, `evento` |
| `chat-encaminhamento` | `conversas.processar_mensagem` | `conversa_id`, `servico`, `intencao` |

## Rotas de callback (entrada)

Todas exigem `X-MTPrev-Secret: <N8N_SECRET>`.

- `GET /api/v1/integracoes/n8n/pendencias-vencidas?dias=N` → protocolos com pendências abertas há ≥ N dias.
- `GET /api/v1/integracoes/n8n/relatorio-resumo` → indicadores do dashboard.
- `POST /api/v1/integracoes/n8n/sincronizar-acervo` → enfileira uma tarefa real de monitoramento das fontes cadastradas e retorna o identificador da tarefa. O worker executa a verificação; versões alteradas aguardam autorização humana e uma indexação posterior explícita. A aceitação da tarefa não significa que uma fonte foi atualizada ou indexada.

## Subir e importar

```bash
cd backend
docker compose up -d n8n
# Importar os workflows versionados para dentro do n8n:
docker compose exec n8n n8n import:workflow --separate --input=/workflows
```

Editor do n8n: http://localhost:5678 (primeiro acesso cria o usuário owner local).
Ative os workflows desejados e, nos de webhook, confirme a URL de produção
(`http://n8n:5678/webhook/<path>` na rede interna — já é a base usada pelo backend).
