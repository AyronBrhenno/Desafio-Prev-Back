# Como interpretar os indicadores

- Os cartões de IA somam os tokens de entrada e saída das chamadas de texto que retornaram métricas. O custo em USD é uma estimativa com as tarifas padrão por milhão de tokens de cada modelo conhecido. A estimativa usa a tarifa integral de entrada. Descontos de cache e outras condições de cobrança ficam fora do cálculo. [Preços da API da OpenAI](https://developers.openai.com/api/docs/pricing)
- A tabela de tempo e custo mostra mediana e percentil 90 por dia, origem, serviço e etapa. O tempo da orquestração do n8n pode incluir sub-workflows, e os totais incluem as etapas do fluxo. Use os tempos para comparar etapas individualmente.
- Quando não há dados de uso ou tarifa, a métrica fica em branco. A cobertura inicial inclui a geração de texto e os planejadores instrumentados. OCR e áudio quando usados entram no tempo da ferramenta da pipeline.
- A jornada agrupa os formulários do bot pelo dia em que foram iniciados e acompanha preenchimento, abertura no portal e envio. A visão expõe somente contagens.
- O acervo mostra o estado atual da indexação e a última verificação registrada. A tabela de referência separa a presença da fonte esperada da avaliação do conteúdo da resposta.


## Subir o painel local

Com o backend e seu PostgreSQL em execução no Docker, rode este comando a partir da raiz do repositório usando PowerShell 7.

```powershell
pwsh -File ./superset-tchapia/preparar.ps1
```

O script gera as credenciais no arquivo `.env` local, cria as visões de leitura e publica o painel. Acesse [TchapIA indicadores](http://localhost:8088/superset/dashboard/tchapia-indicadores/) com o usuário `tchapia_admin` e a senha da variável `SUPERSET_ADMIN_PASSWORD`.
