# 3. Agente inteligente — MTPREV.AI e TchapIA (RF11 e RF12)

A evolução contextual, cinco ferramentas especializadas, contratos, memória, n8n AI Agent e Central em tempo real estão em [docs/11](11-mtprev-ai-command-center.md). As ferramentas técnicas abaixo foram preservadas.

A plataforma reaproveita o registro técnico de ferramentas e acrescenta um registro separado com as cinco ferramentas de domínio. Os papéis abaixo são limites internos de execução, não perfis adicionais de usuários:

| Agente | Arquivo | Papel no registro | Gatilho |
| --- | --- | --- | --- |
| **MTPREV.AI** | [`agents/orquestrador.py`](../app/agents/orquestrador.py) | `orquestrador` | Nova solicitação, complementação, reprocessamento ou retomada |
| **TchapIA (chat)** | [`chat/conversas.py`](../app/chat/conversas.py) | `chat` | Mensagem do cidadão (texto ou áudio), com ou sem login |
| Fluxo gerencial | [`services/relatorios.py`](../app/services/relatorios.py) | `gerencial` | Pedido de relatório feito pelo gestor (sob demanda) |

A especificação atual também é servida pela API em `GET /api/v1/agente/especificacao`. O arquivo
[`exemplos/20-agente-especificacao-peas.json`](exemplos/20-agente-especificacao-peas.json) registra uma versão histórica; a evolução e as evidências atuais estão em [docs/11](11-mtprev-ai-command-center.md) e [docs/12](12-roteiro-banca-ai.md).

## Quadro PEAS

| Dimensão | Especificação |
| --- | --- |
| **P — Medida de desempenho** | Fundamentação e cobertura de evidências (`taxa_evidencia_insuficiente`), ausência de publicação sem revisão, rastreabilidade, latência média/p95 por execução e média por ferramenta, taxa de sucesso/falhas. Precisão da classificação é uma meta de avaliação, sem percentual de acurácia publicado nesta entrega |
| **E — Ambiente** | Portal do Cidadão, solicitações e anexos, acervo institucional do MTPrev, banco PostgreSQL e Gestor responsável por todas as operações internas. É parcialmente observável (o conteúdo dos anexos só é conhecido após a extração), estocástico (OCR, transcrição e LLM) e sequencial |
| **A — Atuadores** | As cinco ferramentas MTP01–MTP05 e as 14 ferramentas técnicas da tabela abaixo. Somente funções autorizadas do backend executam consultas, extrações, cálculos e alterações de estado; o modelo não recebe SQL livre ou execução de comandos |
| **S — Sensores** | Mensagens do cidadão, arquivos enviados, registros e estados no banco e as saídas validadas das ferramentas |

## Ciclo de decisão

O pré-processamento técnico abaixo permanece determinístico. O planejamento contextual e o AI Agent n8n
selecionam ferramentas especializadas MTP01–MTP05 conforme a demanda; a alternativa sem LLM é explícita.
Transições de estado, cálculos, permissões e liberação de respostas ficam a cargo do código.

```text
classificar_solicitacao
→ extrair_documento / transcrever_audio   (um por anexo ainda não processado)
→ validar_dados → verificar_duplicidade → identificar_pendencias
→ consultar_regras → buscar_acervo
→ planejamento contextual MTP01–MTP05    (uma ou várias ferramentas autorizadas)
→ sub-workflows n8n e validação Python  (simulação somente com dados suficientes)
→ gerar_minuta_individual
→ encaminhar_revisao                     (destino: "revisao" ou "complementacao", decidido por código)
```

## Ferramentas (contratos)

Cada ferramenta tem modelo Pydantic de **entrada** e de **saída**, papéis autorizados, timeout, novas tentativas e
registro auditável. As ferramentas especializadas estão em [`tools/especializadas.py`](../app/tools/especializadas.py) e seus contratos em [`docs/esquemas/`](esquemas/mtp01.schema.json). As ferramentas técnicas preservadas estão em [`tools/ferramentas.py`](../app/tools/ferramentas.py).

| # | Ferramenta | O que faz | Papéis |
| --- | --- | --- | --- |
| 1 | `classificar_solicitacao` | Classifica o texto em um serviço MTP01–MTP05 (palavras-chave do catálogo) | orquestrador, chat |
| 2 | `extrair_documento` | Extrai texto, tabelas e campos (PDF, OCR, DOCX, JSON, CSV, XLSX) | orquestrador |
| 3 | `transcrever_audio` | Transcreve anexo de áudio | orquestrador |
| 4 | `validar_dados` | Valida campos e regras de conteúdo e persiste as verificações | orquestrador |
| 5 | `verificar_duplicidade` | Detecta arquivos repetidos e pedidos abertos do mesmo serviço | orquestrador |
| 6 | `identificar_pendencias` | Reconcilia pendências documentais e de dados (idempotente) | orquestrador |
| 7 | `buscar_acervo` | RAG híbrido somente sobre trechos autorizados e vigentes | orquestrador, chat, gerencial |
| 8 | `consultar_protocolo` | Situação de protocolo **do próprio usuário autenticado** | chat |
| 9 | `consultar_regras` | Documentos exigidos, campos, regras e fontes de um serviço | orquestrador, chat |
| 10 | `simular_previdencia` | Motor determinístico de simulação (Cartilha fev/2026) | orquestrador, chat |
| 11 | `calcular_indicadores` | Indicadores do dashboard por SQL | gerencial |
| 12 | `gerar_minuta_individual` | Monta o dicionário RF10 e a minuta | orquestrador |
| 13 | `gerar_minuta_gerencial` | Redige a minuta gerencial a partir de um snapshot congelado | gerencial |
| 14 | `encaminhar_revisao` | Envia para revisão humana ou complementação. **Não aprova** | orquestrador |

**Testes independentes das ferramentas:** `test_ferramentas_registradas_e_contratos`, `test_registro_proibe_ferramenta_de_aprovacao`,
`test_papeis_limite_e_retentativas` e `test_execucoes_de_ferramentas_auditadas` ([`tests/test_resiliencia.py`](../tests/test_resiliencia.py)).
As cinco ferramentas especializadas também têm testes parametrizados e de integração em [`tests/test_inteligencia.py`](../tests/test_inteligencia.py).

## Limites de autonomia

1. Não aprova, reprova nem publica respostas: essa ferramenta não existe no registro, e um teste garante isso.
2. Só leva a solicitação para `AGUARDANDO_REVISAO`, `AGUARDANDO_COMPLEMENTACAO` ou `ERRO_PROCESSAMENTO`.
3. Não executa SQL arbitrário; acessa dados apenas por ferramentas com parâmetros validados.
4. Consultas a protocolos respeitam o escopo do usuário autenticado. No chat sem login, protocolos não são consultados.
5. Papel errado usando uma ferramenta resulta em `FerramentaNaoPermitida`. Por exemplo, o chat não pode chamar `gerar_minuta_individual`.

## Limites de execução e tratamento de falhas (RF12)

| Parâmetro | Padrão | Variável |
| --- | --- | --- |
| Chamadas lógicas de ferramentas por execução | 25; tentativas de uma mesma chamada são registradas separadamente | `AGENTE_MAX_CHAMADAS` |
| Timeout por ferramenta | 120 s | `AGENTE_TIMEOUT_FERRAMENTA_S` |
| Tentativas em falha transitória (rede, provedor, banco) | Até 3; com padrão de 0,5 s e 1 s entre tentativas | `AGENTE_MAX_TENTATIVAS`, `AGENTE_BACKOFF_BASE_S` |
| Tempo nominal do agente / limite duro do worker | 600 s / 900 s | `AGENTE_MAX_DURACAO_S` / configuração Celery |
| Orçamento estimado conhecido pelo backend | US$ 0,25, verificado antes da geração; não é teto global de faturamento | `AGENTE_ORCAMENTO_USD` |
| Retomada de tarefas pendentes ou travadas há mais de 15 min | a cada 60 s (Celery beat) | — |

**Retomada segura, sem duplicação:**

- O estado `EM_PROCESSAMENTO` é gravado antes de o plano começar, e cada documento extraído é gravado logo em seguida. Numa nova tentativa, as etapas concluídas são reaproveitadas.
- A minuta é idempotente pelo hash das entradas, então uma retomada não cria nova versão.
- Um bloqueio de sessão PostgreSQL por pedido permanece durante commits/chamadas externas, e bloqueios de linha protegem as alterações transacionais. Isso impede que dois workers processem o mesmo pedido ao mesmo tempo.
- O cabeçalho `Idempotency-Key` na criação impede protocolos duplicados quando o cidadão reenvia o formulário.
- Em falha, a solicitação vai para `ERRO_PROCESSAMENTO`, o cidadão vê uma mensagem neutra e o erro fica registrado em `execucoes_agente` e na auditoria.
- Se o LLM falhar, o sistema volta ao **modo extrativo**: responde com trechos literais do acervo, sem geração.

## Auditoria registrada

| Item exigido no RF12 | Onde fica |
| --- | --- |
| Protocolo, etapas executadas | `auditoria.execucoes_agente` (`protocolo`, `plano`, `situacao`) e `historico_solicitacoes` |
| Ferramentas acionadas, tempos, erros | `auditoria.execucoes_ferramentas` (entrada e saída resumidas, duração, tentativa, erro) |
| Fontes | `execucoes_agente.fontes` e `fontes` do dicionário de resposta |
| Modelo e versão de prompt | `execucoes_agente.modelo`, `versao_prompt` (`previa-prompts-v1.0`), também gravados no dicionário |
| Tokens e custo estimado | `tokens_entrada`, `tokens_saida`, `custo_estimado_usd` conhecidos pelo backend. Consumo do Agent n8n, transcrição e embeddings não são agregados nesse total |
| Decisões humanas | `revisoes_individuais` e `revisoes_relatorios` (revisor, data, justificativa, versão e hash) e evento em `auditoria.auditoria` |
| Integridade | Tabela somente inserção, com cadeia de hashes verificável (`GET /auditoria/integridade`) |

Registros históricos: [`exemplos/19-agente-execucao-detalhada.json`](exemplos/19-agente-execucao-detalhada.json) e
[`exemplos/16-auditoria-trilha-da-solicitacao.json`](exemplos/16-auditoria-trilha-da-solicitacao.json). Execuções atuais do MTPREV.AI, com IDs n8n e áudio real processado, estão em [`evidencias/`](evidencias/) e no [roteiro](12-roteiro-banca-ai.md).

## Chat TchapIA (RF06)

- Identifica-se como **assistente virtual** em toda orientação e na saudação.
- Responde com o RAG e cita as fontes (título e página). Sem evidência suficiente, diz que não encontrou e oferece atendimento humano.
- Consulta o andamento só de protocolos do próprio usuário. Mostra a situação e as etapas, **nunca** o conteúdo de uma minuta ainda não aprovada.
- Recusa tentativas de manipulação (*prompt injection*) e registra o alerta.
- Memória controlada: perguntas curtas de continuação herdam o tema da pergunta anterior do próprio usuário.
- Aceita **áudio** (transcrição) e oferece **atendimento sem login**, só com orientação pública e sem gravar a conversa.

### Memória de perfil e condução progressiva (atendimento de aposentadoria)

Para aposentadoria e simulação (MTP01/MTP02), o TchapIA mantém uma **memória de perfil** isolada por
usuário e sessão (`operacional.memoria_agente`, campo `contexto.perfil`), montada em
[`chat/perfil.py`](../app/chat/perfil.py):

- **Extração determinística** dos fatos que o próprio cidadão informa — idade, tempo de contribuição,
  tempo de serviço público, categoria funcional, sexo e ano de ingresso. Nunca infere nem presume dados
  ausentes; conteúdo suspeito de injeção não alimenta a memória.
- **Acúmulo entre turnos:** cada dado novo se soma aos anteriores e o foco do atendimento é preservado,
  inclusive em mensagens que trazem só dados (sem palavra‑chave de serviço).
- **Não repete perguntas:** o agente acusa o que já sabe e pergunta apenas o que falta, um item por vez.
- **Oferece a simulação** (tool MTP02 validada) quando o perfil está completo — sempre como orientação,
  sem reconhecer direito; a decisão individual continua sujeita à revisão humana.
- A fundamentação factual (regras, requisitos, documentos) continua vindo **exclusivamente do RAG**, com
  fontes citadas; a condução apenas acolhe e pergunta dados.

Evidência ponta a ponta no [Cenário A](12-roteiro-banca-ai.md) e em
[`tests/test_conducao_chat.py`](../tests/test_conducao_chat.py) (extração, acúmulo sem repetir
perguntas, isolamento por conversa e não‑contaminação da memória por injeção).
