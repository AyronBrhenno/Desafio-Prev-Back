# Consulta do robô ao Banco Central

Durante o ensaio, o endpoint Olinda/IFDATA retornou HTTP 500 para 12/2026, 09/2026 e 06/2026. A listagem de relatórios e os metadados ainda respondiam, mas os endpoints de cadastro/valores falhavam. O último ranking salvo foi mantido e o aviso de falha continuou visível.

O robô foi atualizado para consultar primeiro os arquivos JSON usados pelo **próprio portal oficial IF.data**:

- Catálogo: `https://www3.bcb.gov.br/ifdata/rest/relatorios2025a2030`.
- Arquivos publicados: `https://www3.bcb.gov.br/ifdata/rest/arquivos?nomeArquivo=...`.
- Olinda continua como alternativa caso o portal falhe. Não há dados de terceiros ou ranking inventado nessa recuperação.

A data-base vem do catálogo publicado, não de tentativa de um trimestre em curso. Os IDs lógicos (`lid`) e áreas são resolvidos pelos metadados oficiais. Os valores mantêm as unidades originais; percentuais não são multiplicados ou divididos arbitrariamente. O filtro de bancos usa a categoria da instituição líder, preservando a exclusão de conglomerados liderados por financeiras, DTVMs e instituições de pagamento. As fórmulas e pesos do ranking foram preservados.

Testes independentes: `test_ifdata_portal.py` e `test_robo_bancos.py`. São verificados mapeamento de IDs, unidades, escopo da líder, datas publicadas, recuperação de HTTP 500 e recusa de arquivos/valores inválidos. O teste HTTP real é reproduzível:

```bash
cd backend
.venv/bin/python scripts/verificar_robo_bcb.py
```

O resultado vai para [`evidencias/bcb-consulta-real.json`](evidencias/bcb-consulta-real.json), com início/fim, erro, data-base, quantidade, origem/canal e horário do ranking recém-gerado. Um snapshot anterior não é apresentado como nova consulta bem-sucedida. A Selic/IPCA são contexto opcional; uma falha no SGS não substitui os indicadores por números inventados.

Referências oficiais: [portal IF.data](https://www3.bcb.gov.br/ifdata/) e [catálogo de dados do BCB](https://dadosabertos.bcb.gov.br/dataset/ifdata---dados-selecionados-de-instituies-financeiras).

## Horário da consulta

O instante de conclusão é lido do relógio real no backend e armazenado em UTC. A tela converte para `America/Cuiaba` e identifica o fuso. `12:12 UTC` corresponde a `08:12` em Cuiabá; há testes dessa conversão e da virada do dia. Os serviços Docker usam o fuso de Cuiabá, e o banco mantém UTC. O horário indica quando a coleta terminou, não é um relógio que avança após carregar o ranking.

No diagnóstico foi identificado um registro com horário futuro em relação ao relógio atual do host/servidor. Após conferir esses relógios, uma nova consulta real gravou `12:13 UTC`, exibido como `08:13` local. O histórico não foi retroativamente reescrito para simular outro horário.
