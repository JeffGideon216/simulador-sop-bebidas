-- Simulador S&OP de Bebidas — primeiras análises no Athena
-- Banco: sop_bebidas_gold
-- Rode um bloco por vez. Antes de cada consulta, escreva sua hipótese.

-- 0) Validação rápida das tabelas principais
SELECT 'fato_demanda_semanal' AS tabela, COUNT(*) AS linhas
FROM sop_bebidas_gold.fato_demanda_semanal
UNION ALL
SELECT 'fato_forecast_mensal', COUNT(*)
FROM sop_bebidas_gold.fato_forecast_mensal
UNION ALL
SELECT 'gold_kpi_estoque_risco', COUNT(*)
FROM sop_bebidas_gold.gold_kpi_estoque_risco
UNION ALL
SELECT 'gold_cenarios_sop', COUNT(*)
FROM sop_bebidas_gold.gold_cenarios_sop;

-- 1) Onde o serviço está pior? Fill Rate ponderado por CD e família
-- Hipótese para escrever antes: qual CD/família você espera no pior resultado?
SELECT
    id_cd,
    familia,
    SUM(demanda_pedida_caixas) AS demanda_pedida,
    SUM(demanda_entregue_caixas) AS demanda_entregue,
    SUM(demanda_pedida_caixas - demanda_entregue_caixas) AS faltante_caixas,
    1.0 * SUM(demanda_entregue_caixas) / NULLIF(SUM(demanda_pedida_caixas), 0) AS fill_rate
FROM sop_bebidas_gold.gold_kpi_demanda_mensal
GROUP BY id_cd, familia
ORDER BY fill_rate ASC;

-- 2) O problema é tendência, sazonalidade ou um mês específico?
SELECT
    mes_referencia,
    SUM(demanda_pedida_caixas) AS demanda_pedida,
    SUM(demanda_entregue_caixas) AS demanda_entregue,
    1.0 * SUM(demanda_entregue_caixas) / NULLIF(SUM(demanda_pedida_caixas), 0) AS fill_rate,
    SUM(semanas_promocao) AS semanas_promocao
FROM sop_bebidas_gold.gold_kpi_demanda_mensal
GROUP BY mes_referencia
ORDER BY mes_referencia;

-- 3) O forecast melhora quando chega mais perto do mês?
-- WMAPE menor é melhor. Viés positivo = previsão acima do real.
-- Viés negativo = previsão abaixo do real. FVA positivo = consenso ajudou.
SELECT
    lag_meses,
    SUM(demanda_real_caixas) AS demanda_real,
    SUM(wmape_estatistico * demanda_real_caixas) / SUM(demanda_real_caixas) AS wmape_estatistico,
    SUM(wmape_consenso * demanda_real_caixas) / SUM(demanda_real_caixas) AS wmape_consenso,
    SUM(vies_consenso * demanda_real_caixas) / SUM(demanda_real_caixas) AS vies_consenso,
    SUM(fva_pp * demanda_real_caixas) / SUM(demanda_real_caixas) AS fva_pp
FROM sop_bebidas_gold.gold_kpi_forecast
GROUP BY lag_meses
ORDER BY lag_meses;

-- 4) Quais famílias/CDs têm o pior forecast no lag de 1 mês?
SELECT
    id_cd,
    familia,
    demanda_real_caixas,
    wmape_estatistico,
    wmape_consenso,
    vies_consenso,
    fva_pp
FROM sop_bebidas_gold.gold_kpi_forecast
WHERE lag_meses = 1
ORDER BY wmape_consenso DESC;

-- 5) Promoção aumenta demanda, mas derruba o atendimento?
-- Atenção: isto é comparação observacional, não prova causal isolada.
SELECT
    familia,
    promocao,
    COUNT(*) AS registros,
    AVG(qtd_pedida_caixas) AS demanda_media_semanal,
    1.0 * SUM(qtd_entregue_caixas) / NULLIF(SUM(qtd_pedida_caixas), 0) AS fill_rate,
    AVG(desconto_pct) AS desconto_medio
FROM sop_bebidas_gold.fato_demanda_semanal
GROUP BY familia, promocao
ORDER BY familia, promocao;

-- 6) Onde está o dinheiro parado ou em risco no estoque?
SELECT
    risco_estoque,
    COUNT(*) AS posicoes_sku_cd,
    SUM(valor_estoque_disponivel) AS valor_estoque,
    AVG(cobertura_dias) AS cobertura_media_dias,
    AVG(acuracidade_pct) AS acuracidade_media
FROM sop_bebidas_gold.gold_kpi_estoque_risco
GROUP BY risco_estoque
ORDER BY valor_estoque DESC;

-- 7) Top 20 posições para ação imediata
SELECT
    e.id_cd,
    e.sku,
    p.descricao,
    e.familia,
    p.curva_abc,
    p.curva_xyz,
    e.risco_estoque,
    e.estoque_disponivel_caixas,
    e.cobertura_dias,
    e.dias_para_vencer,
    e.valor_estoque_disponivel
FROM sop_bebidas_gold.gold_kpi_estoque_risco e
JOIN sop_bebidas_gold.dim_produto p
  ON p.sku = e.sku
WHERE e.risco_estoque <> 'Normal'
ORDER BY e.valor_estoque_disponivel DESC
LIMIT 20;

-- 8) Serviço e margem potencial por curva ABC/XYZ
-- margem_potencial_faltante é uma estimativa simples:
-- caixas faltantes x (preço - custo) do cadastro.
SELECT
    p.curva_abc,
    p.curva_xyz,
    SUM(d.qtd_pedida_caixas) AS demanda_pedida,
    SUM(d.qtd_entregue_caixas) AS demanda_entregue,
    1.0 * SUM(d.qtd_entregue_caixas) / NULLIF(SUM(d.qtd_pedida_caixas), 0) AS fill_rate,
    SUM((d.qtd_pedida_caixas - d.qtd_entregue_caixas) * (p.preco_caixa - p.custo_caixa))
        AS margem_potencial_faltante
FROM sop_bebidas_gold.fato_demanda_semanal d
JOIN sop_bebidas_gold.dim_produto p
  ON p.sku = d.sku
GROUP BY p.curva_abc, p.curva_xyz
ORDER BY margem_potencial_faltante DESC;

-- 9) Qual cenário protege serviço sem explodir custo e estoque?
SELECT
    cenario,
    demanda_caixas,
    fill_rate,
    margem_perdida,
    estoque_medio_valor,
    custo_logistico,
    aderencia_plano,
    utilizacao_capacidade_media,
    skus_com_ruptura
FROM sop_bebidas_gold.gold_cenarios_sop
ORDER BY fill_rate DESC;

-- 10) Capacidade futura por CD
SELECT
    id_cd,
    MIN(semana) AS primeira_semana,
    MAX(semana) AS ultima_semana,
    AVG(capacidade_abastecimento_caixas) AS capacidade_media_semanal,
    MIN(capacidade_abastecimento_caixas) AS capacidade_minima,
    MAX(capacidade_abastecimento_caixas) AS capacidade_maxima,
    AVG(lead_time_dias_base) AS lead_time_medio_dias
FROM sop_bebidas_gold.capacidade_semanal
GROUP BY id_cd
ORDER BY id_cd;
