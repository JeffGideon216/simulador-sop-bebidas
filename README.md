# Simulador S&OP de Bebidas

Projeto de portfólio com dados **100% sintéticos** para demonstrar planejamento
integrado de demanda, oferta, estoque, capacidade, serviço e resultado
financeiro. O cenário é uma distribuidora fictícia de bebidas no Ceará, com
CDs em Fortaleza, Sobral e Juazeiro do Norte.

> Este projeto não usa dados de nenhuma empresa real. Ele foi criado para
> estudo e demonstração de método.

## Pergunta de negócio

Como equilibrar nível de serviço, estoque, capacidade e custo quando a
demanda muda por promoção, a capacidade cai ou o lead time aumenta?

## O que o simulador mostra

- Forecast com WMAPE, viés e FVA por defasagem e família.
- Diferença entre demanda pedida, faturada e entregue.
- Projeção de 26 semanas por SKU e CD.
- Balanço semanal de estoque com lead time e estoque de segurança.
- Capacidade de abastecimento e aderência ao plano.
- Transferências entre CDs.
- Abastecimento emergencial opcional.
- Fill Rate, margem perdida, capital em estoque e custo logístico.
- Ranking de SKUs/CDs por risco de ruptura e excesso.
- Recomendação executiva para a reunião de S&OP.

## Dados sintéticos

| Tabela | Grão | Uso |
|---|---|---|
| `dim_cd.csv` | CD | Centros de distribuição |
| `dim_canal.csv` | Canal | Varejo, atacado, bares/restaurantes e grandes redes |
| `dim_produto.csv` | SKU | Família, embalagem, preço, custo, margem, validade e curvas ABC/XYZ |
| `fato_demanda_semanal.csv` | Semana × CD × canal × SKU | Pedido, faturamento, entrega, cancelamento, devolução e promoção |
| `fato_forecast_mensal.csv` | Mês × CD × família × lag | Forecast estatístico, consenso e demanda real |
| `fato_promocoes.csv` | Semana × CD × família × canal | Desconto, mecânica e uplift esperado |
| `estoque_snapshot.csv` | CD × SKU | Saldo, trânsito, bloqueio, avaria, cobertura, validade e acuracidade |
| `capacidade_semanal.csv` | Semana × CD | Capacidade, lead time, lote mínimo e custos |

O histórico semanal vai de janeiro de 2024 a novembro de 2026. A simulação
projeta 26 semanas a partir de dezembro de 2026.

## Lakehouse

Os dados do simulador também são armazenados em um lakehouse local em Parquet:

```text
lakehouse/
  bronze/       fontes sintéticas com metadados de ingestão
  silver/       tipos, chaves, validações e quarentena
  gold/         dimensões, fatos, KPIs e cenários para consumo
  _metadados/   catálogo, manifesto com SHA-256 e DDL do Athena
```

Fatos temporais são particionados por `ano=AAAA/mes=MM`, padrão compatível
com Glue Data Catalog e Athena. A Gold contém ainda:

- `gold_kpi_demanda_mensal`: demanda e Fill Rate por mês, CD, família e canal;
- `gold_kpi_forecast`: WMAPE, viés e FVA por lag, CD e família;
- `gold_kpi_estoque_risco`: cobertura, valor em estoque e risco;
- `gold_cenarios_sop`: resultado dos cenários simulados;
- `dcalendario`: calendário de consumo.

O simulador lê a Gold Parquet incluída em `lakehouse/gold/`, por isso abre
diretamente no Streamlit Community Cloud sem etapa manual de geração. Os
CSVs em `dados/` são gerados localmente pelos scripts e servem como fonte de
geração e fallback de desenvolvimento.

## Como rodar

No terminal, dentro desta pasta:

Com `uv`, o ambiente sai do `pyproject.toml`:

```bash
uv sync
uv run streamlit run simulador_sop.py
```

Para regenerar os dados sintéticos e reconstruir o lakehouse local:

```bash
uv run python gerar_dados_sinteticos.py
uv run python construir_lakehouse.py
```

Sem `uv`:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run simulador_sop.py
```

No Windows PowerShell, a ativação do ambiente é:

```powershell
.venv\Scripts\Activate.ps1
```

Para regenerar os dados com a mesma semente:

```bash
python gerar_dados_sinteticos.py
```

Para conferir o upload ao S3 sem enviar nada:

```bash
python enviar_lakehouse_s3.py --bucket SEU-BUCKET --somente-limpos
```

Informe o seu bucket com `--bucket SEU-BUCKET` (ou a variável de ambiente
`SOP_BUCKET`), no prefixo `sop-bebidas/`. Região e perfil local da AWS CLI
também são parâmetros (`--regiao`, `--perfil`); nenhum bucket, perfil ou
credencial pessoal faz parte deste repositório. O upload real
só acontece com confirmação explícita:

```bash
python enviar_lakehouse_s3.py --bucket SEU-BUCKET --somente-limpos --executar
python criar_e_validar_athena_sop.py --bucket SEU-BUCKET --dry-run
python criar_e_validar_athena_sop.py --bucket SEU-BUCKET
```

Para validar o motor de cálculo (a Gold incluída em `lakehouse/gold/` vai
para o Git para o deploy; Bronze, Silver e `dados/` gerados localmente não):

```bash
python -m pytest testes -q
```

## Publicar no Streamlit Community Cloud

1. Suba esta pasta para um repositório no GitHub.
2. No Streamlit Community Cloud, escolha **Create app** e conecte o repositório.
3. Use a branch principal e o arquivo principal `simulador_sop.py`.
4. O `requirements.txt` já contém somente as dependências do dashboard.
5. Não cadastre segredos: o app publicado usa apenas a Gold sintética incluída
   em `lakehouse/gold/` e não acessa AWS.

## Método

1. A demanda base futura usa a mesma semana do ano anterior, ajustada pela
   tendência recente.
2. A projeção usa **quantidade pedida**, não quantidade entregue, para não
   aprender a ruptura histórica como se fosse demanda.
3. Cada SKU/CD tem estoque inicial, estoque em trânsito, lead time e meta de
   cobertura.
4. A reposição é limitada pela capacidade semanal do CD. Quando falta
   capacidade, a alocação prioriza curva ABC/XYZ e margem.
5. Transferências movem parte do excedente de um CD para outro com risco de
   ruptura no mesmo SKU.
6. O abastecimento emergencial é opcional e tem custo maior.
7. O resultado compara serviço, margem perdida, estoque e custo logístico
   contra o cenário base.

## Fórmulas

- **WMAPE** = soma(|forecast - demanda real|) / soma(demanda real)
- **Viés** = soma(forecast - demanda real) / soma(demanda real)
- **FVA** = WMAPE estatístico - WMAPE de consenso
- **Fill Rate** = quantidade atendida / quantidade pedida
- **Cobertura em dias** = estoque disponível / demanda média diária
- **Aderência ao plano** = reposição aprovada / reposição planejada
- **Saldo final** = saldo inicial + chegadas + transferências recebidas
  - transferências enviadas - atendimento - perdas

## Cenários para demonstrar

1. **Base:** demanda e capacidade sem choque.
2. **Promoção +20%:** testa se comercial pode prometer o uplift sem romper.
3. **Capacidade -15%:** mostra quando o problema deixa de ser forecast e vira oferta.
4. **Lead time de 3 semanas:** evidencia a necessidade de antecipação e segurança.
5. **Promoção + capacidade -15%:** força uma decisão entre serviço, custo emergencial e revisão da promessa.

## Como apresentar em entrevista

> Construí uma simulação de S&OP com dados sintéticos de bebidas para conectar
> minha experiência em inventário ao planejamento integrado. O modelo separa
> demanda pedida de venda entregue, mede WMAPE, viés e FVA, projeta estoque por
> SKU/CD e testa cenários de promoção, capacidade e lead time. A saída não é só
> um forecast: é uma recomendação com impacto em Fill Rate, margem perdida,
> capital em estoque e custo logístico.

## Exercícios para dominar sem depender de IA

1. Antes de rodar cada cenário, escreva sua hipótese: o que deve acontecer com
   Fill Rate, estoque e custo?
2. Explique por que WMAPE baixo com viés positivo ainda pode gerar excesso.
3. Encontre uma família em que o ajuste comercial piora o forecast e proponha
   uma regra de governança.
4. Compare aumentar estoque de segurança para 14 dias contra permitir
   abastecimento emergencial. Qual decisão protege mais margem por real gasto?
5. Escolha os cinco SKUs de maior margem perdida e monte um plano de ação por
   responsável: Demanda, Comercial, Logística, Industrial e Financeiro.

## Limitações

- Dados sintéticos não representam uma operação real.
- A capacidade é agregada por CD, sem roteirização detalhada de frota.
- A perda por validade é uma aproximação por cobertura e prazo restante.
- O baseline sazonal é intencionalmente explicável; modelos de machine
  learning podem ser comparados depois, sempre contra esse baseline.
