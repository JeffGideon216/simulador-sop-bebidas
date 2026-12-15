"""Constrói o lakehouse local do Simulador S&OP de Bebidas.

Camadas:
- Bronze: cópia fiel das fontes sintéticas, com metadados de ingestão.
- Silver: tipos, chaves, validações, deduplicação e quarentena.
- Gold: modelo dimensional e KPIs prontos para Athena, Power BI e simulador.

O resultado é Parquet particionado em ``lakehouse/`` e pode ser enviado ao S3
com ``enviar_lakehouse_s3.py``. Nenhum dado real é utilizado.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "dados"
LAKEHOUSE_DIR = BASE_DIR / "lakehouse"

FONTES = {
    "dim_cd": "dim_cd.csv",
    "dim_canal": "dim_canal.csv",
    "dim_produto": "dim_produto.csv",
    "fato_demanda_semanal": "fato_demanda_semanal.csv",
    "fato_forecast_mensal": "fato_forecast_mensal.csv",
    "fato_promocoes": "fato_promocoes.csv",
    "estoque_snapshot": "estoque_snapshot.csv",
    "capacidade_semanal": "capacidade_semanal.csv",
}

CHAVES = {
    "dim_cd": ["id_cd"],
    "dim_canal": ["id_canal"],
    "dim_produto": ["sku"],
    "fato_demanda_semanal": ["semana", "id_cd", "id_canal", "sku"],
    "fato_forecast_mensal": ["mes_referencia", "lag_meses", "id_cd", "familia"],
    "fato_promocoes": ["semana", "id_cd", "familia", "id_canal"],
    "estoque_snapshot": ["data_snapshot", "id_cd", "sku"],
    "capacidade_semanal": ["semana", "id_cd"],
}

DATAS = {
    "fato_demanda_semanal": ["semana"],
    "fato_forecast_mensal": ["mes_referencia", "data_geracao_forecast"],
    "fato_promocoes": ["semana"],
    "estoque_snapshot": ["data_snapshot"],
    "capacidade_semanal": ["semana"],
}

PARTICOES = {
    "fato_demanda_semanal": ("semana",),
    "fato_forecast_mensal": ("mes_referencia",),
    "fato_promocoes": ("semana",),
    "capacidade_semanal": ("semana",),
}


def sha256(arquivo: Path) -> str:
    digest = hashlib.sha256()
    with arquivo.open("rb") as stream:
        for bloco in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def escrever_parquet(tabela: pd.DataFrame, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tabela.to_parquet(destino, index=False, compression="snappy")


def escrever_particionado(tabela: pd.DataFrame, destino: Path, coluna_data: str) -> int:
    """Escreve ano=AAAA/mes=MM/dados.parquet, padrão Hive/Athena."""
    if destino.exists():
        shutil.rmtree(destino)
    trabalho = tabela.copy()
    trabalho["ano"] = pd.to_datetime(trabalho[coluna_data]).dt.year
    trabalho["mes"] = pd.to_datetime(trabalho[coluna_data]).dt.month
    arquivos = 0
    for (ano, mes), grupo in trabalho.groupby(["ano", "mes"], sort=True):
        pasta = destino / f"ano={int(ano)}" / f"mes={int(mes):02d}"
        # ano/mes ficam no caminho; não duplicar dentro do Parquet.
        escrever_parquet(grupo.drop(columns=["ano", "mes"]), pasta / "dados.parquet")
        arquivos += 1
    return arquivos


def escrever_tabela(tabela: pd.DataFrame, destino: Path, nome: str) -> int:
    if nome in PARTICOES:
        return escrever_particionado(tabela, destino, PARTICOES[nome][0])
    if destino.exists():
        shutil.rmtree(destino)
    escrever_parquet(tabela, destino / "dados.parquet")
    return 1


def ler_fontes() -> dict[str, pd.DataFrame]:
    return {nome: pd.read_csv(DATA_DIR / arquivo) for nome, arquivo in FONTES.items()}


def construir_bronze(fontes: dict[str, pd.DataFrame], lote: str) -> dict[str, int]:
    arquivos = {}
    for nome, tabela in fontes.items():
        bronze = tabela.copy()
        bronze["_fonte"] = FONTES[nome]
        bronze["_lote_ingestao"] = lote
        bronze["_ingestao_em"] = datetime.now(timezone.utc).isoformat()
        destino = LAKEHOUSE_DIR / "bronze" / nome
        if destino.exists():
            shutil.rmtree(destino)
        escrever_parquet(bronze, destino / "dados.parquet")
        arquivos[nome] = 1
    return arquivos


def validar_e_limpar(nome: str, tabela: pd.DataFrame, referencias: dict[str, set]) -> tuple[pd.DataFrame, pd.DataFrame]:
    silver = tabela.copy()
    for coluna in DATAS.get(nome, []):
        silver[coluna] = pd.to_datetime(silver[coluna], errors="coerce")
    for coluna in [c for c in silver.columns if silver[c].dtype == object or str(silver[c].dtype) in {"string", "str"}]:
        silver[coluna] = silver[coluna].astype("string").str.strip()

    motivos = pd.Series("", index=silver.index, dtype="string")

    def marcar(mascara: pd.Series, motivo: str) -> None:
        nonlocal motivos
        mascara = mascara.fillna(True)
        motivos.loc[mascara] = motivos.loc[mascara].where(
            motivos.loc[mascara].eq(""), motivos.loc[mascara] + ";"
        ) + motivo

    for coluna in CHAVES[nome]:
        marcar(silver[coluna].isna() | silver[coluna].astype("string").eq(""), f"chave_nula:{coluna}")

    duplicada = silver.duplicated(CHAVES[nome], keep="first")
    marcar(duplicada, "chave_duplicada")

    if "id_cd" in silver:
        marcar(~silver["id_cd"].isin(referencias["cds"]), "cd_orfao")
    if "id_canal" in silver:
        marcar(~silver["id_canal"].isin(referencias["canais"]), "canal_orfao")
    if "sku" in silver and nome != "dim_produto":
        marcar(~silver["sku"].isin(referencias["skus"]), "sku_orfao")

    colunas_quantidade = [c for c in silver.columns if c.startswith("qtd_") or c.endswith("_caixas")]
    for coluna in colunas_quantidade:
        valores = pd.to_numeric(silver[coluna], errors="coerce")
        marcar(valores.isna() | (valores < 0), f"quantidade_invalida:{coluna}")
        silver[coluna] = valores

    if nome == "fato_demanda_semanal":
        marcar(silver["qtd_faturada_caixas"] > silver["qtd_pedida_caixas"], "faturado_maior_pedido")
        marcar(silver["qtd_entregue_caixas"] > silver["qtd_faturada_caixas"], "entregue_maior_faturado")
    if nome == "fato_forecast_mensal":
        marcar(silver["lag_meses"].isna() | ~silver["lag_meses"].isin([1, 2, 3]), "lag_invalido")
        marcar(silver["demanda_real_caixas"] <= 0, "demanda_real_invalida")
    if nome == "dim_produto":
        marcar(silver["preco_caixa"] <= 0, "preco_invalido")
        marcar(silver["custo_caixa"] < 0, "custo_invalido")
        marcar(~silver["margem_pct"].between(0, 1), "margem_invalida")

    quarentena = silver[motivos.ne("")].copy()
    quarentena["motivo_rejeicao"] = motivos[motivos.ne("")]
    silver = silver[motivos.eq("")].copy()
    silver["_processado_em"] = datetime.now(timezone.utc).isoformat()
    return silver, quarentena


def construir_silver(fontes: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    referencias = {
        "cds": set(fontes["dim_cd"]["id_cd"].astype(str)),
        "canais": set(fontes["dim_canal"]["id_canal"].astype(str)),
        "skus": set(fontes["dim_produto"]["sku"].astype(str)),
    }
    silver, quarentena = {}, {}
    for nome, tabela in fontes.items():
        limpa, rejeitada = validar_e_limpar(nome, tabela, referencias)
        silver[nome] = limpa
        quarentena[nome] = rejeitada
        escrever_tabela(limpa, LAKEHOUSE_DIR / "silver" / nome, nome)
        destino_q = LAKEHOUSE_DIR / "silver" / "_quarentena" / nome
        if destino_q.exists():
            shutil.rmtree(destino_q)
        if not rejeitada.empty:
            escrever_parquet(rejeitada, destino_q / "dados.parquet")
    return silver, quarentena


def construir_gold(silver: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    gold: dict[str, pd.DataFrame] = {}

    # Dimensões e fatos de consumo mantêm o grão necessário ao simulador.
    for nome in [
        "dim_cd",
        "dim_canal",
        "dim_produto",
        "fato_demanda_semanal",
        "fato_forecast_mensal",
        "fato_promocoes",
        "estoque_snapshot",
        "capacidade_semanal",
    ]:
        tabela = silver[nome].drop(columns=["_processado_em"], errors="ignore").copy()
        gold[nome] = tabela
        escrever_tabela(tabela, LAKEHOUSE_DIR / "gold" / nome, nome)

    demanda = silver["fato_demanda_semanal"].copy()
    demanda["mes_referencia"] = demanda["semana"].dt.to_period("M").dt.to_timestamp()
    kpi_demanda = (
        demanda.groupby(["mes_referencia", "id_cd", "familia", "id_canal"], as_index=False)
        .agg(
            demanda_pedida_caixas=("qtd_pedida_caixas", "sum"),
            demanda_faturada_caixas=("qtd_faturada_caixas", "sum"),
            demanda_entregue_caixas=("qtd_entregue_caixas", "sum"),
            cancelada_caixas=("qtd_cancelada_caixas", "sum"),
            devolvida_caixas=("qtd_devolvida_caixas", "sum"),
            semanas_promocao=("promocao", "sum"),
        )
    )
    kpi_demanda["fill_rate"] = (
        kpi_demanda["demanda_entregue_caixas"] / kpi_demanda["demanda_pedida_caixas"]
    )
    kpi_demanda["atendimento_faturamento"] = (
        kpi_demanda["demanda_faturada_caixas"] / kpi_demanda["demanda_pedida_caixas"]
    )
    gold["gold_kpi_demanda_mensal"] = kpi_demanda
    escrever_particionado(
        kpi_demanda,
        LAKEHOUSE_DIR / "gold" / "gold_kpi_demanda_mensal",
        "mes_referencia",
    )

    forecast = silver["fato_forecast_mensal"].copy()
    linhas = []
    for (lag, cd, familia), grupo in forecast.groupby(["lag_meses", "id_cd", "familia"]):
        real = grupo["demanda_real_caixas"].sum()
        wmape_est = (grupo["forecast_estatistico_caixas"] - grupo["demanda_real_caixas"]).abs().sum() / real
        wmape_cons = (grupo["forecast_consenso_caixas"] - grupo["demanda_real_caixas"]).abs().sum() / real
        linhas.append(
            {
                "lag_meses": int(lag),
                "id_cd": cd,
                "familia": familia,
                "demanda_real_caixas": real,
                "wmape_estatistico": wmape_est,
                "wmape_consenso": wmape_cons,
                "vies_consenso": (
                    grupo["forecast_consenso_caixas"] - grupo["demanda_real_caixas"]
                ).sum() / real,
                "fva_pp": (wmape_est - wmape_cons) * 100,
            }
        )
    kpi_forecast = pd.DataFrame(linhas)
    gold["gold_kpi_forecast"] = kpi_forecast
    escrever_tabela(kpi_forecast, LAKEHOUSE_DIR / "gold" / "gold_kpi_forecast", "gold_kpi_forecast")

    estoque = silver["estoque_snapshot"].drop(columns=["_processado_em"], errors="ignore").copy()
    estoque["valor_estoque_disponivel"] = (
        estoque["estoque_disponivel_caixas"] * estoque["custo_caixa"]
    )
    estoque["risco_estoque"] = "Normal"
    estoque.loc[estoque["cobertura_dias"] < 5, "risco_estoque"] = "Ruptura"
    estoque.loc[estoque["cobertura_dias"] > 45, "risco_estoque"] = "Excesso"
    estoque.loc[estoque["dias_para_vencer"] < 45, "risco_estoque"] = "Validade"
    gold["gold_kpi_estoque_risco"] = estoque
    escrever_tabela(
        estoque,
        LAKEHOUSE_DIR / "gold" / "gold_kpi_estoque_risco",
        "gold_kpi_estoque_risco",
    )

    cenarios_path = BASE_DIR / "resultados_cenarios.csv"
    if cenarios_path.exists():
        cenarios = pd.read_csv(cenarios_path)
        gold["gold_cenarios_sop"] = cenarios
        escrever_tabela(cenarios, LAKEHOUSE_DIR / "gold" / "gold_cenarios_sop", "gold_cenarios_sop")

    calendario = pd.DataFrame(
        {"data": pd.date_range("2024-01-01", "2027-06-30", freq="D")}
    )
    calendario["id_data"] = calendario["data"].dt.strftime("%Y%m%d").astype(int)
    calendario["ano"] = calendario["data"].dt.year
    calendario["mes"] = calendario["data"].dt.month
    meses = {1:"janeiro",2:"fevereiro",3:"março",4:"abril",5:"maio",6:"junho",7:"julho",8:"agosto",9:"setembro",10:"outubro",11:"novembro",12:"dezembro"}
    calendario["nome_mes"] = calendario["mes"].map(meses)
    calendario["semana_inicio"] = calendario["data"] - pd.to_timedelta(
        [d.weekday() for d in calendario["data"]], unit="D"
    )
    calendario["dia_semana"] = [d.weekday() + 1 for d in calendario["data"]]
    calendario["fim_de_semana"] = calendario["dia_semana"] >= 6
    gold["dcalendario"] = calendario
    escrever_tabela(calendario, LAKEHOUSE_DIR / "gold" / "dcalendario", "dcalendario")
    return gold



def tipo_athena(dtype) -> str:
    texto = str(dtype)
    if texto.startswith("datetime64"):
        return "timestamp"
    if texto in {"int64", "int32", "Int64"}:
        return "bigint"
    if texto.startswith("float"):
        return "double"
    if texto in {"bool", "boolean"}:
        return "boolean"
    return "string"


def gerar_ddl_athena(gold: dict[str, pd.DataFrame]) -> Path:
    """Gera DDL externo da Gold para Glue Data Catalog/Athena."""
    particionadas = {
        "fato_demanda_semanal",
        "fato_forecast_mensal",
        "fato_promocoes",
        "capacidade_semanal",
        "gold_kpi_demanda_mensal",
    }
    linhas = [
        "-- Lakehouse S&OP de Bebidas — Gold",
        "-- Substitua SEU-BUCKET-AQUI pelo bucket real antes de executar.",
        "CREATE DATABASE IF NOT EXISTS sop_bebidas_gold;",
        "",
    ]
    for nome, tabela in gold.items():
        colunas = ",\n  ".join(
            f"`{coluna}` {tipo_athena(tabela[coluna].dtype)}" for coluna in tabela.columns
        )
        particao = "\nPARTITIONED BY (`ano` int, `mes` int)" if nome in particionadas else ""
        linhas.extend(
            [
                f"DROP TABLE IF EXISTS sop_bebidas_gold.{nome};",
                f"CREATE EXTERNAL TABLE sop_bebidas_gold.{nome} (",
                f"  {colunas}",
                f"){particao}",
                "STORED AS PARQUET",
                f"LOCATION 's3://SEU-BUCKET-AQUI/sop-bebidas/gold/{nome}/';",
                "",
            ]
        )
        if nome in particionadas:
            linhas.extend([f"MSCK REPAIR TABLE sop_bebidas_gold.{nome};", ""])
    destino = LAKEHOUSE_DIR / "_metadados" / "criar_tabelas_athena.sql"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(linhas), encoding="utf-8")
    return destino


def gerar_catalogo(
    fontes: dict[str, pd.DataFrame],
    silver: dict[str, pd.DataFrame],
    quarentena: dict[str, pd.DataFrame],
    gold: dict[str, pd.DataFrame],
) -> dict:
    tabelas = []
    for camada, conjunto in [("bronze", fontes), ("silver", silver), ("gold", gold)]:
        for nome, tabela in conjunto.items():
            pasta = LAKEHOUSE_DIR / camada / nome
            arquivos = sorted(pasta.rglob("*.parquet")) if pasta.exists() else []
            tabelas.append(
                {
                    "camada": camada,
                    "tabela": nome,
                    "linhas": int(len(tabela)),
                    "colunas": [str(c) for c in tabela.columns],
                    "arquivos_parquet": len(arquivos),
                    "bytes": int(sum(a.stat().st_size for a in arquivos)),
                    "particionado_ano_mes": nome in PARTICOES or nome == "gold_kpi_demanda_mensal",
                    "chave": CHAVES.get(nome, []),
                }
            )

    manifesto = []
    for arquivo in sorted(LAKEHOUSE_DIR.rglob("*.parquet")):
        manifesto.append(
            {
                "caminho_relativo": str(arquivo.relative_to(LAKEHOUSE_DIR)),
                "bytes": arquivo.stat().st_size,
                "sha256": sha256(arquivo),
            }
        )

    catalogo = {
        "nome": "Lakehouse S&OP de Bebidas",
        "descricao": "Dados sintéticos de demanda, forecast, estoque, capacidade e cenários S&OP.",
        "gerado_em": datetime.now(timezone.utc).isoformat(),
        "formato": "Apache Parquet",
        "prefixo_s3_sugerido": "sop-bebidas/",
        "tabelas": tabelas,
        "quarentena": {nome: int(len(tabela)) for nome, tabela in quarentena.items()},
        "manifesto_arquivos": manifesto,
    }
    metadados = LAKEHOUSE_DIR / "_metadados"
    metadados.mkdir(parents=True, exist_ok=True)
    (metadados / "catalogo_lakehouse.json").write_text(
        json.dumps(catalogo, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pd.DataFrame(manifesto).to_csv(metadados / "manifesto_arquivos.csv", index=False)
    return catalogo


def main() -> None:
    fontes = ler_fontes()
    lote = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    construir_bronze(fontes, lote)
    silver, quarentena = construir_silver(fontes)
    gold = construir_gold(silver)
    gerar_ddl_athena(gold)
    catalogo = gerar_catalogo(fontes, silver, quarentena, gold)

    total_arquivos = len(catalogo["manifesto_arquivos"])
    total_bytes = sum(item["bytes"] for item in catalogo["manifesto_arquivos"])
    print(f"Lakehouse criado em {LAKEHOUSE_DIR}")
    print(f"Arquivos Parquet: {total_arquivos}")
    print(f"Tamanho total: {total_bytes / 1024 / 1024:.2f} MB")
    print("Quarentena:", catalogo["quarentena"])
    for item in catalogo["tabelas"]:
        if item["camada"] == "gold":
            print(f"gold/{item['tabela']}: {item['linhas']:,} linhas, {item['arquivos_parquet']} arquivo(s)")


if __name__ == "__main__":
    main()
