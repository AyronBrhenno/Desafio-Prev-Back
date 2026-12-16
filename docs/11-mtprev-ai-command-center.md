# MTPREV.AI — Intelligence Command Center

Implementação acadêmica com dois perfis: **Cidadão** (quantas contas forem necessárias) e **Gestor** (atendimento, acervo, revisão e administração). Nenhum terceiro perfil foi criado para a IA. RF01–RF12 continuam atendidos pelos serviços existentes e pela [matriz de conformidade](10-matriz-conformidade.md).

## Acessar e acompanhar uma execução real

Entre como Gestor em `http://localhost:8080` e abra **Painel → Central de IA · ao vivo** (`/painel/inteligencia`). No detalhe de qualquer pedido, o link **Acompanhar na Central de IA** abre a execução correspondente. A central permite escolher a execução, filtrar uma ferramenta, alternar tema e usar tela cheia.

O mapa liga MTPREV.AI às cinco ferramentas. As conexões animam somente enquanto há uma chamada iniciada sem conclusão, em uma execução em andamento. Pedidos antigos, anteriores à telemetria, permanecem sem eventos inventados. O timer usa início e fim persistidos. A central apresenta protocolo, plano público, fontes/páginas/versões/hash, resultados autorizados, cálculo determinístico, pendências, erros por classe, recuperação, minutas, decisões e métricas.

**A aprovação está em Painel → Aprovações**, abas Solicitações e Relatórios. Também pode ser feita no detalhe do pedido. Confira documentos, dados, cálculo e fontes; revise a minuta e aprove a versão/hash apresentados. Editar uma minuta exige nova aprovação. A IA e o n8n não possuem ferramentas de aprovação. A liberação e a notificação no portal são efetuadas pelo backend após a decisão do Gestor. Não há envio externo de e-mail/SMS nesta implementação.

## Arquitetura e seleção dinâmica

```mermaid
flowchart LR
  C[Cidadão: formulário, documentos e áudio] --> B[Python: protocolo e validação]
  B --> P[MTPREV.AI: plano estruturado]
  P <--> M[(PostgreSQL: memória por usuário e sessão)]
  P --> N[n8n AI Agent]
  N --> T[Cinco tools / sub-workflows]
  T --> V[Backend: escopo, contratos e cálculos]
  V <--> R[(RAG autorizado e versionado)]
  V --> D[Minuta e pendências]
  D --> H[Gestor: revisão humana]
  H --> O[Resposta aprovada e notificação]
  B --> E[(Eventos duráveis)]
  V --> E
  H --> E
  E --> S[SSE autenticado]
  S --> A[React / TypeScript: Command Center]
```

O processamento existente de extração, OCR, normalização, checklist, duplicidades e RAG foi reaproveitado. O planejador usa saída estruturada do modelo, se disponível, com catálogo fechado MTP01–MTP05; regras contextuais explícitas mantêm a operação quando o provedor falha. O serviço principal e os serviços adicionais escolhidos pelo cidadão são preservados. Não existe um Switch fixo como única decisão.

O n8n recebe apenas intenção classificada, identificadores e capacidades de curta duração, sem documentos ou mensagens pessoais brutas no prompt do Agent. O AI Agent tem cinco conexões `ai_tool` para `toolWorkflow`. Cada ferramenta chama um sub-workflow real, que chama o backend. As capacidades não são argumentos livres do modelo: expressões do workflow vinculam os valores emitidos pelo backend. O modelo pode selecionar a ordem das ferramentas autorizadas; não pode ampliar a autorização. O backend confirma a conclusão de cada job. Ferramentas não concluídas podem ser retomadas em Python, conforme configuração; essa recuperação é identificada como Python, sem inventar execução n8n.

No modo sem LLM, o workflow usa `Execute Sub-workflow` com identificador dinâmico sobre o plano validado. Isso é coordenação determinística, e não é apresentado como decisão de um modelo. TchapIA continua como nome do assistente do portal; MTPREV.AI identifica o orquestrador. Conversas gerais não executam silenciosamente um pedido formal: os cinco serviços operam sobre uma solicitação autenticada com protocolo.

## Ferramentas e contratos

| Ferramenta | Responsabilidade | Resultado verificável |
| --- | --- | --- |
| [MTP01](esquemas/mtp01.schema.json) | Orientação e análise do pedido de aposentadoria | Checklist, pendências e fontes versionadas; nenhuma concessão |
| [MTP02](esquemas/mtp02.schema.json) | Simulação | Motor Python existente, requisitos e regras; dados insuficientes viram pendência |
| [MTP03](esquemas/mtp03.schema.json) | Averbação | Campos, CTC/documentos exigidos e fontes; não registra tempo em sistemas oficiais |
| [MTP04](esquemas/mtp04.schema.json) | Análise documental | Confere documentos processados para o serviço de referência |
| [MTP05](esquemas/mtp05.schema.json) | Consulta de protocolo | Consulta no escopo do proprietário; não divulga minuta não aprovada |

Entrada comum: `solicitacao_id`, consulta limitada e protocolo opcional validado. Saída comum: serviço, estado, resumo preliminar, pendências, fontes, cálculo ou protocolo quando aplicável e `revisao_humana_obrigatoria=true`. Campos adicionais são rejeitados. Cada fonte inclui identificador, página quando disponível, número/UUID da versão e hash. Páginas HTML e textos sem paginação exibem **página não informada**, sem número artificial. Os JSON Schemas são exportados de Pydantic por `scripts/exportar_contratos_ai.py`.

## Memória, idempotência, limites e falhas

- Memória em `operacional.memoria_agente`, com chave única usuário/sessão. O backend valida propriedade e validade da conversa. Conversas expiradas e sua memória são excluídas pela retenção; memória de pedidos acompanha o registro operacional.
- `operacional.jobs_workflow` registra entradas, resultados, tentativas e IDs reais do n8n. A chave inclui proprietário, pedido, ferramenta e hash dos dados/documentos/correções/versões do acervo. Repetir um callback concluído devolve o mesmo resultado. Atualizar dados ou fontes invalida o reaproveitamento.
- Bloqueio PostgreSQL por pedido impede processamento concorrente; o job também é bloqueado ao executar. Extrações confirmadas são preservadas após falha. Celery usa confirmação tardia, retomada e tentativas limitadas. Operações administrativas pendentes/falhas são retomadas a cada minuto.
- Padrões: até 25 chamadas totais, 5 ferramentas especializadas, 3 tentativas/job, HTTP de workflow até 120 s, capacidade válida por 10 minutos, execução n8n até 600 s, Agent até 8 iterações e 1.000 tokens de saída/chamada. Modelo Python até 2.500 tokens de saída/chamada. Celery tem limite duro de 900 s e suave de 840 s.
- `AGENTE_MAX_DURACAO_S=600` e `AGENTE_ORCAMENTO_USD=0.25` são verificados antes da geração da minuta. São limites operacionais e de **estimativa conhecida pelo backend**, não garantia de teto de faturamento global. Não há soma confiável do custo do Agent n8n, áudio e embeddings. Defina também limites no provedor para limitar faturamento.

## SSE e métricas

`GET /api/v1/agente/command-center` apresenta snapshot real; `/eventos?after=<id>` faz replay e transmissão SSE. `Last-Event-ID` também é aceito. JWT vai no header, nunca na URL. A permissão do Gestor é revalidada durante a conexão. Eventos têm sequências persistidas e o cliente deduplica/reconecta com cursor. Comentários heartbeat não são eventos do agente. O snapshot renova a cada 8 s; SSE busca eventos a cada 1 s. A janela visual retém até 600 eventos, sem apagar o histórico PostgreSQL.

Taxa de sucesso = chamadas bem-sucedidas / chamadas registradas. Tempo médio = média de duração em milissegundos. Documentos processados/rejeitados vêm do status armazenado. Tokens vêm das métricas retornadas pelo provedor no backend; custos usam preços de referência em `ai/llm.py` e são estimativas. Ausência de métricas aparece como indisponível, nunca como custo zero. O total n8n não é agregado. Disponibilidade PostgreSQL decorre da consulta efetiva; Redis e n8n usam sondas reais com cache de 15 s. Não há percentual de uptime inventado.

## Acervo e monitoramento controlado

No **Acervo**, use **Monitorar fonte** no documento com URL HTTPS oficial do MTPrev. O backend valida o domínio. A Central também oferece cadastro avançado pelo identificador interno. A verificação roda por Celery a cada hora, através do workflow n8n de monitoramento; **Verificar fontes** permite execução imediata. São verificadas até 10 fontes por execução, priorizando as mais antigas. Limite de download: 15 MB, sem seguir redirecionamentos. HTML é convertido em texto, ignorando scripts/styles. Falhas são registradas, sem substituir a versão por conteúdo ilegível.

Uma alteração cria versão pendente, jamais autoriza a si mesma. O Gestor revisa o conteúdo no acervo, autoriza e só depois solicita indexação. Dados pessoais/instruções suspeitas provocam bloqueio/filtragem. Se o site oficial redirecionar, o Gestor deve cadastrar a URL HTTPS final verificada; o monitor não atravessa redirecionamentos automaticamente. Nenhuma fonte é monitorada até seu cadastro explícito.

## Segurança e auditoria

Camadas: detecção de instruções maliciosas na entrada, documentos e RAG; delimitação de dados não confiáveis; exclusão de chunks suspeitos; mascaramento; saída estruturada; catálogo fechado; validação de propriedade por ferramenta; capacidade assinada com usuário/sessão/job/tool/expiração; segredo compartilhado de integração; permissões e estados decididos no backend; aprovação humana com versão/hash. Essas defesas reduzem ataques conhecidos e não são uma alegação de imunidade.

O stream não inclui raciocínio privado, prompts internos, capacidades, credenciais ou valores pessoais extraídos. A trilha de domínio existente mantém encadeamento de hashes e operações de leitura/alteração; a telemetria acrescenta observabilidade operacional e é persistida separadamente para acompanhar transações em andamento. Não se confunde telemetria com uma cadeia criptográfica independente. Resultados detalhados de documentos permanecem nas rotas protegidas do pedido.

## PEAS

| Componente | Especificação |
| --- | --- |
| Desempenho | Zero publicação sem revisão; isolamento entre usuários; fontes rastreáveis; êxito/falhas, latência, retomadas, tokens medidos e custos conhecidos |
| Ambiente | Portal acadêmico, dois perfis, documentos não confiáveis, acervo autorizado/versionado, PostgreSQL/pgvector, Redis/Celery, Python, n8n e provedor opcional |
| Atuadores | Cinco ferramentas especializadas, ferramentas técnicas existentes, geração de minuta, pendências, encaminhamento à revisão e notificação de resposta aprovada |
| Sensores | Mensagens e áudio transcrito, anexos processados, estado do pedido, memória isolada, resultados de ferramentas, fontes e falhas reais |

## Infraestrutura e workflows

Na raiz do backend, `docker compose up --build -d` aplica as migrações. Na primeira execução, crie a conta do proprietário no [n8n local](http://localhost:5678/setup), preencha `OPENAI_API_KEY` no `.env` e execute `docker compose up -d --force-recreate n8n` para importar e publicar os **21 workflows** de [`n8n/workflows/ai`](../n8n/workflows/ai). O bootstrap é idempotente e usa hash dos arquivos. Ele importa a credencial OpenAI por um arquivo temporário restrito que é removido ao fim.

| Workflow | Função |
| --- | --- |
| `mtprevAiOrquestrador` | AI Agent com cinco tools e alternativa determinística explícita |
| `mtprevAiChatResposta` | Autenticar o webhook do chat e encaminhar o serviço ao especialista |
| `mtprevAiChatMtp01` a `mtprevAiChatMtp05` | Responder sobre aposentadoria, simulação previdenciária, averbação, análise documental e orientação para consulta de protocolo |
| `mtprevAiChatGeral` | Responder sobre temas sem código MTP, com as fontes selecionadas pela API |
| `mtprevAiMtp01` a `mtprevAiMtp05` | Executar ferramentas operacionais para o orquestrador de solicitações |
| `mtprevAiInvestimentos` | Responder sobre o ranking bancário público |
| `mtprevAiOpRagIndexar` | Indexar apenas versão autorizada |
| `mtprevAiOpMonitorar` | Verificar fontes oficiais cadastradas |
| `mtprevAiOpRevisao` | Verificar decisão humana; não aprovar |
| `mtprevAiOpNotificar` | Notificar somente resposta já aprovada |
| `mtprevAiOpRetomar` | Acionar retomada de tarefas com falha |
| `mtprevAiOpRelatorio` | Gerar minuta gerencial, sujeita à revisão |
| `mtprevAiOpAuditar` | Verificar integridade da trilha |

O gestor do chat usa o código MTP identificado no backend para escolher um único sub-workflow. Cada
especialista recebe a pergunta tratada e os trechos numerados do acervo. O n8n devolve o código do
especialista e a resposta com as citações para validação na API. Consultas sobre o estado de um
protocolo específico passam pela API com autenticação e verificação de acesso à solicitação.

Para ativar, configure `.env`: `N8N_SECRET` forte, `AI_WORKFLOWS_N8N=true`, `AI_N8N_USE_MODEL=true` e a chave/provedor OpenAI já utilizados no projeto. `scripts/configurar_ai.py` preserva valores existentes e configura esse ambiente local. `AI_FALLBACK_LOCAL=true` habilita recuperação explicitamente identificada. Sem modelo, use `AI_N8N_USE_MODEL=false`; sem n8n, `AI_WORKFLOWS_N8N=false`. O n8n está fixado em 3.5.6, versão validada nesta entrega. A interface n8n local deve ter seu proprietário configurado; é uma ferramenta de infraestrutura, não um terceiro perfil de negócio do portal.

Veja [roteiro e evidências](12-roteiro-banca-ai.md). Referências de integração: [Execute Sub-workflow](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.executeworkflow/) e [Sub-workflow Trigger](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.executeworkflowtrigger/).
