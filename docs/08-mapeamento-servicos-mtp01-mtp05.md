# Mapeamento de serviços — MTP01–MTP10 (oficial) → MTP01–MTP05 (escopo refatorado)

Este documento garante a **rastreabilidade acadêmica** entre o catálogo oficial da situação-problema
(`MTPrev_situacao_problema.pdf`, serviços MTP01–MTP10) e o escopo refatorado do protótipo **MTPrev
Inteligente**, especializado em aposentadoria, com **exatamente cinco serviços (MTP01–MTP05)**.

A fonte de verdade do catálogo é [`data/catalogo/servicos.json`](../data/catalogo/servicos.json), onde
cada serviço carrega o campo `codigo_original`. A alteração dos códigos já existentes em banco é feita pela
migration [`0003_catalogo_5_servicos.py`](../alembic/versions/0003_catalogo_5_servicos.py).

## Serviços mantidos (de↔para)

| Novo código | Serviço (novo) | Código original | Serviço original | Observação |
|---|---|---|---|---|
| **MTP01** | Aposentadoria | MTP01 | Aposentadoria | Mantido sem alteração de código. |
| **MTP02** | Simulação previdenciária | MTP02 | Simulação previdenciária | Mantido. Motor determinístico em `app/rules/aposentadoria.py`. |
| **MTP03** | Averbação | MTP04 | Averbação | Renumerado. A CTC passa a ser **documentação de apoio** (ver abaixo). |
| **MTP04** | Análise documental | MTP09 | Documentação previdenciária | Renumerado e ampliado (extração, OCR, classificação, checklist). Confere contra o serviço de referência (MTP01 ou MTP03). |
| **MTP05** | Consulta de protocolo | MTP10 | Andamento de solicitação | Renumerado. Não gera protocolo próprio. |

## Serviços removidos do escopo ativo (arquivados)

Removidos do catálogo ativo conforme o prompt mestre. Os registros históricos **não são apagados**: a
migration arquiva os códigos como `ARQ-*` e marca os serviços como `indisponivel` (preservação para
auditoria — RF04/RF12). Novos bancos, semeados a partir do catálogo de 5 serviços, simplesmente não os criam.

| Código original | Serviço original | Destino | Justificativa |
|---|---|---|---|
| MTP03 | Pensão por morte | `ARQ-MTP03` | Fora do foco em aposentadoria do servidor. |
| MTP05 | Certidão de Tempo de Contribuição (CTC) | `ARQ-MTP05` | Rebaixado a **documentação de apoio da Averbação (MTP03)**, não serviço independente. |
| MTP06 | Prova de vida | `ARQ-MTP06` | Fora do escopo. |
| MTP07 | Censo previdenciário | `ARQ-MTP07` | Fora do escopo. |
| MTP08 | Revisão de benefício | `ARQ-MTP08` | Fora do escopo. |

## Mapa técnico de remapeamento (migration 0003)

Colunas remapeadas, com fase temporária na coluna única `servicos.codigo` para evitar colisões:

- `operacional.solicitacoes.categoria`
- `operacional.solicitacoes.categoria_sugerida`
- `operacional.mensagens.servico_codigo`
- `operacional.servicos.codigo` (UNIQUE — remap em duas fases `TMP::<cod>`)
- `acervo.documentos_acervo.servicos_relacionados` (array, remap por elemento)

```
MTP04 → MTP03    MTP03 → ARQ-MTP03
MTP09 → MTP04    MTP05 → ARQ-MTP05
MTP10 → MTP05    MTP06 → ARQ-MTP06
MTP01 → MTP01    MTP07 → ARQ-MTP07
MTP02 → MTP02    MTP08 → ARQ-MTP08
```

## Nota sobre códigos de regras

Os códigos de regra de negócio do serviço de Averbação foram renumerados de `R04-*` para `R03-*` e os da
Análise documental de `R09-*` para `R04-*`, acompanhando a nova numeração do serviço. Os códigos de regra de
MTP01 (`R01-*`), MTP02 (`R02-*`) e Consulta de protocolo (`R05-*`) seguem a numeração do respectivo serviço.
