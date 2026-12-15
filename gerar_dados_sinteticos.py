"""Gera dados 100% sintéticos para o Simulador S&OP de Bebidas.

Cenário fictício: distribuidora de bebidas no Ceará, com 3 CDs, 60 SKUs,
4 canais, histórico semanal, versões de forecast, estoque, capacidade,
promoções e custos. Nenhum dado real de empresa é utilizado.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SEED = 42
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "dados"

CDS = pd.DataFrame(
    [
        {"id_cd": "CD-FOR", "nome_cd": "CD Fortaleza", "cidade": "Fortaleza", "escala_demanda": 1.00, "capacidade_semanal_caixas": 28_500},
        {"id_cd": "CD-SOB", "nome_cd": "CD Sobral", "cidade": "Sobral", "escala_demanda": 0.46, "capacidade_semanal_caixas": 13_500},
        {"id_cd": "CD-JUA", "nome_cd": "CD Juazeiro do Norte", "cidade": "Juazeiro do Norte", "escala_demanda": 0.58, "capacidade_semanal_caixas": 17_000},
    ]
)

CANAIS = pd.DataFrame(
    [
        {"id_canal": "VAREJO", "nome_canal": "Varejo", "participacao": 0.42},
        {"id_canal": "ATACADO", "nome_canal": "Atacado", "participacao": 0.27},
        {"id_canal": "BARES_RESTAURANTES", "nome_canal": "Bares e restaurantes", "participacao": 0.21},
        {"id_canal": "GRANDES_REDES", "nome_canal": "Grandes redes", "participacao": 0.10},
    ]
)

FAMILIAS = {
    "Refrigerante": {"skus": 18, "preco": 54.0, "margem": 0.31, "validade_dias": 180, "sazonalidade": 0.28},
    "Suco": {"skus": 10, "preco": 46.0, "margem": 0.34, "validade_dias": 150, "sazonalidade": 0.22},
    "Água": {"skus": 8, "preco": 24.0, "margem": 0.26, "validade_dias": 365, "sazonalidade": 0.34},
    "Energético": {"skus": 8, "preco": 118.0, "margem": 0.42, "validade_dias": 270, "sazonalidade": 0.18},
    "Chá gelado": {"skus": 8, "preco": 52.0, "margem": 0.36, "validade_dias": 180, "sazonalidade": 0.24},
    "Isotônico": {"skus": 8, "preco": 68.0, "margem": 0.38, "validade_dias": 240, "sazonalidade": 0.30},
}

SABORES = ["Original", "Limão", "Laranja", "Uva", "Guaraná", "Maracujá", "Morango", "Tangerina", "Abacaxi", "Zero"]
EMBALAGENS = ["PET 2L", "PET 1L", "Lata 350ml", "Garrafa 600ml", "Pack 6x350ml"]


def criar_produtos(rng: np.random.Generator) -> pd.DataFrame:
    linhas = []
    contador = 1
    for familia, cfg in FAMILIAS.items():
        for i in range(cfg["skus"]):
            preco = cfg["preco"] * rng.uniform(0.82, 1.22)
            margem = np.clip(rng.normal(cfg["margem"], 0.035), 0.16, 0.55)
            popularidade = rng.lognormal(mean=0.0, sigma=0.62)
            linhas.append(
                {
                    "sku": f"BEB-{contador:03d}",
                    "descricao": f"{familia} {SABORES[i % len(SABORES)]} {EMBALAGENS[i % len(EMBALAGENS)]}",
                    "familia": familia,
                    "sabor": SABORES[i % len(SABORES)],
                    "embalagem": EMBALAGENS[i % len(EMBALAGENS)],
                    "litros_por_caixa": round(float(rng.choice([6, 8, 9, 12, 16, 24])), 1),
                    "preco_caixa": round(float(preco), 2),
                    "custo_caixa": round(float(preco * (1 - margem)), 2),
                    "margem_pct": round(float(margem), 4),
                    "validade_dias": int(cfg["validade_dias"] + rng.integers(-20, 21)),
                    "popularidade": round(float(popularidade), 4),
                    "curva_abc": "A" if popularidade > 1.25 else "B" if popularidade > 0.72 else "C",
                    "curva_xyz": rng.choice(["X", "Y", "Z"], p=[0.48, 0.34, 0.18]),
                }
            )
            contador += 1
    return pd.DataFrame(linhas)


def fator_sazonal(data: pd.Timestamp, familia: str) -> float:
    amplitude = FAMILIAS[familia]["sazonalidade"]
    # Pico no verão/férias e vale no meio do ano; pequeno reforço em junho.
    anual = 1 + amplitude * np.cos(2 * np.pi * (data.dayofyear - 15) / 365.25)
    sao_joao = 1.10 if data.month == 6 else 1.0
    carnaval = 1.16 if data.month == 2 and data.day <= 21 else 1.0
    festas = 1.18 if data.month == 12 and data.day >= 8 else 1.0
    return float(anual * sao_joao * carnaval * festas)


def gerar_historico(produtos: pd.DataFrame, rng: np.random.Generator) -> tuple[pd.DataFrame, pd.DataFrame]:
    semanas = pd.date_range("2024-01-01", "2026-11-30", freq="W-MON")
    promocoes = []
    demanda = []

    # Promoções planejadas por família/CD/canal em algumas semanas.
    promo_lookup: dict[tuple[pd.Timestamp, str, str, str], dict] = {}
    for semana in semanas:
        for _, cd in CDS.iterrows():
            for familia in FAMILIAS:
                if rng.random() < 0.10:
                    canal = rng.choice(CANAIS["id_canal"], p=CANAIS["participacao"])
                    desconto = float(rng.choice([0.05, 0.08, 0.10, 0.12, 0.15]))
                    uplift = float(np.clip(desconto * rng.uniform(1.5, 2.4), 0.06, 0.38))
                    registro = {
                        "semana": semana,
                        "id_cd": cd["id_cd"],
                        "familia": familia,
                        "id_canal": canal,
                        "desconto_pct": desconto,
                        "uplift_esperado_pct": uplift,
                        "mecanica": rng.choice(["Preço promocional", "Leve mais, pague menos", "Combo", "Campanha canal"]),
                    }
                    promocoes.append(registro)
                    promo_lookup[(semana, cd["id_cd"], familia, canal)] = registro

    for idx_semana, semana in enumerate(semanas):
        tendencia = 1 + 0.00055 * idx_semana
        choque_mercado = rng.normal(1.0, 0.035)
        for _, cd in CDS.iterrows():
            # Disponibilidade operacional varia; em algumas semanas gera ruptura.
            disponibilidade_cd = np.clip(rng.normal(0.965, 0.035), 0.82, 1.0)
            for _, produto in produtos.iterrows():
                base = 310 * produto["popularidade"] * cd["escala_demanda"]
                esperado_total = (
                    base
                    * tendencia
                    * choque_mercado
                    * fator_sazonal(semana, produto["familia"])
                )
                for _, canal in CANAIS.iterrows():
                    promo = promo_lookup.get((semana, cd["id_cd"], produto["familia"], canal["id_canal"]))
                    uplift = promo["uplift_esperado_pct"] if promo else 0.0
                    esperado = esperado_total * canal["participacao"] * (1 + uplift)
                    ruido = rng.lognormal(mean=-0.5 * 0.16**2, sigma=0.16)
                    qtd_pedida = max(0, int(round(esperado * ruido)))

                    # A venda observada é censurada pela disponibilidade: demanda != venda.
                    disponibilidade_sku = np.clip(
                        rng.normal(disponibilidade_cd, 0.045), 0.55, 1.0
                    )
                    qtd_atendida = int(round(qtd_pedida * disponibilidade_sku))
                    cancelada = int(round(qtd_atendida * rng.uniform(0.002, 0.018)))
                    faturada = max(0, qtd_atendida - cancelada)
                    entregue = int(round(faturada * np.clip(rng.normal(0.985, 0.012), 0.90, 1.0)))
                    devolvida = int(round(entregue * rng.uniform(0.001, 0.012)))

                    demanda.append(
                        {
                            "semana": semana,
                            "id_cd": cd["id_cd"],
                            "id_canal": canal["id_canal"],
                            "sku": produto["sku"],
                            "familia": produto["familia"],
                            "qtd_pedida_caixas": qtd_pedida,
                            "qtd_faturada_caixas": faturada,
                            "qtd_entregue_caixas": entregue,
                            "qtd_cancelada_caixas": cancelada,
                            "qtd_devolvida_caixas": devolvida,
                            "promocao": bool(promo),
                            "desconto_pct": promo["desconto_pct"] if promo else 0.0,
                            "preco_realizado_caixa": round(
                                float(produto["preco_caixa"] * (1 - (promo["desconto_pct"] if promo else 0))), 2
                            ),
                        }
                    )

    return pd.DataFrame(demanda), pd.DataFrame(promocoes)


def gerar_forecast(demanda: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Versões mensais de forecast com defasagens de 1, 2 e 3 meses.

    O viés varia por família para ensinar que WMAPE sem viés esconde risco.
    """
    mensal = (
        demanda.assign(mes=demanda["semana"].dt.to_period("M").dt.to_timestamp())
        .groupby(["mes", "id_cd", "familia"], as_index=False)["qtd_pedida_caixas"]
        .sum()
        .rename(columns={"qtd_pedida_caixas": "demanda_real_caixas"})
    )
    vies_familia = {
        "Refrigerante": 0.055,
        "Suco": -0.035,
        "Água": 0.085,
        "Energético": -0.065,
        "Chá gelado": 0.025,
        "Isotônico": -0.015,
    }
    linhas = []
    meses_avaliados = sorted(mensal["mes"].unique())[-18:]
    for _, linha in mensal[mensal["mes"].isin(meses_avaliados)].iterrows():
        for lag in [1, 2, 3]:
            erro = rng.normal(vies_familia[linha["familia"]], 0.055 + 0.025 * lag)
            forecast_estatistico = max(0, linha["demanda_real_caixas"] * (1 + erro))
            # Ajuste comercial melhora algumas famílias e piora outras (base para FVA).
            ajuste = rng.normal(-0.018 if vies_familia[linha["familia"]] > 0 else 0.016, 0.024)
            forecast_consenso = max(0, forecast_estatistico * (1 + ajuste))
            linhas.append(
                {
                    "mes_referencia": linha["mes"],
                    "data_geracao_forecast": linha["mes"] - pd.DateOffset(months=lag),
                    "lag_meses": lag,
                    "id_cd": linha["id_cd"],
                    "familia": linha["familia"],
                    "forecast_estatistico_caixas": round(float(forecast_estatistico), 1),
                    "forecast_consenso_caixas": round(float(forecast_consenso), 1),
                    "demanda_real_caixas": int(linha["demanda_real_caixas"]),
                }
            )
    return pd.DataFrame(linhas)


def gerar_estoque_e_capacidade(
    produtos: pd.DataFrame, demanda: pd.DataFrame, rng: np.random.Generator
) -> tuple[pd.DataFrame, pd.DataFrame]:
    ultimas_8 = demanda[demanda["semana"] >= demanda["semana"].max() - pd.Timedelta(weeks=7)]
    media_semanal = (
        ultimas_8.groupby(["id_cd", "sku"], as_index=False)["qtd_pedida_caixas"]
        .mean()
        .rename(columns={"qtd_pedida_caixas": "demanda_media_semanal"})
    )
    estoque = media_semanal.merge(produtos, on="sku", how="left")
    cobertura_dias = rng.gamma(shape=3.2, scale=5.2, size=len(estoque))
    # Alguns itens propositalmente críticos e outros com excesso.
    cobertura_dias[rng.random(len(estoque)) < 0.10] *= rng.uniform(0.12, 0.38)
    cobertura_dias[rng.random(len(estoque)) < 0.08] *= rng.uniform(2.2, 3.6)
    estoque["cobertura_dias"] = np.round(cobertura_dias, 1)
    estoque["estoque_disponivel_caixas"] = np.round(
        estoque["demanda_media_semanal"] * estoque["cobertura_dias"] / 7
    ).astype(int)
    estoque["estoque_transito_caixas"] = np.round(
        estoque["demanda_media_semanal"] * rng.uniform(0.15, 0.85, len(estoque))
    ).astype(int)
    estoque["estoque_bloqueado_caixas"] = np.round(
        estoque["estoque_disponivel_caixas"] * rng.uniform(0.0, 0.045, len(estoque))
    ).astype(int)
    estoque["estoque_avariado_caixas"] = np.round(
        estoque["estoque_disponivel_caixas"] * rng.uniform(0.0, 0.025, len(estoque))
    ).astype(int)
    estoque["dias_para_vencer"] = np.maximum(
        5, estoque["validade_dias"] - rng.integers(55, 175, len(estoque))
    ).astype(int)
    estoque["acuracidade_pct"] = np.round(np.clip(rng.normal(0.962, 0.025, len(estoque)), 0.82, 0.999), 4)
    estoque["data_snapshot"] = pd.Timestamp("2026-12-01")
    estoque = estoque[
        [
            "data_snapshot", "id_cd", "sku", "familia", "demanda_media_semanal",
            "estoque_disponivel_caixas", "estoque_transito_caixas",
            "estoque_bloqueado_caixas", "estoque_avariado_caixas", "cobertura_dias",
            "dias_para_vencer", "validade_dias", "acuracidade_pct", "custo_caixa", "preco_caixa",
        ]
    ]

    semanas_futuras = pd.date_range("2026-12-07", periods=26, freq="W-MON")
    linhas = []
    for semana in semanas_futuras:
        for _, cd in CDS.iterrows():
            manutencao = 0.82 if semana.month == 2 and cd["id_cd"] == "CD-SOB" else 1.0
            capacidade = cd["capacidade_semanal_caixas"] * manutencao * rng.uniform(0.96, 1.02)
            linhas.append(
                {
                    "semana": semana,
                    "id_cd": cd["id_cd"],
                    "capacidade_abastecimento_caixas": int(round(capacidade)),
                    "lead_time_dias_base": int(rng.choice([4, 5, 6, 7], p=[0.2, 0.45, 0.25, 0.1])),
                    "lote_minimo_caixas": int(rng.choice([120, 180, 240, 360])),
                    "custo_frete_caixa": round(float(rng.uniform(2.1, 5.8)), 2),
                    "custo_armazenagem_caixa_semana": round(float(rng.uniform(0.18, 0.55)), 2),
                }
            )
    return estoque, pd.DataFrame(linhas)


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    produtos = criar_produtos(rng)
    demanda, promocoes = gerar_historico(produtos, rng)
    forecast = gerar_forecast(demanda, rng)
    estoque, capacidade = gerar_estoque_e_capacidade(produtos, demanda, rng)

    tabelas = {
        "dim_cd.csv": CDS.drop(columns=["escala_demanda"]),
        "dim_canal.csv": CANAIS,
        "dim_produto.csv": produtos,
        "fato_demanda_semanal.csv": demanda,
        "fato_forecast_mensal.csv": forecast,
        "fato_promocoes.csv": promocoes,
        "estoque_snapshot.csv": estoque,
        "capacidade_semanal.csv": capacidade,
    }
    for nome, tabela in tabelas.items():
        tabela.to_csv(DATA_DIR / nome, index=False)
        print(f"{nome}: {len(tabela):,} linhas")

    print("\nDados sintéticos gerados em:", DATA_DIR)


if __name__ == "__main__":
    main()
