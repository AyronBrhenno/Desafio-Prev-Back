# Exemplos reais de execução

Arquivos gerados pela própria plataforma, executando os fluxos pela API sobre o **acervo real** importado do portal
MTPrev. Os usuários e as solicitações são **fictícios**. Para regenerar (com o PostgreSQL de desenvolvimento ligado):

Os arquivos desta pasta registram execuções anteriores, com a antiga separação entre analista, revisor e administrador.
Na versão acadêmica atual existem apenas **Cidadão** e **Gestor (painel)**. O gestor pode editar e aprovar em ações
separadas, sempre exigindo nova aprovação da versão atual. A antiga evidência `08-edicao-exige-segundo-revisor.json`
é histórica; o gerador atualizado produz `08-edicao-exige-nova-aprovacao.json`. O roteiro atual está na
[matriz de testes](../06-matriz-de-testes.md).

```bash
cd backend && .venv/bin/python -m pytest tests/gerar_exemplos.py --no-cov
```

| Arquivo | Conteúdo |
| --- | --- |
| `00-importacao-acervo.json` | Estatísticas da indexação do acervo curado (documentos, trechos, bloqueios por dados pessoais) |
| `01-dicionario-resposta.json` | Dicionário de resposta (RF10) gerado pelo agente para um pedido de pensão por morte |
| `02-decisao-aprovacao-individual.json` | Aprovação do revisor (versão, hash, justificativa) |
| `03-resposta-publica-ao-cidadao.json` | O que o cidadão recebe: só os campos autorizados, com fontes |
| `04-historico-da-solicitacao.json` | Linha do tempo: recebida → em processamento → aguardando revisão → aprovada → respondida |
| `05-solicitacao-com-pendencias.json` | Pedido incompleto em "Aguardando complementação", com a lista de pendências |
| `06-decisao-reprovacao-individual.json` | Reprovação com justificativa |
| `07-resposta-bloqueada-apos-reprovacao.json` | O cidadão não acessa a resposta (HTTP 404) depois da reprovação |
| `08-edicao-exige-segundo-revisor.json` | Quem editou a minuta não pode aprovar (HTTP 403); outro revisor aprova (HTTP 200) |
| `09-simulacao-previdenciaria.json` | Simulação determinística de aposentadoria com regras, fontes e aviso |
| `10-chat-tchapia.json` | Chat: orientação com fontes, consulta de protocolo e recusa de *prompt injection* |
| `11-dashboard-indicadores.json` | Indicadores, fórmulas, denominadores e versão dos dados |
| `12-dashboard-tabelas.json` | As 5 tabelas do dashboard |
| `13-dashboard-series-graficos.json` | As séries dos 5 gráficos |
| `14-minuta-relatorio-gerencial.json` | Minuta gerencial com o snapshot congelado (hash) e a checagem de números |
| `15-decisoes-relatorio-gerencial.json` | Edição pelo revisor (v2) e aprovação por outro revisor, com o histórico de versões |
| `16-auditoria-trilha-da-solicitacao.json` | Trilha de auditoria da solicitação |
| `17-auditoria-integridade.json` | Verificação da cadeia de hashes da auditoria |
| `18-agente-monitoramento.json` | Execuções, latência, falhas, tokens e custo por ferramenta |
| `19-agente-execucao-detalhada.json` | Uma execução do agente: plano, ferramentas acionadas, tempos e fontes |
| `20-agente-especificacao-peas.json` | Quadro PEAS, limites de autonomia e contratos das ferramentas |

> Os números do dashboard e do relatório refletem só as poucas solicitações fictícias criadas pelo gerador. Por isso
> os tempos aparecem como 0,00 h e a série temporal tem um único dia.
