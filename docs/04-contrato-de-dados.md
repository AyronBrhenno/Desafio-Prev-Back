# 4. Contrato de dados e esquemas

## Dicionário de resposta (RF10), versão 1.0

O dicionário é a representação estruturada de **uma solicitação e da sua análise**. É diferente do dicionário
de metadados do sistema. Ele é definido em Pydantic, com `extra="forbid"`, em
[`domain/dicionario.py`](../app/domain/dicionario.py), e validado sempre que é gerado ou editado.

- Esquema JSON exportado: [`esquemas/dicionario_resposta.schema.json`](esquemas/dicionario_resposta.schema.json)
- Exemplo real: [`exemplos/01-dicionario-resposta.json`](exemplos/01-dicionario-resposta.json)

| Campo | Tipo | Obrig. | Valores permitidos e regras |
| --- | --- | --- | --- |
| `schema_version` | string | sim | `"1.0"` |
| `protocolo` | string | sim | Padrão `^MTP-\d{4}-\d{6}$` |
| `categoria` | string | sim | `MTP01` … `MTP10` |
| `servico_nome` | string | sim | Nome do serviço no catálogo |
| `dados_extraidos` | objeto `{campo: DadoVerificado}` | sim (pode ser vazio) | Cada dado tem `valor` e `origem` (`formulario`, `documento`, `complementacao`, `correcao_gestor` ou `transcricao`), além de `documento`, `pagina`, `linha` e `trecho` (até 600 caracteres), que **preservam a origem**. `correcao_analista` permanece legível no histórico |
| `verificacoes` | lista de `VerificacaoItem` | sim | `codigo`, `descricao`, `resultado` (`conforme`, `nao_conforme` ou `inconclusivo`), `detalhe`, `fonte` |
| `fontes` | lista de `FonteItem` | sim | `documento_id`, `identificador`, `titulo`, `url`, `pagina`, `trecho` (até 1.200), `situacao_vigencia`, `pontuacao` (RRF; não é probabilidade) |
| `pendencias` | lista de `PendenciaItem` | sim | `tipo`, `descricao`, `fonte`, `visivel_cidadao` |
| `resultado_proposto` | `ResultadoProposto` ou `null` | não | `tipo` ∈ {`orientacao_fundamentada`, `documentacao_completa`, `pendencias_documentais`, `simulacao_orientativa`, `encaminhamento_analise_humana`, `informacao_andamento`}; `cobertura_evidencias` ∈ {`completa`, `parcial`, `insuficiente`} |
| `minuta_resposta` | string ou `null` | não | Rejeita afirmações de garantia ou concessão ("benefício concedido", "sua aposentadoria está garantida", "direito adquirido garantido") |
| `versao` | inteiro ≥ 1 | sim | Toda edição cria nova versão |
| `situacao` | string | sim | `aguardando_revisao`, `aprovada`, `reprovada` ou `em_correcao` |
| `revisao` | `Revisao` ou `null` | não | `decisao` (`aprovar`, `reprovar` ou `solicitar_correcao`), `revisor_id`, `data`, `versao_aprovada`, `justificativa` |
| `gerado_em`, `gerado_por` | data e hora; `agente` ou `gestor` | sim | Rastreabilidade da autoria. Os valores antigos `analista` e `revisor` permanecem legíveis para preservar versões e hashes históricos |
| `modelo`, `versao_prompt`, `execucao_id` | string | sim / sim / não | Modelo e versão do prompt usados; vínculo com `execucoes_agente` |
| `limitacoes` | lista de strings | sim | Limitações do serviço (vindas do catálogo) |
| `aviso` | string | sim | Aviso fixo de protótipo e de revisão humana |

**Hash de conteúdo:** SHA-256 do dicionário, sem `revisao`, `situacao` e `gerado_em`. O revisor aprova
uma **versão e um hash** específicos. Se o conteúdo mudou depois que o revisor abriu a tela, a aprovação é
recusada com HTTP 409.

## Resposta pública (o que chega ao cidadão)

A `RespostaPublica` é uma projeção mínima, gerada **somente** a partir de uma versão com `revisao.decisao = "aprovar"`
e `versao_aprovada == versao`. Ela não leva verificações internas, trechos, dados extraídos, modelo nem a identidade do revisor.

- Esquema: [`esquemas/resposta_publica.schema.json`](esquemas/resposta_publica.schema.json)
- Exemplo real: [`exemplos/03-resposta-publica-ao-cidadao.json`](exemplos/03-resposta-publica-ao-cidadao.json)

| Campo | Conteúdo |
| --- | --- |
| `protocolo`, `servico` | Identificação |
| `resposta` | Texto da minuta aprovada |
| `pendencias` | Só as descrições com `visivel_cidadao = true` |
| `fontes` | Título, URL e página, sem repetição |
| `versao`, `aprovada_em`, `aviso` | Versão aprovada, data da aprovação e aviso |

## Estados da solicitação

| Estado (código) | Rótulo ao cidadão | Quem provoca |
| --- | --- | --- |
| `RECEBIDA` | Recebida | Cidadão (criação) |
| `EM_PROCESSAMENTO` | Em processamento | Agente, complementação ou reprocessamento |
| `AGUARDANDO_COMPLEMENTACAO` | Aguardando complementação | Agente (pendência bloqueante) |
| `ERRO_PROCESSAMENTO` | Erro de processamento | Agente (falha técnica) |
| `AGUARDANDO_REVISAO` | Aguardando revisão humana | Agente |
| `APROVADA` | Aprovada pela revisão | Revisor |
| `REPROVADA` | Reprovada pela revisão | Revisor |
| `EM_CORRECAO` | Em correção | Revisor ou analista |
| `RESPONDIDA` | Respondida | Sistema, logo após a aprovação, ao liberar a resposta |

Transições permitidas: ver o [diagrama na arquitetura](02-arquitetura.md#estados-da-solicitação). Complementação e correção
voltam ao processamento e **mantêm o histórico** (`historico_solicitacoes`).

## Relatório gerencial (RF08 e RF09)

| Estrutura | Conteúdo |
| --- | --- |
| `snapshots_indicadores` | Indicadores **congelados** no momento do pedido: filtros, período, versão das fórmulas, versão dos dados e hash SHA-256 |
| `relatorios_gerenciais` | Texto da minuta, versão, situação, autoria e vínculo com o snapshot e com a versão anterior |
| `revisoes_relatorios` | Decisão (`editar`, `aprovar`, `reprovar` ou `solicitar_correcao`), revisor, data, justificativa e versão |

**Garantia contra números inventados:** todo número presente no texto é conferido contra os valores do snapshot.
Se aparecer um número que não está lá, o texto do modelo é descartado e entra a redação determinística.
O campo `numeros_fora_do_snapshot` fica disponível para o revisor conferir. O PDF só pode ser baixado depois da aprovação.

## Dicionário de metadados do acervo

Os campos de cada documento institucional (tabela `acervo.documentos_acervo`) seguem a seção 6 do enunciado.
A descrição está em [05-acervo-e-indexacao.md](05-acervo-e-indexacao.md#campos-de-cada-documento).
