import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modelo_sop import (  # noqa: E402
    ParametrosCenario,
    carregar_dados,
    metricas_forecast,
    resumo_historico,
    simular_cenario,
)

DADOS = carregar_dados()


def test_dados_sinteticos_completos():
    assert len(DADOS["cds"]) == 3
    assert len(DADOS["produtos"]) == 60
    assert len(DADOS["demanda"]) > 100_000
    assert DADOS["demanda"]["qtd_pedida_caixas"].sum() > DADOS["demanda"]["qtd_entregue_caixas"].sum()


def test_metricas_forecast_validas():
    metricas = metricas_forecast(DADOS["forecast"])
    assert metricas["lag_meses"].tolist() == [1, 2, 3]
    assert metricas["wmape_consenso"].between(0, 1).all()
    assert metricas["vies_consenso"].between(-1, 1).all()


def test_historico_fill_rate():
    resumo = resumo_historico(DADOS["demanda"])
    assert 0.85 < resumo["fill_rate"] < 0.98


def test_cenario_base_sem_estoque_negativo():
    resultado = simular_cenario(DADOS, ParametrosCenario())
    detalhe = resultado["detalhe"]
    assert (detalhe["estoque_final_caixas"] >= -1e-9).all()
    assert (detalhe["atendida_caixas"] <= detalhe["demanda_caixas"] + 1e-9).all()
    assert 0.90 < resultado["resumo"]["fill_rate"] < 0.99


def test_promocao_e_capacidade_pioram_servico():
    base = simular_cenario(DADOS, ParametrosCenario())["resumo"]
    choque = simular_cenario(
        DADOS,
        ParametrosCenario(uplift_promocao_pct=0.20, variacao_capacidade_pct=-0.15),
    )["resumo"]
    assert choque["fill_rate"] < base["fill_rate"]
    assert choque["margem_perdida"] > base["margem_perdida"]


def test_emergencial_melhora_servico_e_aumenta_custo():
    sem = simular_cenario(
        DADOS,
        ParametrosCenario(uplift_promocao_pct=0.20, variacao_capacidade_pct=-0.15),
    )["resumo"]
    com = simular_cenario(
        DADOS,
        ParametrosCenario(
            uplift_promocao_pct=0.20,
            variacao_capacidade_pct=-0.15,
            abastecimento_emergencial=True,
        ),
    )["resumo"]
    assert com["fill_rate"] > sem["fill_rate"]
    assert com["custo_logistico"] > sem["custo_logistico"]


def test_lakehouse_gold_reconcilia_com_csv():
    from pathlib import Path
    import json

    base = Path(__file__).resolve().parents[1]
    catalogo = json.loads((base / "lakehouse/_metadados/catalogo_lakehouse.json").read_text())
    assert catalogo["formato"] == "Apache Parquet"
    assert all(valor == 0 for valor in catalogo["quarentena"].values())

    gold = carregar_dados(fonte="lakehouse")
    csv = carregar_dados(fonte="csv")
    for chave in csv:
        assert len(gold[chave]) == len(csv[chave])
    assert gold["demanda"]["qtd_pedida_caixas"].sum() == csv["demanda"]["qtd_pedida_caixas"].sum()
    assert (base / "lakehouse/gold/fato_demanda_semanal/ano=2026/mes=11/dados.parquet").exists()
    assert (base / "lakehouse/_metadados/criar_tabelas_athena.sql").exists()
