# 2. Arquitetura

## Visão geral

```mermaid
flowchart LR
    subgraph Navegador
        FE["Frontend React 19<br/>portal do cidadão · painéis<br/>VLibras · QR Code"]
    end
    subgraph API["Backend FastAPI (/api/v1)"]
        AUTH["Autenticação JWT<br/>RBAC por perfil"]
        SOL["Solicitações<br/>protocolo · anexos"]
        CHAT["TchapIA<br/>chat (RF06)"]
        REV["Revisão humana<br/>individual e gerencial"]
        DASH["Dashboard · relatórios"]
    end
    subgraph Worker["Celery + Redis"]
        ORQ["TchapIA Orchestrator<br/>(agente RF11)"]
        TOOLS["Registro de ferramentas<br/>contratos · timeout · retries"]
    end
    subgraph PG["PostgreSQL 17 + pgvector"]
        OP[("operacional")]
        AC[("acervo<br/>chunks · embeddings")]
        AU[("auditoria<br/>somente inserção")]
    end
    ST[["storage/<br/>originais"]]
    IA{{"API da OpenAI<br/>texto · embeddings · áudio · OCR"}}

    FE -->|HTTPS + Bearer| API
    SOL -->|enfileira| ORQ
    ORQ --> TOOLS
    TOOLS --> OP & AC & AU
    CHAT --> TOOLS
    SOL --> ST
    TOOLS -.->|requisições de IA| IA
    REV --> OP
    DASH --> OP
```

## Componentes

| Camada | Pasta | Responsabilidade |
| --- | --- | --- |
| Frontend | [`frontend/src/`](../../frontend/src/) | Portal público, área do Cidadão e painel completo do Gestor (solicitações, aprovações, dashboard, relatórios, atuarial, robô de bancos e administração) |
| API | [`app/api/v1/`](../app/api/v1/) | Rotas REST organizadas por funcionalidade e registradas em `rotas.py` |
| Schemas | [`app/schemas/`](../app/schemas/) | Contratos Pydantic por funcionalidade e tipos compartilhados em `comum.py` |
| Domínio | [`backend/app/domain/`](../app/domain/) | Máquina de estados e contrato do dicionário de resposta |
| Regras | [`backend/app/rules/`](../app/rules/) | Catálogo de serviços e motor de simulação |
| Processadores | [`backend/app/processors/`](../app/processors/) | Validação de arquivos, extração (PDF, OCR, DOCX, JSON, CSV, XLSX) e normalização |
| RAG | [`backend/app/rag/`](../app/rag/) | Segmentação, indexação idempotente, recuperação híbrida e geração fundamentada |
| IA | [`app/ai/`](../app/ai/) | Integração com a API da OpenAI para geração de texto, embeddings, transcrição e OCR |
| Agentes | [`app/agents/`](../app/agents/) | Planejamento e orquestração (RF11) |
| Chat | [`app/chat/`](../app/chat/) | Conversas do TchapIA e memória do perfil previdenciário (RF06) |
| Ferramentas | [`backend/app/tools/`](../app/tools/) | 14 ferramentas com contrato Pydantic, papéis autorizados e auditoria |
| Serviços | [`backend/app/services/`](../app/services/) | Solicitações, processamento, revisão, dashboard, relatórios, auditoria e robô de bancos |
| Segurança | [`backend/app/security/`](../app/security/) | Senhas Argon2id, tokens, RBAC, PII, prompt injection e limite de tentativas |
| Workers | [`backend/app/workers/`](../app/workers/) | Tarefas Celery: processamento, retomada (a cada 60 s), retenção (a cada hora) e robô de bancos (diário, 06:30) |

## Persistência (RF04)

### Atendimento com dois perfis

O **Cidadão** abre e acompanha seus próprios pedidos. O **Gestor (painel)** acessa todas as operações internas.
O atendimento do gestor usa uma única tela por pedido em `/painel/solicitacoes/:id`, com consulta, edição,
aprovação, correção, reprocessamento e histórico. `/painel/aprovacoes` reúne solicitações e relatórios pendentes.
O início do painel (`/painel/dashboard`) mostra atalhos para essa central, mesmo quando não há itens pendentes.

O backend calcula as ações disponíveis em `services/atendimento.py` e as devolve em `GET /solicitacoes/{id}/analise`.
As regras de estado ficam em `domain/estados.py` e também são exigidas pelos endpoints e serviços de mutação.
Corrigir um dado extraído bloqueia edição/aprovação da minuta antiga até o reprocessamento.
Retificar uma resposta publicada invalida a versão disponível e exige outra aprovação explícita.
Os componentes em `frontend/src/features/atendimento/` compartilham o fluxo e atualizam filas, indicadores,
histórico e notificações após as mudanças. URLs antigas de fila/revisão são redirecionadas para a tela única.

A tela pública do simulador foi removida. O motor determinístico continua disponível para o processamento
do serviço MTP02, dentro do fluxo de solicitação e aprovação.

### Esquemas e armazenamento

O banco é dividido em três *schemas*, para separar os registros operacionais do acervo de conhecimento:

| Schema | Tabelas principais | Observações |
| --- | --- | --- |
| `operacional` | `solicitacoes`, `solicitacao_documentos`, `dados_extraidos`, `verificacoes`, `pendencias`, `complementacoes`, `historico_solicitacoes`, `minutas_individuais`, `revisoes_individuais`, `respostas_aprovadas`, `tarefas_processamento`, `conversas`, `mensagens`, `notificacoes`, `snapshots_indicadores`, `relatorios_gerenciais`, `revisoes_relatorios`, `usuarios`, `perfis`, `permissoes`, `refresh_tokens` | Protocolo único `MTP-AAAA-NNNNNN` por sequência com bloqueio. Índice único impede duas aprovações da mesma minuta. Isolamento por `solicitante_id` em todas as consultas do cidadão |
| `acervo` | `documentos_acervo`, `versoes_documentos`, `chunks_documentos`, `embeddings` | Metadados de origem e versão. `(documento, hash do texto)` e `(chunk, modelo)` são únicos, o que torna a reindexação idempotente. Índice HNSW (pgvector) e `tsvector` em português |
| `auditoria` | `auditoria`, `execucoes_agente`, `execucoes_ferramentas` | *Trigger* bloqueia `UPDATE`, `DELETE` e `TRUNCATE`. Cada evento guarda o hash do anterior (cadeia verificável em `/auditoria/integridade`) |

Os arquivos originais ficam em `storage/`, identificados pelo SHA-256. O banco guarda apenas a referência.
As migrações (Alembic) ficam em [`backend/alembic/versions/`](../alembic/versions/). Volumes Docker
nomeados garantem a recuperação depois de um reinício.

## Fluxo de uma solicitação

```mermaid
sequenceDiagram
    actor C as Cidadão
    participant API
    participant A as Agente (worker)
    participant R as Gestor
    C->>API: POST /solicitacoes (dados + anexos, Idempotency-Key)
    API->>API: valida arquivos, gera protocolo, situação RECEBIDA
    API-->>C: 201 + protocolo
    API->>A: enfileira processar_solicitacao
    A->>A: classificar → extrair → validar → duplicidade → pendências
    A->>A: consultar regras → buscar acervo (RAG) → [simular] → minuta
    alt pendência bloqueante
        A->>API: AGUARDANDO_COMPLEMENTACAO + notificação
        C->>API: POST /complementacoes → volta a EM_PROCESSAMENTO
    else sem pendência
        A->>API: AGUARDANDO_REVISAO + notificação ao revisor
    end
    R->>API: aprovar | reprovar | solicitar correção (versão + hash)
    alt aprovada
        API-->>C: RESPONDIDA → GET /resposta (somente campos públicos)
    else reprovada / correção
        API->>A: reprocessamento (histórico preservado)
    end
```

## Estados da solicitação

```mermaid
stateDiagram-v2
    [*] --> RECEBIDA
    RECEBIDA --> EM_PROCESSAMENTO
    EM_PROCESSAMENTO --> AGUARDANDO_REVISAO
    EM_PROCESSAMENTO --> AGUARDANDO_COMPLEMENTACAO
    EM_PROCESSAMENTO --> ERRO_PROCESSAMENTO
    AGUARDANDO_COMPLEMENTACAO --> EM_PROCESSAMENTO
    ERRO_PROCESSAMENTO --> EM_PROCESSAMENTO
    AGUARDANDO_REVISAO --> APROVADA
    AGUARDANDO_REVISAO --> REPROVADA
    AGUARDANDO_REVISAO --> EM_CORRECAO
    REPROVADA --> EM_PROCESSAMENTO
    EM_CORRECAO --> EM_PROCESSAMENTO
    EM_CORRECAO --> AGUARDANDO_REVISAO
    APROVADA --> RESPONDIDA
    APROVADA --> EM_CORRECAO
    RESPONDIDA --> EM_CORRECAO
```

As transições ficam em [`domain/estados.py`](../app/domain/estados.py). Qualquer outra é recusada por
código (`TransicaoInvalida`), e cada transição grava um evento no histórico e na auditoria.

## Segurança (requisitos não funcionais)

| Requisito | Implementação |
| --- | --- |
| Autenticação | JWT de acesso (15 min) em memória e *refresh* (7 dias) em cookie `HttpOnly`, com rotação e detecção de reuso. O *refresh* é guardado só como hash |
| Autorização por perfil | Matriz RBAC única ([`security/rbac.py`](../app/security/rbac.py)): somente Cidadão e Gestor (painel), com um perfil por usuário. O gestor reúne todas as permissões; o cidadão acessa seus próprios pedidos e conversas |
| Isolamento de sessões e usuários | O cidadão só vê as próprias solicitações e conversas. O chat público (sem login) não grava mensagens nem acessa protocolos |
| Validação de entradas | Pydantic com `extra="forbid"`, tipo real do arquivo pelo conteúdo, PDF protegido rejeitado, nome de arquivo sanitizado e limite de 15 MB |
| Credenciais | Configuração em `.env` (fora do git). O [`.env.example`](../.env.example) tem só valores de exemplo |
| Prompt injection | Detector de padrões na entrada do chat e na indexação, conteúdo de documentos delimitado como não confiável e trechos suspeitos excluídos do contexto do RAG |
| Dados pessoais | Documentos com CPF válido ou listas nominais não entram no acervo. Dados pessoais são mascarados em logs e no texto enviado ao LLM |
| Limite de tentativas | Login (10/min) e chat (30/min) por janela, com Redis e alternativa em memória |
| Aprovação imposta por código | Não existe ferramenta de aprovação para o agente. A aprovação exige a mesma versão e o mesmo hash, e o índice único impede duplicar |

## Implantação

- **Docker Compose** ([`docker-compose.yml`](../docker-compose.yml)): `db` (pgvector), `redis`, `api`, `worker`, `beat` e `frontend` (nginx). Na primeira subida, a API aplica as migrações e o *seed*.
- **Desenvolvimento:** [`docker-compose.dev.yml`](../docker-compose.dev.yml) expõe só o banco e o Redis em `127.0.0.1`. O passo a passo está no [README](../../README.md#como-executar-a-plataforma-mtprev-digital).
