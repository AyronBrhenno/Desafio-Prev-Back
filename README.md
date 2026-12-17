# MTPrev Digital — Backend

> **Protótipo acadêmico (FIC_DEV).** Projeto independente da Mato Grosso Previdência,
> com informações públicas da autarquia e dados fictícios de demonstração.

A API FastAPI do MTPrev Digital atende o portal web, processa solicitações dos serviços de
demonstração **MTP01–MTP05** e registra as decisões dos gestores. O assistente **TchapIA**
responde dúvidas com base em um acervo de informações públicas da Mato Grosso Previdência.
[Portal oficial do MTPrev](https://www.mtprev.mt.gov.br)

## Como executar o backend

Execute os comandos abaixo a partir da raiz deste repositório.

### Docker Compose

Copie o arquivo de exemplo e preencha `POSTGRES_PASSWORD`, `JWT_SEGREDO` e `OPENAI_API_KEY` no `.env` antes de iniciar os serviços.

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
```

| Serviço | Endereço local |
| --- | --- |
| API FastAPI | <http://localhost:8000> |
| Swagger UI | <http://localhost:8000/api/v1/docs> |
| Verificação de prontidão | <http://localhost:8000/api/v1/health/ready> |
| n8n | <http://localhost:5678> |

O Compose inicia PostgreSQL com pgvector, Redis, API, Celery worker, Celery beat e n8n.
A API e os processos Celery compartilham a imagem do backend. Recompile com
`docker compose up --build -d` após alterar o código ou as dependências.
Na subida, a API aplica as migrações e executa o seed. O `.env.example` habilita a
carga do acervo e dos pedidos fictícios. Use `docker compose logs -f api` para acompanhar
a inicialização e `docker compose down` para parar os serviços.

### Desenvolvimento local

Com Python **3.12** e Docker Compose, prepare o `.env` como no passo anterior e suba
somente o banco e o Redis. As portas são publicadas em `127.0.0.1`.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait db redis

python3.12 -m venv .venv
source .venv/bin/activate
python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; print('\n'.join(p['dependencies'] + p['optional-dependencies']['dev']))" > requisitos.txt
python -m pip install -r requisitos.txt
```

Substitua `SENHA_DO_POSTGRES` pelo valor de `POSTGRES_PASSWORD` no `.env`. Se a senha
tiver caracteres reservados em URLs, use o valor codificado na URL. Se você alterou
`POSTGRES_USER` ou `POSTGRES_DB`, ajuste também a URL.

```bash
export DATABASE_URL='postgresql+psycopg://mtprev:SENHA_DO_POSTGRES@127.0.0.1:15432/mtprev'
export REDIS_URL='redis://127.0.0.1:16379/0'
export CELERY_EAGER=true
python -m alembic upgrade head
python -m scripts.seed --acervo --demo
python -m uvicorn app.main:app --reload --port 8000
```

Para personalizar a senha do seed local, exporte `SEED_SENHA_DEMO` antes de executá-lo.

### Conectar o portal web

O portal é mantido no projeto separado `Desafio-Prev-Front`. Execute os comandos
do portal na pasta dele. Em Docker, `docker compose up --build -d` publica o portal em
<http://localhost:8080>. Para desenvolvimento com Node.js 24, execute `npm ci` e
`npm run dev` e abra <http://localhost:5173>.

O portal encaminha `/api` para o backend na porta 8000. No `.env` do portal, use
`API_UPSTREAM` (Docker) ou `VITE_PROXY_API` (Vite) para apontar para outra API.
Informe a origem, por exemplo `https://api.exemplo.edu.br`, sem o sufixo `/api/v1`.

## Como usar o portal

Com o sistema iniciado, abra **[http://localhost:8080](http://localhost:8080)**. Em desenvolvimento com Vite,
use **[http://localhost:5173](http://localhost:5173)**. O portal usa apenas dois perfis:

| Conta de demonstração | Acesso | O que faz |
| --- | --- | --- |
| **Cidadão — Diego Exemplo** | `diego@demo.mtprev.example` | Abre e acompanha seus pedidos, envia documentos e lê as respostas aprovadas |
| **Gestor (painel)** | `gestor@demo.mtprev.example` | Opera todo o painel, corrige, aprova e reprova pedidos e relatórios e gerencia usuários |

A senha de demonstração é definida por `SEED_SENHA_DEMO` no `.env`; no `.env.example`, o padrão é
`Demo@MTPrev2026`. Utilize apenas dados fictícios neste projeto acadêmico.

### Cidadão: abrir e acompanhar um pedido

1. Clique em **Entrar** e acesse a conta do Diego, ou clique em **Criar conta** para cadastrar outro cidadão.
2. Abra **Serviços**, escolha o serviço e clique em **Solicitar este serviço**.
3. Informe os dados do pedido, descreva a dúvida e anexe os documentos disponíveis, inclusive áudio. Se a demanda envolver outros serviços, marque as análises adicionais. Envie a solicitação.
4. Guarde o protocolo. Em **Minhas solicitações**, abra o pedido para consultar documentos, pendências e histórico.
5. Se a situação for **Aguardando complementação**, use **Complementar informações** ou **Enviar documentos**.
6. Quando aparecer **Aguardando aprovação do gestor**, aguarde a conferência humana.
7. Depois da aprovação, a situação muda para **Respondida**. Clique em **Ver resposta** para ler a orientação e suas fontes.

Cada cidadão vê somente os próprios pedidos e conversas. Podem ser cadastrados vários cidadãos.
O **Assistente TchapIA** esclarece dúvidas e consulta o andamento, mas não aprova pedidos.

### Gestor: onde fica a aprovação das solicitações

**Caminho: Entrar como Gestor → Painel → Aprovações → Solicitações → Revisar e aprovar.**

Link direto: **[Central de aprovações](http://localhost:8080/painel/aprovacoes)**.
O cartão **Aguardando aprovação**, na **Visão geral**, também abre essa central.

1. Na central, abra o pedido pelo botão **Revisar e aprovar**.
2. Confira a descrição e as pendências. Use **Documentos e dados** para ver anexos e campos extraídos.
3. Em **Conferência e fontes**, veja as verificações e os trechos dos documentos institucionais utilizados.
4. Na aba **Resposta**, leia o texto que o cidadão receberá. Use **Editar resposta** se precisar alterar a redação.
5. No bloco **Aprovação do gestor**, preencha a **Justificativa da decisão** com pelo menos 5 caracteres.
6. Clique em **Aprovar e enviar ao cidadão**. Essa ação registra a decisão e libera a versão aprovada no portal do cidadão.

O mesmo pedido pode ser aberto por **Painel → Solicitações**. A tela é única e apresenta as ações permitidas
para a situação atual, incluindo a aprovação; não é preciso trocar de perfil ou de tela de análise.

### Gestor: corrigir, reprovar ou retificar

| Ação | Onde usar | Resultado |
| --- | --- | --- |
| **Editar resposta** | Pedido → Resposta | Cria uma nova versão, que aguarda nova aprovação do gestor |
| **Solicitar correção** | Pedido → Aprovação do gestor | Mantém a resposta bloqueada e coloca o pedido em correção |
| **Reprovar resposta** | Pedido → Aprovação do gestor | Registra a reprovação e mantém a resposta indisponível ao cidadão |
| **Reprocessar pedido** | Cabeçalho do pedido | Refaz a análise após correção, reprovação ou falha; aguarde a atualização da tela |
| **Corrigir dado** | Pedido → Documentos e dados → Dados conferidos | Preserva o valor original e exige reprocessamento antes de editar ou aprovar a nova resposta |
| **Retificar resposta** | Pedido já respondido → Resposta | Invalida a resposta anterior e cria uma nova versão, que só fica disponível após outra aprovação |
| **Assumir pedido** | Cabeçalho do pedido | Define o gestor autenticado como responsável pelo acompanhamento |

Para corrigir uma resposta reprovada, o gestor pode editar o texto e aprovar a nova versão, ou reprocessar
o pedido. Toda aprovação usa a versão atual; uma tela desatualizada precisa ser recarregada antes da decisão.

### Gestor: aprovar relatórios e baixar o PDF

1. Abra **Painel → Relatórios → Novo relatório**, informe os filtros e solicite a geração.
2. Abra o relatório por **Painel → Aprovações → Relatórios**, ou pela própria lista de relatórios.
3. Leia o texto e confira os indicadores utilizados. Se necessário, use **Editar texto** e **Salvar nova versão**.
4. Preencha a justificativa e clique em **Aprovar e liberar PDF**.
5. Clique em **Baixar PDF**. Relatórios reprovados ou ainda não aprovados não podem ser baixados.

A edição precisa ser salva ou cancelada antes de aprovar. A aprovação do relatório é separada da
aprovação de cada solicitação e não libera respostas individuais.

### Gestor: cadastrar cidadãos e usar os demais menus

Em **Painel → Usuários → Novo usuário**, informe nome, e-mail, senha inicial e selecione **Cidadão**.
Repita o processo para cadastrar outras pessoas. Também é possível criar outra conta de **Gestor (painel)**.
O cadastro público sempre cria Cidadão; somente o gestor altera perfis pelo painel.

| Menu do painel | Para que serve |
| --- | --- |
| **Visão geral** | Atalhos para aprovar e indicadores do atendimento, com filtros, tabelas, gráficos e exportação |
| **Aprovações** | Pedidos e relatórios que aguardam uma decisão do gestor |
| **Central de IA · ao vivo** | MTPREV.AI, cinco ferramentas, eventos reais, fontes, resultados, pendências e workflows |
| **Solicitações** | Todos os pedidos; busca por protocolo, descrição ou nome do cidadão e filtros por serviço e situação |
| **Relatórios** | Gerar, consultar, editar e baixar relatórios aprovados |
| **Usuários** | Cadastrar pessoas, definir Cidadão/Gestor e ativar ou desativar contas |
| **Acervo (RAG)** | Cadastrar, autorizar e indexar fontes institucionais para o TchapIA |
| **Auditoria** | Conferir etapas, decisões e integridade do histórico |
| **Agente e operação** | Acompanhar execuções, falhas e processamento |
| **Serviços e parâmetros** | Configurar a disponibilidade dos serviços e os parâmetros do protótipo |
| **Gestão atuarial / Banco Central** | Painéis complementares de demonstração |

A simulação orientativa do serviço MTP02 faz parte do fluxo de solicitações
e sua resposta passa pela aprovação do gestor.

### Central de Inteligência Artificial em tempo real

Entre como Gestor e abra **[Painel → Central de IA · ao vivo](http://localhost:8080/painel/inteligencia)**.
O **MTPREV.AI** seleciona ferramentas MTP01–MTP05 para a demanda, executa sub-workflows n8n e prepara
uma minuta. A central acompanha eventos reais por SSE, com memória isolada, RAG versionado e validação Python.
Use **Abrir pedido e revisão humana** para conferir e aprovar a versão apresentada.

O Compose inclui o n8n com importação dos 21 workflows de IA após configurar a conta do proprietário.
[Documentação da Central](docs/11-mtprev-ai-command-center.md) · [Roteiro de sete cenários para a banca](docs/12-roteiro-banca-ai.md)

Com a API em execução e o ambiente virtual ativo, prepare um pedido fictício com as cinco ferramentas.

```bash
python scripts/demonstrar_ai.py --audio docs/demonstracao/diego-fala-sintetica.wav
```

O áudio fornecido é sintético. O script chama a API real, coleta evidências e **deixa a aprovação pendente para o Gestor**.
Não insere logs fictícios nem aprova respostas. No modo sem provedor, a recuperação determinística é identificada explicitamente.

## Documentação técnica

A documentação da entrega está em [`docs/`](docs/README.md).

| Documento | Conteúdo |
| --- | --- |
| [Ficha de contexto e regras de negócio](docs/01-ficha-de-contexto.md) | Órgão, situação-problema, serviços MTP01–MTP05, regras, responsável humano e indicadores |
| [Arquitetura](docs/02-arquitetura.md) | Componentes, banco, fluxo, estados e segurança |
| [Agente TchapIA (PEAS)](docs/03-agente-tchapia.md) | Quadro PEAS, ferramentas, limites, falhas e auditoria |
| [Contrato de dados](docs/04-contrato-de-dados.md) | Dicionário de resposta, resposta pública e JSON Schema |
| [Acervo e indexação](docs/05-acervo-e-indexacao.md) | Origem, inventário e como indexar |
| [Matriz de testes](docs/06-matriz-de-testes.md) | Requisitos × testes, evidências e gabarito de demonstração |
| [Relatório técnico](docs/07-relatorio-tecnico.md) | Limitações, custos, riscos, robô de bancos e painel atuarial |
| [Mapeamento de serviços MTP01–MTP05](docs/08-mapeamento-servicos-mtp01-mtp05.md) | Escopo dos cinco serviços de demonstração e rastreabilidade |
| [Integração n8n](docs/09-integracao-n8n.md) | Automações por webhook e cron, eventos, endpoints e segurança |
| [Matriz de conformidade](docs/10-matriz-conformidade.md) | Requisitos RF01–RF12 × evidências no código e nos testes |
| [Exemplos reais](docs/exemplos/README.md) | Dicionário, minutas, decisões, respostas, dashboard e logs |

## Estrutura

```text
app/                   # API, agentes, RAG, regras e integrações
alembic/               # migrações do PostgreSQL
data/catalogo/         # catálogo versionado dos serviços
dados/                 # índice, páginas, textos e classificação da coleta
documentos_mtp/        # acervo curado e manifesto
n8n/                   # workflows e bootstrap das automações
scripts/               # seed, coleta, extração, classificação e importação
tests/                 # testes do backend
docs/                  # documentação técnica, exemplos e evidências
```

O acervo bruto de cerca de 3,6 GB é gerado localmente em `documentos_originais/`.
Os scripts de coleta e extração estão em `scripts/`. [Acervo e indexação](docs/05-acervo-e-indexacao.md)

## Resultado da coleta (dezembro de 2026)

| Item | Quantidade | Onde |
| --- | --- | --- |
| Páginas do portal | **4.272** | `dados/paginas/` |
| Documentos coletados do portal | **3.861** (3,6 GB, fora do repositório) | reproduzível com `scripts/` |
| Textos extraídos | **3.472** (189 MB) | `dados/texto/` |
| Acervo curado para o RAG | ligado aos serviços MTP01–MTP05 | `documentos_mtp/` (alta/ media/ baixa/) |
| Documentos sem texto (escaneados / imagem) | **334** | lista em `dados/texto/_sem_texto.txt` — precisam de OCR |
| Documentos com erro de leitura | **55** | PDFs protegidos por senha (extratos bancários de investimentos) |

Tipos de documento: majoritariamente PDF, além de XLSX, DOCX e DOC. Do acervo bruto foi
selecionado e classificado o conjunto curado (`documentos_mtp/`) que alimenta o assistente.

## Configuração da inteligência artificial

O `.env.example` configura a API da OpenAI para geração de respostas, embeddings,
transcrição de áudio, narração e OCR. O modelo padrão para geração e OCR é `gpt-6.2-astra`.
Preencha `OPENAI_API_KEY` no `.env`. A transcrição envia o áudio à API e o OCR envia
as imagens anexadas ou as páginas de PDF sem texto legível.

O botão **Ouvir** do frontend envia o texto para `POST /api/v1/chat/narracao`,
disponível também para visitantes. O backend usa a [API Realtime da OpenAI](https://developers.openai.com/api/docs/guides/realtime-conversations)
e devolve áudio WAV (PCM de 16 bits, mono, 24 kHz), sem salvar texto ou áudio.
O modelo padrão é `gpt-realtime-2.1-mini`, com a voz `marin` e instruções de leitura
em português brasileiro. A chave permanece exclusivamente no backend.

```dotenv
OPENAI_API_KEY=sua-chave
NARRACAO_MODELO=gpt-realtime-2.1-mini
NARRACAO_VOZ=marin
NARRACAO_TIMEOUT_S=120
RATE_LIMIT_NARRACAO_POR_MINUTO=10
```

Somente `OPENAI_API_KEY` é obrigatória; os demais valores acima são os padrões.
Após alterar código ou dependências em Docker, execute `docker compose up --build -d api`.
A rota aceita de 1 a 12.000 caracteres, limita chamadas por IP e devolve erros
estruturados quando a chave está ausente (503) ou a geração falha (502).
O frontend remove marcadores de formatação e referências antes de solicitar a leitura.

Para desenvolvimento sem chave, configure `LLM_PROVEDOR=nenhum`,
`EMBEDDINGS_PROVEDOR=hash`, `EMBEDDINGS_MODELO=hash-768-v1`,
`TRANSCRICAO_PROVEDOR=nenhum` e `OCR_PROVEDOR=nenhum`. Essa configuração usa respostas
extrativas e busca léxica determinística, sem inferência de IA.

Ao mudar a configuração dos embeddings, reimporte o acervo com
`python -m scripts.seed --acervo` ou `docker compose exec api python -m scripts.seed --acervo`.
[Acervo e indexação](docs/05-acervo-e-indexacao.md)

Para a busca semântica local, coloque o [modelo ONNX quantizado](https://huggingface.co/onnx-community/multilingual-e5-base-ONNX/blob/d15bb63/onnx/model_quantized.onnx)
e o [tokenizador da mesma revisão](https://huggingface.co/onnx-community/multilingual-e5-base-ONNX/blob/d15bb63/tokenizer.json)
em `.modelos/multilingual-e5-base/`, com os nomes `model_quantized.onnx` e `tokenizer.json`.
Configure `EMBEDDINGS_PROVEDOR=local`, `EMBEDDINGS_MODELO=multilingual-e5-base-int8-v1` e
`EMBEDDINGS_DIMENSAO=768` no `.env`. Em uma instalação existente, gere os novos vetores antes de
trocar os contêineres em uso. A reindexação mantém os vetores anteriores.

```bash
docker compose build api
docker compose run --rm --no-deps api python -m scripts.reindexar_embeddings
docker compose up -d --wait
```

### Restaurar o acervo vetorial no Docker

O pacote em [`artefatos/tchapia`](artefatos/tchapia) contém o dump PostgreSQL do acervo autorizado, o modelo ONNX e o tokenizador. O snapshot tem 135 documentos, 1.361 trechos e 2.722 vetores de 768 dimensões, distribuídos entre o modelo local e o modelo hash anterior. Os três arquivos são versionados com [Git LFS](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-git-large-file-storage).

No Ubuntu, se o Git LFS ainda não estiver instalado, execute `sudo apt-get install git-lfs`.
Na raiz do backend, com o `.env` configurado, baixe o pacote com seu usuário e valide os arquivos antes de subir os serviços.

```bash
git lfs install
git lfs pull &&
  (cd artefatos/tchapia && sha256sum -c SHA256SUMS) &&
  sudo docker compose -f docker-compose.yml -f docker-compose.acervo.yml up -d --build --wait
```

O Compose aplica as migrações, verifica os hashes SHA-256 e carrega o snapshot em um acervo vazio, em uma transação. Em um banco já preenchido, conserva os dados existentes e verifica se há embeddings do modelo local. API, worker e beat usam o modelo e o tokenizador por uma montagem somente leitura. A importação do acervo pelo seed fica desabilitada neste modo.

Se o serviço `restaurar-acervo` falhar, consulte o log para identificar a causa.

```bash
sudo docker compose -f docker-compose.yml -f docker-compose.acervo.yml logs --tail=50 restaurar-acervo
```

Se o log mostrar `Acervo sem vetores multilingual-e5-base-int8-v1`, gere os vetores para o acervo existente e suba os serviços novamente.

```bash
sudo docker compose -f docker-compose.yml -f docker-compose.acervo.yml \
  run --rm --no-deps api python -m scripts.reindexar_embeddings &&
sudo docker compose -f docker-compose.yml -f docker-compose.acervo.yml up -d --wait
```

O [modelo ONNX](https://huggingface.co/onnx-community/multilingual-e5-base-ONNX/commit/d15bb63) vem da revisão `d15bb63` da conversão do [Multilingual E5 Base](https://huggingface.co/intfloat/multilingual-e5-base). Os avisos MIT do [E5](artefatos/tchapia/multilingual-e5-base/LICENSE-E5.txt) e do [XLM-RoBERTa](artefatos/tchapia/multilingual-e5-base/LICENSE-XLM-ROBERTA.txt) acompanham os arquivos. Use a [lista com as 11 perguntas](docs/perguntas-teste-tchapia.md) para comparar respostas e fontes depois da restauração.

### Workflows do n8n

Para ativar os workflows de IA, defina `AI_WORKFLOWS_N8N=true` e configure `N8N_SECRET`.
Para habilitar o modelo OpenAI no agente do n8n, defina também `AI_N8N_USE_MODEL=true` e
preencha `OPENAI_API_KEY`. Guarde chaves e segredos no `.env` local.
[Configuração da Central de IA](docs/11-mtprev-ai-command-center.md)

Para gerar as respostas fundamentadas do chat pelo n8n, configure
`CHAT_N8N_HABILITADO=true`, `N8N_SECRET` e `OPENAI_API_KEY`. A API envia o código do serviço,
a pergunta e os trechos autorizados ao webhook `mtprev-chat-resposta`. O **TchapIA — Gestor de agentes**
chama o especialista MTP01–MTP05 correspondente ou o agente de orientação geral quando o código estiver
ausente. O backend valida as fontes da resposta e informa `modo_geracao=llm_rag_n8n` no chat.
Se a geração estiver indisponível, o chat usa trechos das fontes recuperadas.

Para importar uma atualização dos workflows e recompilar a API em um ambiente Compose existente, execute na raiz do backend.

```bash
docker compose up -d --force-recreate --wait n8n
docker compose up -d --build api
```

## Testes do backend

Com o ambiente Python de desenvolvimento ativo e o PostgreSQL com pgvector em execução,
configure `TEST_DATABASE_URL` com as credenciais do seu banco, substituindo
`SENHA_DO_POSTGRES` na URL abaixo. O usuário precisa de permissão para criar bancos.
A suíte recria o banco indicado a cada sessão. Use um banco exclusivo com nome terminado em `_teste`.

```bash
export TEST_DATABASE_URL='postgresql+psycopg://mtprev:SENHA_DO_POSTGRES@127.0.0.1:15432/mtprev_teste'
python -m pytest
```

Para regenerar os exemplos da documentação, execute
`python -m pytest tests/gerar_exemplos.py --no-cov`.
[Evidências das execuções anteriores](docs/evidencias/)

## Como reproduzir a coleta de dados

Com o ambiente virtual ativo, instale as dependências da coleta e execute os scripts.

```bash
python -m pip install -r requirements.txt
python scripts/crawl_mtprev.py
python scripts/extrair_texto.py
```

## Tecnologias utilizadas

| Área | Tecnologias |
| --- | --- |
| Agentes de IA | **Agno** (framework de agentes), orquestrador **MTPREV.AI** e assistente **TchapIA** (`app/agents/`) |
| Modelos de linguagem (LLM) | **API da OpenAI** com saída estruturada |
| RAG | chunking, recuperação **híbrida** (semântica + textual, com RRF) e geração natural com evidências (`app/rag/`) |
| Embeddings e banco vetorial | OpenAI `text-embedding-3-small` (768 dimensões) e **PostgreSQL + pgvector** |
| Automação (workflows) | **n8n 3.5.6** — orquestração com a OpenAI, cinco serviços MTP e 21 workflows (`n8n/workflows/ai/`) |
| Áudio | transcrição com `whisper-1` pela API da OpenAI |
| Processamento de documentos | OCR pela OpenAI e leitura de arquivos com **PyMuPDF**, **pdfplumber**, **python-docx**, **pandas** e **openpyxl** |
| Coleta de dados (crawler) | **requests**, **BeautifulSoup**, **pypdf** |
| Backend | **FastAPI**, SQLAlchemy, Alembic, **Celery + Redis**, JWT, Argon2 |
| Infraestrutura e qualidade | **Docker Compose**, pytest, Ruff e mypy |

## Fonte dos dados

Dados públicos coletados do portal oficial do MTPREV em dezembro de 2026.
Nenhum dado de área restrita (Portal do Segurado) foi coletado.

> **Atenção — dados pessoais (LGPD):** alguns documentos publicados pelo próprio portal
> (ex.: relatórios de eventos eSocial S-1207, editais e portarias) contêm CPFs de
> servidores e beneficiários — cerca de 180 arquivos. Esses dados não devem ser
> expostos nas respostas do agente.
