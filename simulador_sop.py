"""Interface Streamlit do Simulador S&OP de Bebidas."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modelo_sop import (
    ParametrosCenario,
    carregar_dados,
    gerar_recomendacao,
    metricas_forecast,
    metricas_forecast_familia,
    resumo_historico,
    simular_cenario,
)

st.set_page_config(page_title="Simulador S&OP de Bebidas", layout="wide")


@st.cache_data
def obter_dados():
    return carregar_dados()


def moeda(valor: float) -> str:
    return f"R$ {valor:,.0f}".replace(",", "X").replace(".", ",").replace("X", ".")


def numero(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


dados = obter_dados()

st.title("Simulador S&OP de Bebidas")
st.caption(
    "Cenário fictício com dados 100% sintéticos: 3 CDs no Ceará, 60 SKUs, "
    "histórico semanal de demanda, forecast, estoque, capacidade e custos."
)

with st.sidebar:
    st.header("Cenário")
    preset = st.selectbox(
        "Ponto de partida",
        [
            "Base",
            "Promoção +20%",
            "Capacidade -15%",
            "Lead time de 3 semanas",
            "Promoção + capacidade -15%",
            "Personalizado",
        ],
    )

    defaults = {
        "demanda": 0,
        "promo": 0,
        "capacidade": 0,
        "lead": 1,
        "emergencial": False,
    }
    if preset == "Promoção +20%":
        defaults["promo"] = 20
    elif preset == "Capacidade -15%":
        defaults["capacidade"] = -15
    elif preset == "Lead time de 3 semanas":
        defaults["lead"] = 3
    elif preset == "Promoção + capacidade -15%":
        defaults.update({"promo": 20, "capacidade": -15})

    variacao_demanda = st.slider("Variação geral da demanda (%)", -30, 40, defaults["demanda"])
    uplift_promo = st.slider("Uplift promocional (%)", 0, 45, defaults["promo"])
    semanas_promo = st.slider("Semanas de promoção", 1, 26, 8)
    variacao_capacidade = st.slider("Variação da capacidade (%)", -40, 30, defaults["capacidade"])
    lead_time = st.slider("Lead time de reposição (semanas)", 0, 4, defaults["lead"])
    seguranca = st.slider("Estoque de segurança (dias)", 0, 21, 7)
    transferencia = st.slider("Uso do excedente em transferências (%)", 0, 100, 50)
    emergencial = st.toggle("Permitir abastecimento emergencial", value=defaults["emergencial"])
    limite_emergencial = st.slider("Limite emergencial da demanda (%)", 0, 40, 15)
    meta_fill = st.slider("Meta de Fill Rate (%)", 85, 99, 96)

    st.divider()
    familias = st.multiselect(
        "Famílias",
        sorted(dados["produtos"]["familia"].unique()),
        default=sorted(dados["produtos"]["familia"].unique()),
    )
    cds = st.multiselect(
        "Centros de distribuição",
        dados["cds"]["id_cd"].tolist(),
        default=dados["cds"]["id_cd"].tolist(),
        format_func=lambda x: dados["cds"].set_index("id_cd").loc[x, "nome_cd"],
    )

if not familias or not cds:
    st.warning("Selecione pelo menos uma família e um CD.")
    st.stop()

parametros = ParametrosCenario(
    variacao_demanda_pct=variacao_demanda / 100,
    uplift_promocao_pct=uplift_promo / 100,
    semanas_promocao=semanas_promo,
    variacao_capacidade_pct=variacao_capacidade / 100,
    lead_time_semanas=lead_time,
    estoque_seguranca_dias=seguranca,
    transferencia_pct=transferencia / 100,
    abastecimento_emergencial=emergencial,
    limite_emergencial_pct=limite_emergencial / 100,
    meta_fill_rate=meta_fill / 100,
)
parametros_base = ParametrosCenario(meta_fill_rate=meta_fill / 100)

resultado = simular_cenario(dados, parametros, familias=familias, cds=cds)
base = simular_cenario(dados, parametros_base, familias=familias, cds=cds)
resumo = resultado["resumo"]
resumo_base = base["resumo"]

aba_executiva, aba_forecast, aba_riscos, aba_dados = st.tabs(
    ["Decisão S&OP", "Forecast", "Riscos por SKU/CD", "Dados e método"]
)

with aba_executiva:
    st.subheader("Resultado do cenário nas próximas 26 semanas")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Fill Rate",
        f"{resumo['fill_rate']:.1%}",
        f"{(resumo['fill_rate'] - resumo_base['fill_rate']) * 100:+.1f} p.p. vs base",
    )
    c2.metric(
        "Margem perdida",
        moeda(resumo["margem_perdida"]),
        moeda(resumo["margem_perdida"] - resumo_base["margem_perdida"]) + " vs base",
        delta_color="inverse",
    )
    c3.metric(
        "Estoque médio",
        moeda(resumo["estoque_medio_valor"]),
        moeda(resumo["estoque_medio_valor"] - resumo_base["estoque_medio_valor"]) + " vs base",
        delta_color="inverse",
    )
    c4.metric(
        "Custo logístico",
        moeda(resumo["custo_logistico"]),
        moeda(resumo["custo_logistico"] - resumo_base["custo_logistico"]) + " vs base",
        delta_color="inverse",
    )

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Demanda projetada", f"{numero(resumo['demanda_caixas'])} caixas")
    c6.metric("Aderência ao plano", f"{resumo['aderencia_plano']:.1%}")
    c7.metric("Uso médio da capacidade", f"{resumo['utilizacao_capacidade_media']:.1%}")
    c8.metric("Transferências", f"{numero(resumo['transferido_caixas'])} caixas")

    st.markdown("#### Leitura para a reunião de S&OP")
    for recomendacao in gerar_recomendacao(resumo, parametros):
        st.write(f"- {recomendacao}")

    semanal = resultado["semanal"].copy()
    semanal_base = base["semanal"].copy()
    grafico = pd.DataFrame(
        {
            "semana": semanal["semana"],
            "Demanda do cenário": semanal["demanda_caixas"],
            "Atendida no cenário": semanal["atendida_caixas"],
            "Atendida na base": semanal_base["atendida_caixas"],
        }
    ).set_index("semana")
    st.markdown("#### Demanda x atendimento semanal")
    st.line_chart(grafico)

    grafico_estoque = pd.DataFrame(
        {
            "semana": semanal["semana"],
            "Valor do estoque - cenário": semanal["valor_estoque_final"],
            "Valor do estoque - base": semanal_base["valor_estoque_final"],
        }
    ).set_index("semana")
    st.markdown("#### Capital em estoque")
    st.line_chart(grafico_estoque)

    comparativo = pd.DataFrame(
        [
            {"Indicador": "Fill Rate", "Base": f"{resumo_base['fill_rate']:.1%}", "Cenário": f"{resumo['fill_rate']:.1%}"},
            {"Indicador": "Margem perdida", "Base": moeda(resumo_base["margem_perdida"]), "Cenário": moeda(resumo["margem_perdida"])},
            {"Indicador": "Estoque médio", "Base": moeda(resumo_base["estoque_medio_valor"]), "Cenário": moeda(resumo["estoque_medio_valor"])},
            {"Indicador": "Custo logístico", "Base": moeda(resumo_base["custo_logistico"]), "Cenário": moeda(resumo["custo_logistico"])},
            {"Indicador": "Aderência ao plano", "Base": f"{resumo_base['aderencia_plano']:.1%}", "Cenário": f"{resumo['aderencia_plano']:.1%}"},
        ]
    )
    st.dataframe(comparativo, hide_index=True, use_container_width=True)

with aba_forecast:
    historico = resumo_historico(dados["demanda"])
    st.subheader("Qualidade do forecast e do serviço histórico")
    c1, c2, c3 = st.columns(3)
    c1.metric("Fill Rate histórico", f"{historico['fill_rate']:.1%}")
    c2.metric("Cancelamentos", f"{historico['cancelamento_pct']:.1%}")
    c3.metric("Devoluções", f"{historico['devolucao_pct']:.1%}")

    metricas = metricas_forecast(dados["forecast"])
    st.markdown("#### WMAPE, viés e FVA por defasagem")
    st.dataframe(
        metricas.style.format(
            {
                "wmape_estatistico": "{:.1%}",
                "wmape_consenso": "{:.1%}",
                "vies_consenso": "{:+.1%}",
                "fva_pp": "{:+.2f}",
                "demanda_real_caixas": "{:,.0f}",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )
    st.caption(
        "WMAPE mede o tamanho do erro. Viés mostra se o erro empurra sempre para excesso ou ruptura. "
        "FVA positivo indica que o ajuste de consenso melhorou o forecast estatístico."
    )

    lag = st.select_slider("Defasagem analisada (meses)", options=[1, 2, 3], value=1)
    por_familia = metricas_forecast_familia(dados["forecast"], lag=lag)
    st.markdown("#### Famílias que exigem atenção")
    st.dataframe(
        por_familia.style.format(
            {
                "demanda_real": "{:,.0f}",
                "wmape": "{:.1%}",
                "vies": "{:+.1%}",
                "fva_pp": "{:+.2f}",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )
    st.bar_chart(por_familia.set_index("familia")[["wmape"]])

with aba_riscos:
    st.subheader("Onde o plano perde serviço ou acumula estoque")
    riscos = resultado["riscos"].copy()
    top_perda = riscos.head(25)[
        ["id_cd", "sku", "familia", "fill_rate", "perdida", "margem_perdida", "cobertura_final_dias"]
    ]
    st.markdown("#### Maior margem perdida")
    st.dataframe(
        top_perda.style.format(
            {
                "fill_rate": "{:.1%}",
                "perdida": "{:,.0f}",
                "margem_perdida": "R$ {:,.0f}",
                "cobertura_final_dias": "{:.1f}",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )

    excesso = riscos.sort_values("valor_estoque_final", ascending=False).head(25)[
        ["id_cd", "sku", "familia", "estoque_final", "cobertura_final_dias", "valor_estoque_final", "perda_validade"]
    ]
    st.markdown("#### Maior capital parado no fim do horizonte")
    st.dataframe(
        excesso.style.format(
            {
                "estoque_final": "{:,.0f}",
                "cobertura_final_dias": "{:.1f}",
                "valor_estoque_final": "R$ {:,.0f}",
                "perda_validade": "{:,.0f}",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )

with aba_dados:
    st.subheader("Dados usados na simulação")
    st.write(
        "A demanda histórica separa quantidade pedida, faturada, entregue, cancelada e devolvida. "
        "Isso evita tratar venda censurada por ruptura como se fosse demanda real."
    )
    for nome, tabela in dados.items():
        with st.expander(f"{nome} — {len(tabela):,} linhas"):
            st.dataframe(tabela.head(100), use_container_width=True)
            st.download_button(
                f"Baixar {nome}.csv",
                tabela.to_csv(index=False).encode("utf-8"),
                file_name=f"{nome}.csv",
                mime="text/csv",
                key=f"download-{nome}",
            )

    st.markdown("#### Fórmulas principais")
    st.markdown(
        """
        - **WMAPE** = soma(|forecast - demanda real|) / soma(demanda real)
        - **Viés** = soma(forecast - demanda real) / soma(demanda real)
        - **Fill Rate** = quantidade atendida / quantidade pedida
        - **Cobertura** = estoque disponível / demanda média diária
        - **Aderência ao plano** = reposição aprovada / reposição planejada
        - **Saldo final** = saldo inicial + chegadas + transferências - atendimento - perdas
        """
    )
