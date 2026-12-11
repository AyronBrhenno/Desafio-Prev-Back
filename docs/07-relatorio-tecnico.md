# 7. Relatório técnico — limitações, custos e riscos

## 1. Síntese

O **MTPrev Digital** é um protótipo acadêmico, **não oficial**, que demonstra o fluxo completo pedido no enunciado:
recebe a solicitação com protocolo, processa arquivos em vários formatos, fundamenta a orientação no acervo real do
MTPrev (RAG), gera o dicionário de resposta e a minuta, submete tudo à revisão humana e entrega ao cidadão somente
a versão aprovada. No lado gerencial, calcula indicadores, gera a minuta do relatório e passa pela revisão. Um agente
coordena o processamento por meio de ferramentas com contrato, com auditoria completa.

| Indicador do projeto | Valor |
| --- | --- |
| Requisitos funcionais atendidos | RF01 a RF12 (ver a [matriz de testes](06-matriz-de-testes.md) e a [matriz de conformidade](10-matriz-conformidade.md)) |
| Base de testes da entrega anterior | 178 no backend (89% de cobertura) e 19 no frontend, aprovados; [evidências](06-matriz-de-testes.md). A evolução incremental deve ser validada novamente antes de atualizar os totais |
| Acervo | Fontes institucionais autorizadas, versionadas e ligadas aos serviços; quantidades dependem do lote importado, filtros e versão indexada |
| Serviços modelados | 5 (MTP01–MTP05) — ver o [mapeamento](08-mapeamento-servicos-mtp01-mtp05.md) |
| Rotas da API | mais de 60 (OpenAPI em `/docs`) |
| Automação externa | 13 workflows **n8n** do MTPREV.AI, com AI Agent e cinco ferramentas — ver [docs/11](11-mtprev-ai-command-center.md). Os seis exemplos antigos permanecem identificados como legados |

## 2. Decisões técnicas principais

| Decisão | Motivo |
| --- | --- |
| Planejamento contextual e AI Agent n8n, com validação determinística no backend e alternativa sem LLM explícita | O modelo seleciona ferramentas autorizadas; contratos, cálculos, persistência, permissões, transições e liberação continuam controlados pela aplicação |
| LLM **OpenAI `gpt-6.2-astra`** com geração fundamentada só nos trechos do acervo | O modelo redige a partir dos trechos recuperados e o validador bloqueia frases de decisão ou garantia. O modo extrativo determinístico pode ser usado sem LLM |
| PostgreSQL + pgvector em vez de um banco vetorial separado | Um só banco para dados operacionais, acervo e auditoria. Os filtros de autorização e vigência ficam no mesmo SQL da busca |
| Busca híbrida (vetor + texto em português) com RRF | Combina *embeddings* semânticos (`text-embedding-3-small`, 768d) com a busca textual: a semântica entende sinônimos e paráfrases, e a textual acerta termos exatos (CTC, averbação). O RRF funde os dois rankings |
| Integração externa por jobs/capacidades via **n8n**, com SSE pelo backend | O n8n coordena sub-workflows reais; capacidades curtas vinculam usuário/sessão/job/tool. O backend valida saídas e persiste eventos operacionais para a Central, sem prompts internos, credenciais ou raciocínio privado |
| Aprovação vinculada a versão + hash | Impede aprovar um conteúdo diferente do que o revisor viu |
| Auditoria somente inserção, com cadeia de hashes | Torna detectável qualquer adulteração do histórico |

## 3. Limitações

**Do domínio e dos dados**

- Protótipo **não oficial**: não concede, nega nem revisa benefícios; não integra com SEAP, SISPREV ou Portal do Servidor; não verifica tempo de cargo nem averbações reais.
- A simulação (MTP02) cobre a regra geral, os pontos e o pedágio de 100% para servidores em geral e professores. Policiais, atividade especial e pessoa com deficiência **não** estão implementados, e o cálculo de proventos não é feito.
- Dúvidas institucionais fora dos cinco serviços formais podem ser orientadas pelo chat quando há evidência; isso não cria automaticamente novos serviços, protocolos ou regras de decisão.
- A **data de publicação** dos documentos não foi extraída automaticamente: o campo está vazio no [inventário](inventario_acervo.csv). Versão e ano aparecem no rótulo quando constam no nome do arquivo. A vigência foi classificada por regras de nome (ex.: versões antigas da Cartilha → `substituido`).
- O inventário original registrou 334 documentos digitalizados e 55 PDFs protegidos por senha que não entraram no RAG. Esses números descrevem o lote coletado, não indicadores operacionais ao vivo. Não foi aplicado OCR em massa ao acervo.
- Os dados de solicitações são **fictícios**; os indicadores não representam a demanda real do MTPrev.

**Técnicas**

- A entrega usa *embeddings* da OpenAI (`text-embedding-3-small`). A opção por hash é léxica e determinística. Ao mudar a configuração dos embeddings, é preciso reindexar o acervo.
- O planejamento pode usar saída estruturada do modelo e o AI Agent do n8n; palavras-chave do catálogo mantêm uma alternativa determinística. Textos ambíguos podem ser classificados errado; o serviço principal escolhido pelo cidadão e as permissões do backend continuam obrigatórios.
- O detector de *prompt injection* é baseado em padrões. Ataques novos podem passar, mas o dano fica limitado porque o modelo não tem ferramentas de decisão.
- A transcrição de áudio e o OCR usam a API da OpenAI. Se a extração estiver indisponível, o anexo gera pendência.
- O limite de tentativas usa memória local quando o Redis está fora do ar; com vários processos da API, cada um conta separadamente.
- A Central usa eventos persistidos, mas uma tela/fluxo sem eventos anteriores não é reconstruído artificialmente. Testes de componente e transmissões HTTP não equivalem a uma inspeção visual completa em navegador/projetor.
- Tokens e estimativas de custo conhecidos pelo backend não abrangem automaticamente o Agent n8n, áudio e embeddings. Ausência de métrica é exibida como indisponível; não há promessa de teto global de faturamento.

## 4. Custos

A entrega usa a OpenAI (`gpt-6.2-astra` e `text-embedding-3-small`). A estimativa abaixo usa os preços de referência por milhão de tokens em dólares. As premissas de consumo são ilustrativas e o total de saída inclui tokens de raciocínio. O modo extrativo determinístico funciona sem chamadas à OpenAI quando configurado com busca léxica por hash e recursos de mídia desativados. [Preços do GPT-6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra#pricing)

| Item | Premissa | Custo estimado |
| --- | --- | --- |
| Minuta individual (`gpt-6.2-astra`, US$ 8,00 na entrada e US$ 40,00 na saída) | 2.800 tokens de entrada e 450 tokens de saída faturados | ≈ US$ 0,0404 por solicitação |
| Resposta do chat com RAG | Mesma premissa de consumo da minuta | ≈ US$ 0,0404 por pergunta |
| 1.000 solicitações + 5.000 perguntas por mês | Uma chamada de geração por solicitação ou pergunta | ≈ US$ 242,40 por mês |
| Indexação do acervo (`text-embedding-3-small`, US$ 0,02 por 1M) | 1.361 trechos × ~275 tokens ≈ 375 mil tokens | ≈ US$ 0,01 por reindexação completa |
| Alternativa extrativa (sem LLM, `EMBEDDINGS_PROVEDOR=hash`) | Sem chamada externa | Custo de IA zero (só infraestrutura) |

O modelo é configurável, mas não foi publicada uma avaliação comparativa de qualidade/custo entre modelos. As métricas disponíveis do backend ficam registradas por execução (`tokens_entrada`, `tokens_saida`, `custo_estimado_usd`); o custo é estimado com preços de referência. Itens não informados pelo provedor não devem ser tratados como custo zero.

## 5. Riscos e mitigações

| Risco | Prob. | Impacto | Mitigação implementada |
| --- | --- | --- | --- |
| Resposta errada chegar ao cidadão | Média | Alto | Revisão humana obrigatória imposta por código; versão + hash; edições exigem nova aprovação explícita do gestor |
| Alucinação do LLM (fatos ou números) | Média | Alto | Geração só a partir dos trechos recuperados; validação da saída; números do relatório conferidos com o snapshot; volta ao modo extrativo |
| Uso de norma revogada | Média | Alto | Filtro de vigência no SQL; documentos históricos só na consulta histórica, sinalizados |
| Vazamento de dados pessoais | Baixa | Alto | Documentos com CPF ou listas nominais fora do acervo; mascaramento em logs e no texto enviado ao LLM; isolamento por usuário; dados de teste fictícios |
| *Prompt injection* (chat ou documento) | Média | Médio | Detecção, delimitação do conteúdo não confiável, exclusão de trechos suspeitos e ausência de ferramentas de decisão |
| Acesso indevido | Baixa | Alto | JWT curto + *refresh* rotativo, perfis Cidadão e Gestor, isolamento dos pedidos do cidadão e limite de tentativas |
| Falha do provedor ou do worker | Média | Médio | Novas tentativas com *backoff*, retomada automática, estado preservado, idempotência |
| Desatualização do acervo | Alta | Médio | Versionamento por hash, reimportação idempotente e monitoramento apenas das fontes cadastradas; nova versão depende de autorização humana antes da indexação |
| Erro na classificação/seleção | Média | Baixo | Plano com catálogo fechado, serviço principal preservado, contratos e revisão humana |
| Usuário entender a resposta como decisão oficial | Média | Médio | Aviso fixo em toda resposta; o validador bloqueia frases de garantia ou concessão |

## 6. Próximos passos sugeridos

1. Integrar com os sistemas oficiais (consulta de vida funcional) mediante convênio e base legal.
2. Avaliar a recuperação (já semântica, com `text-embedding-3-small`) com um conjunto de perguntas e gabarito, medindo acurácia e cobertura.
3. Aplicar OCR em lote nos 334 documentos digitalizados e extrair as datas de publicação.
4. Implementar as regras de aposentadoria que faltam (policiais, especial, PcD) com validação de um atuário ou analista.
5. Fazer testes de usabilidade e acessibilidade (WCAG) com usuários reais.

## 7. Funcionalidades complementares

Desenvolvidas além dos requisitos mínimos, para o painel de gestão. Não substituem os 5 gráficos e 5 tabelas do RF07.

### 7.1 Painel de gestão atuarial

- **O que é:** página [`gestao-atuarial.tsx`](../../frontend/src/pages/gestao-atuarial.tsx) com o déficit técnico atuarial por plano (Financeiro, Militares/SPSM, Previdenciário) e sua evolução por Avaliação Atuarial.
- **Fonte:** documentos públicos da página "Gestão Atuarial" do portal MTPrev (Relatório de Gestão Atuarial 2026, Avaliação Atuarial 2026 – Militares, "Atuária em Números" e Resultados da Avaliação Atuarial 2026), com links na própria página.
- **Limitação:** os valores foram **transcritos dos documentos** e ficam fixos no código. Não são calculados a partir do banco e precisam ser atualizados a cada nova Avaliação Atuarial. É um painel **informativo**.

### 7.2 Robô de solidez bancária

- **O que é:** serviço [`robo_bancos.py`](../app/services/robo_bancos.py) e página [`robo-bancos.tsx`](../../frontend/src/pages/robo-bancos.tsx) que ranqueiam bancos como **contraparte** de aplicações do RPPS. Os critérios são capital (Basileia 25%, Capital Principal 20%), alavancagem (15%), rentabilidade (ROE 15%), imobilização (5%) e porte (20%), com alertas prudenciais (Basileia abaixo de 10,5%, alavancagem abaixo de 3%, imobilização acima de 50%).
- **Fonte:** arquivos JSON oficiais usados pelo portal IF.data, com catálogo das datas publicadas e alternativa pela API Olinda; SGS fornece Selic/IPCA como contexto opcional. O escopo continua sendo conglomerados prudenciais e instituições independentes com líder bancária. Ver [diagnóstico da integração](13-recuperacao-consulta-bcb.md).
- **Operação:** roda uma vez por dia (06:30 de Cuiabá, Celery beat) e sob demanda. Cada chamada tem tempo limite e a execução inteira tem prazo de 5 minutos. Em falha, preserva o último ranking salvo e informa o erro; a cópia inicial é usada apenas quando ainda não existe uma coleta salva. O horário de consulta é a conclusão real da coleta, convertido de UTC para Cuiabá.
- **Limitações:** é **apoio à decisão** do Comitê de Investimentos. Mede solidez, não a taxa oferecida (o BCB não publica taxas de CDB/LF por banco). Não substitui o credenciamento, a Política de Investimentos nem a verificação de enquadramento na Resolução CMN nº 4.963/2021. Cooperativas ficam fora do ranking.
- **Testes:** [`test_robo_bancos.py`](../tests/test_robo_bancos.py), [`test_ifdata_portal.py`](../tests/test_ifdata_portal.py) e [evidência de consulta HTTP real](evidencias/bcb-consulta-real.json).
