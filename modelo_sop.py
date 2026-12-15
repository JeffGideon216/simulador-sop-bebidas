"""Motor de cálculo do Simulador S&OP de Bebidas.

O modelo separa demanda pedida de venda entregue, projeta 26 semanas e
simula o balanço de estoque por SKU/CD sob cenários de demanda, capacidade,
lead time, estoque de segurança, transferências e abastecimento emergencial.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "dados"
LAKEHOUSE_DIR = BASE_DIR / "lakehouse"


@dataclass(frozen=True)
class ParametrosCenario:
    variacao_demanda_pct: float = 0.0
    uplift_promocao_pct: float = 0.0
    semanas_promocao: int = 8
    variacao_capacidade_pct: float = 0.0
    lead_time_semanas: int = 1
    estoque_seguranca_dias: int = 7
    transferencia_pct: float = 0.50
    abastecimento_emergencial: bool = False
    limite_emergencial_pct: float = 0.15
    meta_fill_rate: float = 0.96


def carregar_dados(
    data_dir: Path = DATA_DIR,
    fonte: str = "auto",
    lakehouse_dir: Path = LAKEHOUSE_DIR,
) -> dict[str, pd.DataFrame]:
    """Carrega a Gold Parquet do lakehouse; CSV é apenas fallback de desenvolvimento."""
    tabelas = {
        "cds": "dim_cd",
        "canais": "dim_canal",
        "produtos": "dim_produto",
        "demanda": "fato_demanda_semanal",
        "forecast": "fato_forecast_mensal",
        "promocoes": "fato_promocoes",
        "estoque": "estoque_snapshot",
        "capacidade": "capacidade_semanal",
    }
    gold_dir = lakehouse_dir / "gold"
    usar_lakehouse = fonte == "lakehouse" or (
        fonte == "auto" and (gold_dir / "fato_demanda_semanal").exists()
    )
    if fonte not in {"auto", "lakehouse", "csv"}:
        raise ValueError("fonte deve ser 'auto', 'lakehouse' ou 'csv'")

    dados = {}
    for chave, nome_tabela in tabelas.items():
        if usar_lakehouse:
            tabela = pd.read_parquet(gold_dir / nome_tabela)
            tabela = tabela.drop(columns=["ano", "mes"], errors="ignore")
        else:
            tabela = pd.read_csv(data_dir / f"{nome_tabela}.csv")
        for coluna in ["semana", "mes_referencia", "data_geracao_forecast", "data_snapshot"]:
            if coluna in tabela.columns:
                tabela[coluna] = pd.to_datetime(tabela[coluna])
        dados[chave] = tabela
    return dados


def metricas_forecast(forecast: pd.DataFrame) -> pd.DataFrame:
    """WMAPE, viés e FVA por defasagem do forecast."""
    linhas = []
    for lag, grupo in forecast.groupby("lag_meses"):
        real = grupo["demanda_real_caixas"].sum()
        wmape_est = (grupo["forecast_estatistico_caixas"] - grupo["demanda_real_caixas"]).abs().sum() / real
        wmape_cons = (grupo["forecast_consenso_caixas"] - grupo["demanda_real_caixas"]).abs().sum() / real
        vies = (grupo["forecast_consenso_caixas"] - grupo["demanda_real_caixas"]).sum() / real
        linhas.append(
            {
                "lag_meses": int(lag),
                "wmape_estatistico": wmape_est,
                "wmape_consenso": wmape_cons,
                "vies_consenso": vies,
                "fva_pp": (wmape_est - wmape_cons) * 100,
                "demanda_real_caixas": int(real),
            }
        )
    return pd.DataFrame(linhas).sort_values("lag_meses")


def metricas_forecast_familia(forecast: pd.DataFrame, lag: int = 1) -> pd.DataFrame:
    grupo = forecast[forecast["lag_meses"] == lag].copy()
    resultado = (
        grupo.groupby("familia")
        .apply(
            lambda g: pd.Series(
                {
                    "demanda_real": g["demanda_real_caixas"].sum(),
                    "wmape": (g["forecast_consenso_caixas"] - g["demanda_real_caixas"]).abs().sum()
                    / g["demanda_real_caixas"].sum(),
                    "vies": (g["forecast_consenso_caixas"] - g["demanda_real_caixas"]).sum()
                    / g["demanda_real_caixas"].sum(),
                    "fva_pp": (
                        (g["forecast_estatistico_caixas"] - g["demanda_real_caixas"]).abs().sum()
                        - (g["forecast_consenso_caixas"] - g["demanda_real_caixas"]).abs().sum()
                    )
                    / g["demanda_real_caixas"].sum()
                    * 100,
                }
            ),
            include_groups=False,
        )
        .reset_index()
        .sort_values("wmape", ascending=False)
    )
    return resultado


def resumo_historico(demanda: pd.DataFrame) -> dict[str, float]:
    pedida = demanda["qtd_pedida_caixas"].sum()
    entregue = demanda["qtd_entregue_caixas"].sum()
    faturada = demanda["qtd_faturada_caixas"].sum()
    return {
        "demanda_pedida": float(pedida),
        "fill_rate": float(entregue / pedida) if pedida else 0.0,
        "atendimento_faturamento": float(faturada / pedida) if pedida else 0.0,
        "cancelamento_pct": float(demanda["qtd_cancelada_caixas"].sum() / pedida) if pedida else 0.0,
        "devolucao_pct": float(demanda["qtd_devolvida_caixas"].sum() / entregue) if entregue else 0.0,
    }


def projetar_demanda_base(
    demanda: pd.DataFrame,
    capacidade: pd.DataFrame,
    semanas: int = 26,
) -> pd.DataFrame:
    """Baseline sazonal: mesma semana do ano anterior ajustada pela tendência.

    Usa quantidade pedida, não entregue, para não aprender a ruptura histórica.
    """
    semanal = (
        demanda.groupby(["semana", "id_cd", "sku", "familia"], as_index=False)["qtd_pedida_caixas"]
        .sum()
        .rename(columns={"qtd_pedida_caixas": "demanda_pedida"})
    )
    futuras = sorted(capacidade["semana"].unique())[:semanas]
    ultima = semanal["semana"].max()
    recentes = semanal[semanal["semana"] > ultima - pd.Timedelta(weeks=13)]
    anteriores = semanal[
        (semanal["semana"] <= ultima - pd.Timedelta(weeks=52))
        & (semanal["semana"] > ultima - pd.Timedelta(weeks=65))
    ]
    tendencia = recentes["demanda_pedida"].sum() / max(anteriores["demanda_pedida"].sum(), 1)
    tendencia = float(np.clip(tendencia, 0.92, 1.14))

    linhas = []
    indice = semanal.set_index(["semana", "id_cd", "sku"])["demanda_pedida"].to_dict()
    medias = semanal.groupby(["id_cd", "sku", "familia"], as_index=False)["demanda_pedida"].mean()
    for semana in futuras:
        semana = pd.Timestamp(semana)
        referencia = semana - pd.Timedelta(weeks=52)
        for _, item in medias.iterrows():
            valor_ref = indice.get((referencia, item["id_cd"], item["sku"]), item["demanda_pedida"])
            linhas.append(
                {
                    "semana": semana,
                    "id_cd": item["id_cd"],
                    "sku": item["sku"],
                    "familia": item["familia"],
                    "demanda_base_caixas": max(0.0, float(valor_ref) * tendencia),
                }
            )
    return pd.DataFrame(linhas)


def simular_cenario(
    dados: dict[str, pd.DataFrame],
    parametros: ParametrosCenario,
    familias: list[str] | None = None,
    cds: list[str] | None = None,
) -> dict[str, pd.DataFrame | dict[str, float]]:
    produtos = dados["produtos"].copy()
    estoque = dados["estoque"].copy()
    capacidade = dados["capacidade"].copy()
    demanda_base = projetar_demanda_base(dados["demanda"], capacidade)

    if familias:
        produtos = produtos[produtos["familia"].isin(familias)]
        estoque = estoque[estoque["familia"].isin(familias)]
        demanda_base = demanda_base[demanda_base["familia"].isin(familias)]
    if cds:
        estoque = estoque[estoque["id_cd"].isin(cds)]
        capacidade = capacidade[capacidade["id_cd"].isin(cds)]
        demanda_base = demanda_base[demanda_base["id_cd"].isin(cds)]

    # A capacidade total do CD é rateada pela participação das famílias filtradas.
    participacao_familias = 1.0
    if familias:
        demanda_total = dados["demanda"]["qtd_pedida_caixas"].sum()
        demanda_filtrada = dados["demanda"][dados["demanda"]["familia"].isin(familias)]["qtd_pedida_caixas"].sum()
        participacao_familias = demanda_filtrada / demanda_total if demanda_total else 1.0

    info_produto = produtos.set_index("sku").to_dict("index")
    estoque = estoque.set_index(["id_cd", "sku"])
    semanas = sorted(demanda_base["semana"].unique())
    chaves = sorted(estoque.index.tolist())

    saldo = {chave: float(estoque.loc[chave, "estoque_disponivel_caixas"]) for chave in chaves}
    transito_inicial = {
        chave: float(estoque.loc[chave, "estoque_transito_caixas"]) for chave in chaves
    }
    demanda_lookup = demanda_base.set_index(["semana", "id_cd", "sku"])["demanda_base_caixas"].to_dict()
    media_base = demanda_base.groupby(["id_cd", "sku"])["demanda_base_caixas"].mean().to_dict()
    capacidade_lookup = capacidade.set_index(["semana", "id_cd"]).to_dict("index")

    # Pipeline de reposição: semana de chegada -> {(cd, sku): caixas}.
    pipeline: dict[int, dict[tuple[str, str], float]] = {}
    semana_transito = min(max(parametros.lead_time_semanas, 0), len(semanas) - 1)
    pipeline[semana_transito] = dict(transito_inicial)

    rng = np.random.default_rng(123)
    registros = []

    for idx, semana in enumerate(semanas):
        semana = pd.Timestamp(semana)
        chegadas = pipeline.pop(idx, {})
        for chave, qtd in chegadas.items():
            if chave in saldo:
                saldo[chave] += qtd

        demanda_semana: dict[tuple[str, str], float] = {}
        for chave in chaves:
            base = float(demanda_lookup.get((semana, chave[0], chave[1]), media_base.get(chave, 0)))
            promo = parametros.uplift_promocao_pct if idx < parametros.semanas_promocao else 0.0
            ruido = rng.lognormal(mean=-0.5 * 0.055**2, sigma=0.055)
            demanda_semana[chave] = max(
                0.0, base * (1 + parametros.variacao_demanda_pct + promo) * ruido
            )

        # Transferências: move parte do excedente para CDs com risco no mesmo SKU.
        transferido = {chave: 0.0 for chave in chaves}
        recebido_transferencia = {chave: 0.0 for chave in chaves}
        if parametros.transferencia_pct > 0:
            skus = sorted({sku for _, sku in chaves})
            for sku in skus:
                chaves_sku = [chave for chave in chaves if chave[1] == sku]
                alvos = {
                    chave: media_base.get(chave, 0)
                    * (0.5 + parametros.lead_time_semanas + parametros.estoque_seguranca_dias / 7)
                    for chave in chaves_sku
                }
                excedentes = {
                    chave: max(0.0, saldo[chave] - max(demanda_semana[chave] * 1.25, alvos[chave] * 0.62)) for chave in chaves_sku
                }
                deficits = {
                    chave: max(0.0, demanda_semana[chave] * 1.05 - saldo[chave])
                    for chave in chaves_sku
                }
                total_excedente = sum(excedentes.values()) * parametros.transferencia_pct
                total_deficit = sum(deficits.values())
                mover_total = min(total_excedente, total_deficit)
                if mover_total <= 0 or total_deficit <= 0:
                    continue
                for chave in chaves_sku:
                    if excedentes[chave] > 0 and sum(excedentes.values()) > 0:
                        envio = mover_total * excedentes[chave] / sum(excedentes.values())
                        saldo[chave] -= envio
                        transferido[chave] += envio
                    if deficits[chave] > 0:
                        recebimento = mover_total * deficits[chave] / total_deficit
                        saldo[chave] += recebimento
                        recebido_transferencia[chave] += recebimento

        # Pedido de reposição por posição de estoque, limitado pela capacidade do CD.
        posicao_pipeline = {chave: 0.0 for chave in chaves}
        for chegadas_futuras in pipeline.values():
            for chave, qtd in chegadas_futuras.items():
                if chave in posicao_pipeline:
                    posicao_pipeline[chave] += qtd

        necessidade: dict[tuple[str, str], float] = {}
        for chave in chaves:
            demanda_media_cenario = media_base.get(chave, 0) * (
                1 + parametros.variacao_demanda_pct + parametros.uplift_promocao_pct
            )
            alvo = demanda_media_cenario * (
                0.5 + parametros.lead_time_semanas + parametros.estoque_seguranca_dias / 7
            )
            posicao = saldo[chave] + posicao_pipeline[chave]
            necessidade[chave] = max(0.0, alvo - posicao)

        reposicao_planejada = dict(necessidade)
        reposicao_aprovada = {chave: 0.0 for chave in chaves}
        utilizacao_cd: dict[str, float] = {}
        for cd in sorted({chave[0] for chave in chaves}):
            chaves_cd = [chave for chave in chaves if chave[0] == cd]
            cap_info = capacidade_lookup.get((semana, cd), {})
            capacidade_cd = (
                float(cap_info.get("capacidade_abastecimento_caixas", 0))
                * participacao_familias
                * (1 + parametros.variacao_capacidade_pct)
            )
            # Prioriza curva A/X e maior margem quando a capacidade não cobre tudo.
            pesos = {}
            for chave in chaves_cd:
                produto = info_produto[chave[1]]
                peso_curva = {"A": 1.45, "B": 1.0, "C": 0.65}[produto["curva_abc"]]
                peso_xyz = {"X": 1.25, "Y": 1.0, "Z": 0.8}[produto["curva_xyz"]]
                pesos[chave] = necessidade[chave] * peso_curva * peso_xyz * (0.7 + float(produto["margem_pct"]))
            restante = capacidade_cd
            pendentes = [chave for chave in chaves_cd if necessidade[chave] > 0]
            while restante > 1e-9 and pendentes:
                total_peso = sum(pesos[chave] for chave in pendentes)
                if total_peso <= 0:
                    break
                novos_pendentes = []
                consumiu = 0.0
                for chave in pendentes:
                    alocacao = min(
                        necessidade[chave] - reposicao_aprovada[chave],
                        restante * pesos[chave] / total_peso,
                    )
                    reposicao_aprovada[chave] += alocacao
                    consumiu += alocacao
                    if reposicao_aprovada[chave] < necessidade[chave] - 1e-9:
                        novos_pendentes.append(chave)
                restante -= consumiu
                if consumiu <= 1e-9:
                    break
                pendentes = novos_pendentes
            utilizacao_cd[cd] = (
                sum(reposicao_aprovada[chave] for chave in chaves_cd) / capacidade_cd
                if capacidade_cd > 0
                else 0.0
            )

        chegada_reposicao = idx + max(parametros.lead_time_semanas, 0)
        if chegada_reposicao < len(semanas):
            destino = pipeline.setdefault(chegada_reposicao, {})
            for chave, qtd in reposicao_aprovada.items():
                destino[chave] = destino.get(chave, 0.0) + qtd
        # Se o lead time passa do horizonte, o pedido vira estoque em trânsito final.

        for chave in chaves:
            cd, sku = chave
            produto = info_produto[sku]
            cap_info = capacidade_lookup.get((semana, cd), {})
            demanda = demanda_semana[chave]
            emergencial = 0.0
            if parametros.abastecimento_emergencial and saldo[chave] < demanda:
                emergencial = min(
                    demanda - saldo[chave],
                    demanda * parametros.limite_emergencial_pct,
                )
                saldo[chave] += emergencial

            atendida = min(saldo[chave], demanda)
            perdida = demanda - atendida
            saldo[chave] -= atendida

            # Perda por validade: só aparece quando a cobertura passa do prazo restante.
            demanda_media = max(media_base.get(chave, 0), 1.0)
            cobertura = saldo[chave] / demanda_media * 7
            dias_vencer = float(estoque.loc[chave, "dias_para_vencer"])
            taxa_perda = 0.0
            if cobertura > dias_vencer:
                taxa_perda = min(0.08, (cobertura - dias_vencer) / max(float(produto["validade_dias"]), 1) * 0.25)
            perda_validade = saldo[chave] * taxa_perda
            saldo[chave] -= perda_validade

            custo_frete = float(cap_info.get("custo_frete_caixa", 3.5))
            custo_armazenagem = float(cap_info.get("custo_armazenagem_caixa_semana", 0.35))
            registros.append(
                {
                    "semana": semana,
                    "id_cd": cd,
                    "sku": sku,
                    "familia": produto["familia"],
                    "demanda_caixas": demanda,
                    "atendida_caixas": atendida,
                    "perdida_caixas": perdida,
                    "estoque_final_caixas": saldo[chave],
                    "cobertura_dias": saldo[chave] / demanda_media * 7,
                    "reposicao_planejada_caixas": reposicao_planejada[chave],
                    "reposicao_aprovada_caixas": reposicao_aprovada[chave],
                    "transferencia_enviada_caixas": transferido[chave],
                    "transferencia_recebida_caixas": recebido_transferencia[chave],
                    "emergencial_caixas": emergencial,
                    "perda_validade_caixas": perda_validade,
                    "utilizacao_capacidade": utilizacao_cd.get(cd, 0.0),
                    "receita_atendida": atendida * float(produto["preco_caixa"]),
                    "margem_perdida": perdida
                    * (float(produto["preco_caixa"]) - float(produto["custo_caixa"])),
                    "valor_estoque_final": saldo[chave] * float(produto["custo_caixa"]),
                    "custo_logistico": (
                        reposicao_aprovada[chave] * custo_frete
                        + transferido[chave] * custo_frete * 0.65
                        + emergencial * custo_frete * 2.4
                        + saldo[chave] * custo_armazenagem
                        + perda_validade * float(produto["custo_caixa"])
                    ),
                }
            )

    detalhe = pd.DataFrame(registros)
    semanal = (
        detalhe.groupby("semana", as_index=False)
        .agg(
            demanda_caixas=("demanda_caixas", "sum"),
            atendida_caixas=("atendida_caixas", "sum"),
            perdida_caixas=("perdida_caixas", "sum"),
            estoque_final_caixas=("estoque_final_caixas", "sum"),
            valor_estoque_final=("valor_estoque_final", "sum"),
            margem_perdida=("margem_perdida", "sum"),
            custo_logistico=("custo_logistico", "sum"),
            utilizacao_capacidade=("utilizacao_capacidade", "mean"),
        )
    )
    semanal["fill_rate"] = semanal["atendida_caixas"] / semanal["demanda_caixas"].replace(0, np.nan)

    riscos = (
        detalhe.groupby(["id_cd", "sku", "familia"], as_index=False)
        .agg(
            demanda=("demanda_caixas", "sum"),
            perdida=("perdida_caixas", "sum"),
            margem_perdida=("margem_perdida", "sum"),
            estoque_final=("estoque_final_caixas", "last"),
            cobertura_final_dias=("cobertura_dias", "last"),
            valor_estoque_final=("valor_estoque_final", "last"),
            perda_validade=("perda_validade_caixas", "sum"),
        )
    )
    riscos["fill_rate"] = 1 - riscos["perdida"] / riscos["demanda"].replace(0, np.nan)
    riscos = riscos.sort_values(["margem_perdida", "perdida"], ascending=False)

    demanda_total = detalhe["demanda_caixas"].sum()
    planejada = detalhe["reposicao_planejada_caixas"].sum()
    aprovada = detalhe["reposicao_aprovada_caixas"].sum()
    resumo = {
        "demanda_caixas": float(demanda_total),
        "fill_rate": float(detalhe["atendida_caixas"].sum() / demanda_total) if demanda_total else 0.0,
        "perdida_caixas": float(detalhe["perdida_caixas"].sum()),
        "margem_perdida": float(detalhe["margem_perdida"].sum()),
        "receita_atendida": float(detalhe["receita_atendida"].sum()),
        "estoque_medio_valor": float(semanal["valor_estoque_final"].mean()),
        "estoque_final_valor": float(semanal["valor_estoque_final"].iloc[-1]),
        "custo_logistico": float(detalhe["custo_logistico"].sum()),
        "aderencia_plano": float(aprovada / planejada) if planejada else 1.0,
        "utilizacao_capacidade_media": float(semanal["utilizacao_capacidade"].mean()),
        "perda_validade_caixas": float(detalhe["perda_validade_caixas"].sum()),
        "transferido_caixas": float(detalhe["transferencia_enviada_caixas"].sum()),
        "emergencial_caixas": float(detalhe["emergencial_caixas"].sum()),
        "skus_com_ruptura": float((riscos["perdida"] > 0).sum()),
    }
    return {"detalhe": detalhe, "semanal": semanal, "riscos": riscos, "resumo": resumo}


def gerar_recomendacao(
    resumo: dict[str, float], parametros: ParametrosCenario
) -> list[str]:
    recomendacoes = []
    if resumo["fill_rate"] < parametros.meta_fill_rate:
        recomendacoes.append(
            "O cenário fica abaixo da meta de serviço. Priorize SKUs A/X com maior margem perdida, "
            "antecipe abastecimento e avalie transferência antes de aumentar estoque geral."
        )
    else:
        recomendacoes.append(
            "O cenário atende à meta de serviço. A decisão passa a ser reduzir custo e estoque sem derrubar o Fill Rate."
        )
    if resumo["aderencia_plano"] < 0.92:
        recomendacoes.append(
            "A capacidade não sustenta o plano de reposição. O gargalo é oferta, não apenas forecast: "
            "negocie capacidade, antecipe produção/abastecimento ou revise a promessa comercial."
        )
    if resumo["perda_validade_caixas"] > 100:
        recomendacoes.append(
            "Há risco relevante de validade. Reduza cobertura dos itens lentos, promova giro ou transfira antes do vencimento."
        )
    if parametros.abastecimento_emergencial and resumo["emergencial_caixas"] > 0:
        recomendacoes.append(
            "O abastecimento emergencial protege serviço, mas deve ser exceção monitorada: compare seu custo com a margem salva."
        )
    if not parametros.abastecimento_emergencial and resumo["fill_rate"] < parametros.meta_fill_rate:
        recomendacoes.append(
            "Teste o abastecimento emergencial apenas nos SKUs de maior margem e compare custo logístico contra margem perdida."
        )
    return recomendacoes
