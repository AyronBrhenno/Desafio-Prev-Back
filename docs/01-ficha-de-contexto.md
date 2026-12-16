# 1. Ficha do contexto de aplicação e regras de negócio

Preenchimento da ficha exigida na seção 3 do enunciado do Projeto Final. Os elementos específicos do
domínio ficam separados dos componentes comuns da plataforma:

| Onde está o domínio | Conteúdo |
| --- | --- |
| [`data/catalogo/servicos.json`](../data/catalogo/servicos.json) | Catálogo versionado (v1.0.0): serviços, campos, documentos exigidos, regras, fontes e limitações |
| [`backend/app/rules/`](../app/rules/) | Funções de negócio: leitura do catálogo, classificação e motor de simulação de aposentadoria |
| [`backend/app/domain/`](../app/domain/) | Estados da solicitação e contrato do dicionário de resposta |
| [`dados/`](../dados/) e [`documentos_mtp/`](../documentos_mtp/) | Acervo institucional coletado do portal oficial |

## Ficha

| Elemento | Definição |
| --- | --- |
| **Secretaria / órgão** | **MTPrev — Mato Grosso Previdência**, autarquia gestora do Regime Próprio de Previdência Social (RPPS) dos servidores do Estado de Mato Grosso. O protótipo representa o atendimento ao segurado (servidores, aposentados, pensionistas e dependentes) e a gestão desse atendimento. |
| **Situação-problema** | O segurado precisa reunir informações espalhadas em mais de 4 mil páginas e cerca de 3,8 mil documentos do portal (cartilhas, checklists, manuais, formulários) para saber quais documentos apresentar e qual regra se aplica ao seu caso. Pedidos chegam incompletos, o que gera idas e vindas, e a equipe gasta tempo conferindo documentação e respondendo dúvidas repetidas. A aplicação organiza o pedido, confere a documentação com a lista oficial, fundamenta a orientação nos documentos do próprio MTPrev e deixa a decisão sempre com um servidor. |
| **Serviços atendidos** | 5 serviços do protótipo (MTP01–MTP05): aposentadoria, simulação previdenciária orientativa, averbação, análise documental e consulta de protocolo. O mapeamento com o catálogo original está em `docs/08-mapeamento-servicos-mtp01-mtp05.md`. |
| **Limites de competência** | O protótipo **instrui e orienta**. Não concede, nega nem revisa benefícios. Não consulta sistemas internos (SEAP, SISPREV, Portal do Servidor) e não calcula proventos. Categorias de aposentadoria sem regra implementada (policiais, atividade especial, pessoa com deficiência) vão para análise humana. |
| **Dados e documentos** | Campos obrigatórios e documentos exigidos por serviço vêm do catálogo. Formatos aceitos: texto digitado, áudio, PDF textual e digitalizado (OCR), imagem, DOCX, JSON, XLSX, CSV e TXT, até 15 MB por arquivo. O tipo real do arquivo é conferido pelo conteúdo, não pela extensão. **Fontes autorizadas:** somente páginas e documentos públicos de `mtprev.mt.gov.br`, coletados em dezembro de 2026. Documentos com dados pessoais de terceiros não entram no acervo. Os dados pessoais de simulação são fictícios. |
| **Regras de negócio** | Ver a seção "Regras de negócio" abaixo. |
| **Responsável humano** | **Gestor (painel)** (perfil `GESTOR`): concentra análise, correções, reprocessamento, aprovação de minutas individuais e relatórios e administração do sistema. Pode editar e aprovar em ações separadas, sempre sobre a versão atual. O outro perfil é **Cidadão** (`CIDADAO`), que registra e acompanha somente seus próprios pedidos. É possível cadastrar vários cidadãos. |
| **Indicadores específicos** | Ver a seção "Indicadores" abaixo. |
| **Resposta esperada** | Carta de orientação ao solicitante com: protocolo, serviço, resultado da análise preliminar, pendências (se houver), orientação com citação das fontes oficiais (título e página) e aviso de que a resposta não constitui concessão de benefício. **Canal:** área "Minhas solicitações" do portal, com notificação ao cidadão. Fica disponível **somente** depois da aprovação humana da mesma versão. |

## Serviços do protótipo

| Código | Serviço | Gera protocolo | O que a plataforma faz | Principal limitação |
| --- | --- | --- | --- | --- |
| MTP01 | Aposentadoria | Sim | Instrui o pedido (contato, órgão de origem, documentos do órgão) | O pedido oficial é feito no Portal do Servidor; requisitos funcionais reais não são verificados |
| MTP02 | Simulação previdenciária | Sim | Simulação determinística: regra geral, pontos (art. 4º EC 103/2019) e pedágio de 100% (art. 20) | Não calcula proventos; policiais, atividade especial e PcD não implementados |
| MTP03 | Averbação de tempo | Sim | Confere documentos e informações do período contributivo | A autenticidade dos documentos depende de conferência humana |
| MTP04 | Análise documental | Sim | Compara os anexos com a lista de um serviço de referência | Herda as limitações do serviço de referência |
| MTP05 | Consulta de protocolo | **Não** | Consulta situação e histórico do próprio protocolo | Só protocolos desta plataforma |

## Regras de negócio

As regras são aplicadas **por código**, nunca pelo modelo de linguagem.

### Análise e pendências

- **RN01.** **Documentos exigidos:** a lista vem do catálogo por serviço e é avaliada com condições. Exemplo: o vínculo "ex-cônjuge" exige comprovante de pensão alimentícia. Documento obrigatório não identificado gera pendência.
- **RN02.** **Pendência bloqueante:** se existe pendência bloqueante, a solicitação vai para **Aguardando complementação** e o cidadão é notificado. Se não existe, a minuta vai para **Aguardando revisão**.
- **RN03.** **Documentos do órgão de origem.** No MTP01, a Vida Funcional e a Declaração Negativa de Férias e Licença-Prêmio são obrigatórias. Se faltarem, o protocolo aguarda complementação.
- **RN04.** **Verificações de conteúdo:** regras com `verificacao_texto` no catálogo são conferidas no texto extraído e registradas como `conforme`, `nao_conforme` ou `inconclusivo`. Exemplo: a CTC deve indicar destinação ao MTPrev.
- **RN05.** **Consistência:** campos obrigatórios ausentes viram pendência. Datas precisam ser válidas e não podem estar no futuro (ex.: data de óbito). E-mail, telefone e números são validados. O fim do período precisa ser posterior ao início (MTP04/MTP05).
- **RN06.** **Duplicidade:** arquivos com o mesmo SHA-256 já enviados pelo mesmo cidadão e solicitações dele ainda não respondidas para o mesmo serviço são **sinalizados**, não descartados, porque podem ser legítimos. O indicador `possiveis_duplicidades` conta esses casos.
- **RN07.** **Ausência de dados:** dado ausente nunca é inventado. Vira pendência ou fica `null` no dicionário.

### Evidência e fundamentação (RAG)

- **RN08.** Só entram trechos de documentos **autorizados, ativos, vigentes e sem dados pessoais**. Documentos revogados ou substituídos só aparecem na consulta histórica, sinalizados.
- **RN09.** **Evidência insuficiente:** se o melhor trecho fica abaixo do limiar de pontuação (`RAG_SCORE_MINIMO`) ou a cobertura dos termos é baixa, o resultado passa a ser "encaminhamento para análise humana" com cobertura `insuficiente`, sem gerar orientação.
- **RN10.** Trechos com padrão de *prompt injection* são excluídos do contexto.

### Simulação (MTP02)

- **RN11.** Motor determinístico em [`app/rules/aposentadoria.py`](../app/rules/aposentadoria.py), com fonte, versão e vigência de cada regra (Cartilha MTPrev, versão 12/02/2026). Exemplo: na regra geral, 65 anos (homem) ou 62 (mulher), 25 anos de contribuição, 10 de serviço público e 5 no cargo. Categoria não implementada resulta em "simulação não concluída" e vai para análise humana.

### Encaminhamentos e liberação

- **RN12.** O agente só leva a solicitação para `AGUARDANDO_REVISAO`, `AGUARDANDO_COMPLEMENTACAO` ou `ERRO_PROCESSAMENTO`. Não há ferramenta de aprovação.
- **RN13.** A resposta ao cidadão só é liberada se a decisão for "aprovar" **sobre a mesma versão e o mesmo hash de conteúdo** apresentados ao gestor. Qualquer edição cria nova versão e exige nova aprovação explícita; o mesmo gestor pode realizá-la.
- **RN14.** A minuta não pode conter afirmações de garantia ou concessão ("benefício concedido", "sua aposentadoria está garantida"). Essas frases são rejeitadas pelo validador do esquema.

## Indicadores

Os indicadores são calculados por SQL em [`services/dashboard.py`](../app/services/dashboard.py) (fórmulas versão 1.0). A unidade de contagem é a **solicitação (id único)**, sem dupla contagem.

| Indicador | Fórmula | Tratamento de denominador, ausência e duplicidade |
| --- | --- | --- |
| Total de solicitações | `COUNT(solicitações no filtro)` | Possíveis duplicatas **não** são excluídas; são contadas à parte |
| Por situação (recebidas, em processamento, aguardando revisão, respondidas) | `COUNT(situação = X)` | — |
| Com pendências | `COUNT(DISTINCT solicitação com ≥1 pendência aberta)` | Cada solicitação conta uma vez, mesmo com várias pendências |
| Minutas aprovadas / reprovadas / correções | `COUNT(decisões do revisor)` | Mede decisões sobre minutas, **não** concessão de benefício |
| Taxa de aprovação | `aprovadas ÷ (aprovadas + reprovadas + correções)` | `null` quando o denominador é 0 |
| Taxa de pendências | `com_pendencias ÷ total` | `null` quando o total é 0 |
| Tempo médio de processamento (h) | `AVG(concluído_em − criado_em)` | Exclui registros sem conclusão e informa quantos foram excluídos |
| Tempo médio de revisão (h) | `AVG(data da decisão − criação da minuta)` | — |
| **Taxa de evidência insuficiente** *(domínio)* | `minutas com cobertura "insuficiente" ÷ minutas do agente` | Mede a lacuna do acervo |
| **Possíveis duplicidades** *(domínio)* | `COUNT(solicitações com duplicata sinalizada)` | — |
| **Documentos rejeitados** *(domínio)* | `COUNT(anexos rejeitados na validação)` | — |
| **Pendências por tipo de documento** *(domínio)* | `COUNT por tipo, abertas e total` | Mostra quais documentos mais faltam |

As 5 tabelas são: por serviço, por situação, pendências documentais, aprovações e reprovações por serviço, e tempos por serviço. Os 5 gráficos são: evolução temporal, distribuição por serviço, distribuição por situação, aprovações e reprovações, e tempo médio por serviço. Todos aceitam filtros de período, serviço e situação.

**Painéis complementares de gestão** (fora dos requisitos mínimos; ver o [relatório técnico](07-relatorio-tecnico.md#7-funcionalidades-complementares)):

- **Gestão atuarial:** déficit técnico por plano e evolução por Avaliação Atuarial, a partir de documentos públicos do portal.
- **Robô de solidez bancária:** ranking de bancos como contraparte de investimentos do RPPS, com dados do IF.data/Banco Central.
