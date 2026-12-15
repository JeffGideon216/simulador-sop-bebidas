# Dicionário de dados — Simulador S&OP de Bebidas

Todos os dados são sintéticos e gerados por `gerar_dados_sinteticos.py` com
semente fixa. A unidade principal de volume é **caixa**.

## Dimensões

### `dim_cd.csv`
- `id_cd`: código do centro de distribuição.
- `nome_cd`, `cidade`: identificação fictícia do CD.
- `capacidade_semanal_caixas`: capacidade nominal de abastecimento.

### `dim_canal.csv`
- `id_canal`, `nome_canal`: canal de venda.
- `participacao`: participação média usada na geração da demanda.

### `dim_produto.csv`
- `sku`, `descricao`, `familia`, `sabor`, `embalagem`.
- `litros_por_caixa`: volume físico aproximado.
- `preco_caixa`, `custo_caixa`, `margem_pct`.
- `validade_dias`: vida útil total do produto.
- `popularidade`: fator sintético de giro.
- `curva_abc`, `curva_xyz`: importância e variabilidade.

## Fatos

### `fato_demanda_semanal.csv`
Grão: semana × CD × canal × SKU.

- `qtd_pedida_caixas`: demanda solicitada; é a melhor aproximação da demanda real.
- `qtd_faturada_caixas`: parte do pedido que virou faturamento.
- `qtd_entregue_caixas`: parte efetivamente entregue.
- `qtd_cancelada_caixas`, `qtd_devolvida_caixas`.
- `promocao`, `desconto_pct`, `preco_realizado_caixa`.

Regra de leitura: venda entregue pode ser menor que demanda por ruptura.
Usar apenas venda para treinar forecast ensina o modelo a repetir a falta.

### `fato_forecast_mensal.csv`
Grão: mês de referência × CD × família × defasagem.

- `data_geracao_forecast`: quando a previsão foi feita.
- `lag_meses`: antecedência da previsão.
- `forecast_estatistico_caixas`: baseline estatístico.
- `forecast_consenso_caixas`: forecast após ajuste comercial/S&OP.
- `demanda_real_caixas`: demanda pedida observada.

### `fato_promocoes.csv`
Grão: semana × CD × família × canal.

- `desconto_pct`, `uplift_esperado_pct`, `mecanica`.

### `estoque_snapshot.csv`
Grão: CD × SKU na data do snapshot.

- `estoque_disponivel_caixas`: saldo utilizável.
- `estoque_transito_caixas`: entrada já a caminho.
- `estoque_bloqueado_caixas`, `estoque_avariado_caixas`.
- `cobertura_dias`: dias de demanda média cobertos pelo saldo.
- `dias_para_vencer`, `validade_dias`.
- `acuracidade_pct`: qualidade do registro de estoque.

### `capacidade_semanal.csv`
Grão: semana futura × CD.

- `capacidade_abastecimento_caixas`.
- `lead_time_dias_base`, `lote_minimo_caixas`.
- `custo_frete_caixa`, `custo_armazenagem_caixa_semana`.
