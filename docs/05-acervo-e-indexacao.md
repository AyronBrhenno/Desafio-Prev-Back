# 5. Acervo documental e instruções de indexação

## Origem

Todo o acervo vem do portal oficial **<https://www.mtprev.mt.gov.br>**, coletado em dezembro de 2026. Nenhuma
área restrita (Portal do Segurado) foi acessada.

| Etapa | Script | Resultado |
| --- | --- | --- |
| 1. Coleta | [`scripts/crawl_mtprev.py`](../scripts/crawl_mtprev.py) | 4.272 páginas (`dados/paginas/`) e 3.861 arquivos originais (`documentos_originais/`) |
| 2. Extração de texto | [`scripts/extrair_texto.py`](../scripts/extrair_texto.py) | 3.472 textos (`dados/texto/`); 334 sem texto (escaneados, precisam de OCR); 55 com erro (PDFs com senha) |
| 3. Classificação | [`scripts/classificar_documentos.py`](../scripts/classificar_documentos.py) | Grupos, subgrupos, tipo documental, ano e duplicatas por MD5 → [`dados/classificacao_documentos.xlsx`](../dados/classificacao_documentos.xlsx) |
| 4. Separação por serviço | [`scripts/servicos_mtp.py`](../scripts/servicos_mtp.py) (critérios, usados pela classificação) | 344 documentos ligados aos serviços MTP01–MTP10 em `documentos_mtp/` (relevância alta 97, média 142, baixa 105), com [`manifesto.csv`](../documentos_mtp/manifesto.csv) |
| 5. Importação curada para o RAG | [`backend/scripts/importar_acervo.py`](../scripts/importar_acervo.py) | **140 documentos** registrados, **135 autorizados** e **1.361 trechos** indexados ([inventário](inventario_acervo.csv)) |

## Acervo curado (o que o RAG usa)

O perfil `curado` seleciona as fontes citadas no catálogo de serviços e as páginas e documentos sobre os temas
atendidos (aposentadoria, pensão, averbação, CTC, censo, prova de vida e requerimentos). Licitações, diários
oficiais e demonstrativos financeiros ficam de fora.

| Tipo | Quantidade | Exemplos |
| --- | --- | --- |
| Documento institucional | 52 | Manual de Revisão do Benefício Pensão por Morte, Termo de Ciência Pensão |
| Página institucional | 33 | Regras de Pensão por Morte, Averbação de Tempo de Contribuição, CTC |
| Normativo (lei, decreto, portaria) | 19 | Portaria nº 080/2020/MTPREV (Censo Cadastral) |
| Formulário | 15 | Requerimento de Pensão, Requerimento Padrão |
| Manual | 7 | Passo a passo de averbação, tutoriais do Censo |
| Cartilha | 6 | Cartilha MTPrev — Regras de Aposentadoria e Pensão por Morte (12/02/2026) |
| Perguntas frequentes | 4 | FAQ do Censo |
| Edital / checklist | 4 | Checklist de pensão para ex-cônjuge |

| Situação | Quantidade | Uso |
| --- | --- | --- |
| `vigente` | 131 | Respostas sobre procedimentos atuais |
| `substituido` | 3 | Versões antigas da Cartilha: só na consulta histórica, sinalizadas |
| `historico` | 6 | Materiais de censos anteriores (2020, 2023, 2025): só na consulta histórica |
| `nao_autorizado` (dados pessoais) | 5 | Texto mascarado, **sem indexação** |

Documentos revogados, substituídos ou históricos **não** fundamentam respostas sobre procedimentos atuais. Eles
só aparecem quando o usuário pede a consulta histórica, e a resposta deixa isso explícito (regra RN08).

## Campos de cada documento

O mapeamento segue a tabela da seção 6 do enunciado (coluna → campo em `acervo.documentos_acervo` e no
[inventário CSV](inventario_acervo.csv)):

| Campo do enunciado | Campo | Preenchimento |
| --- | --- | --- |
| Identificador | `identificador` | `PAG-…` (página) ou `DOC-…` (arquivo), estável entre importações |
| Título | `titulo` | Título da página ou do arquivo; para as fontes do catálogo, o título oficial |
| Órgão | `orgao` | Mato Grosso Previdência — MTPrev |
| Tipo | `tipo_documental` | Classificação por palavras-chave (tabela acima) |
| Formato | `formato` | `html`, `pdf`, `docx`, `xlsx` … |
| URL | `url`, `pagina_origem` | Endereço do arquivo e página do portal onde ele foi encontrado |
| Data de publicação | `data_publicacao` | **Não extraída automaticamente** (ver limitações). O ano e a versão aparecem em `versao` quando constam no nome |
| Data de acesso | `data_acesso` | Data da coleta |
| Versão | `versao_rotulo` + tabela `versoes_documentos` | Rótulo (ex.: "Censo 2023") e versão técnica por hash do texto |
| Vigência | `situacao_vigencia`, `vigencia_inicio`, `vigencia_fim` | Situação obrigatória; datas quando conhecidas |
| Serviços relacionados | `servicos_relacionados` | Códigos MTP01–MTP10 |
| Finalidade | `finalidade` | Como o documento é usado na aplicação |
| *(adicionais)* | `status_autorizacao`, `contem_dados_pessoais`, `ativo`, `motivo_desativacao` | Controle de uso no RAG |

## Pipeline de indexação (RF05)

```text
texto extraído ("[página N]" preservado)
 → verificação de dados pessoais (CPF válido / lista nominal → não autorizado, mascarado, não indexado)
 → nova versão somente se o hash do texto mudou (a anterior fica atual=False)
 → segmentação em chunks com sobreposição, preservando página e seção
 → exclusão de chunks com padrão de prompt injection
 → embeddings (único por chunk+modelo) → pgvector (índice HNSW, cosseno)
 → tsvector em português (busca textual)
```

**Recuperação:** busca híbrida (similaridade vetorial + busca textual) combinada por *Reciprocal Rank Fusion*. Os
filtros de autorização, atividade, vigência e dados pessoais são aplicados **no SQL**, então um documento excluído nunca
retorna. Se o melhor trecho fica abaixo de `RAG_SCORE_MINIMO`, a evidência é considerada insuficiente e o caso vai
para revisão humana.

**Geração:** no modo extrativo (padrão), o texto reproduz trechos literais com a citação. No modo LLM, o texto é
gerado só a partir dos trechos recuperados, delimitados como conteúdo não confiável, e a saída é validada. Se for
inválida, o sistema volta ao modo extrativo ou encaminha ao revisor.

## Como indexar

Com o banco ligado (ver o [README](../../README.md#como-executar-a-plataforma-mtprev-digital)):

```bash
cd backend

# Acervo curado (recomendado). Idempotente: pode rodar de novo sem duplicar.
.venv/bin/python -m scripts.importar_acervo --perfil curado

# Todo o material extraído (inclui temas fora do escopo do atendimento)
.venv/bin/python -m scripts.importar_acervo --perfil completo

# Ou junto com o seed inicial
.venv/bin/python -m scripts.seed --acervo       # no Docker: SEED_ACERVO=true
```

**Manutenção pelo painel do Gestor** (perfil Gestor, rotas `/api/v1/acervo`):

| Ação | Efeito |
| --- | --- |
| Cadastrar documento | Registra os metadados com status `pendente`; o documento não é usado até ser autorizado |
| Autorizar / atualizar metadados | Muda vigência, serviços e autorização. Documento com dados pessoais **não pode** ser autorizado |
| Indexar | (Re)indexa a versão atual sem duplicar |
| Desativar / excluir | Sai imediatamente da busca, com motivo registrado na auditoria |
| Testar busca | Mostra os trechos e as pontuações que o RAG recuperaria |

**Ao trocar o provedor de embeddings** (`EMBEDDINGS_PROVEDOR`), rode a importação de novo. Os embeddings são únicos por
modelo, então os vetores antigos não se misturam com os novos.

## Atualização do acervo

1. Rode a coleta de novo (`crawl_mtprev.py` é retomável) e a extração.
2. Rode `importar_acervo --perfil curado`. Documentos com texto novo ganham nova versão, os iguais são ignorados e os que saíram do perfil são desativados.
3. Revise no painel os documentos marcados com dados pessoais e a vigência dos novos materiais.
