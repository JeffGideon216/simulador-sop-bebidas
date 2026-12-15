"""Cria as tabelas Gold do S&OP no Athena e executa validações.

Pré-requisito: lakehouse enviado ao S3 com ``enviar_lakehouse_s3.py --executar``.
Uso:
    python criar_e_validar_athena_sop.py --dry-run
    python criar_e_validar_athena_sop.py
"""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DDL_PATH = BASE_DIR / "lakehouse" / "_metadados" / "criar_tabelas_athena.sql"
BUCKET_PADRAO = os.environ.get("SOP_BUCKET", "SEU-BUCKET-AQUI")
REGIAO_PADRAO = "us-east-2"
PERFIL_PADRAO = "lakehouse"

VALIDACOES = {
    "linhas_demanda": "SELECT COUNT(*) AS linhas FROM sop_bebidas_gold.fato_demanda_semanal",
    "fill_rate_historico": """
        SELECT CAST(SUM(qtd_entregue_caixas) AS DOUBLE) / SUM(qtd_pedida_caixas) AS fill_rate
        FROM sop_bebidas_gold.fato_demanda_semanal
    """,
    "forecast_lag1": """
        SELECT familia, wmape_consenso, vies_consenso, fva_pp
        FROM sop_bebidas_gold.gold_kpi_forecast
        WHERE lag_meses = 1
        ORDER BY wmape_consenso DESC
    """,
    "cenarios": """
        SELECT cenario, fill_rate, margem_perdida, custo_logistico
        FROM sop_bebidas_gold.gold_cenarios_sop
        ORDER BY fill_rate DESC
    """,
}


def dividir_sql(sql: str) -> list[str]:
    comandos = []
    for trecho in sql.split(";"):
        limpo = "\n".join(
            linha for linha in trecho.splitlines() if not linha.strip().startswith("--")
        ).strip()
        if limpo:
            comandos.append(limpo)
    return comandos


def executar(athena, sql: str, output: str) -> str:
    resposta = athena.start_query_execution(
        QueryString=sql,
        ResultConfiguration={"OutputLocation": output},
    )
    query_id = resposta["QueryExecutionId"]
    while True:
        estado = athena.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]["Status"]
        if estado["State"] == "SUCCEEDED":
            return query_id
        if estado["State"] in {"FAILED", "CANCELLED"}:
            raise RuntimeError(estado.get("StateChangeReason", "Consulta Athena falhou"))
        time.sleep(1.5)


def mostrar_resultado(athena, query_id: str) -> None:
    resultado = athena.get_query_results(QueryExecutionId=query_id)
    linhas = resultado["ResultSet"]["Rows"]
    for linha in linhas:
        valores = [celula.get("VarCharValue", "") for celula in linha["Data"]]
        print(" | ".join(valores))


def main() -> None:
    parser = argparse.ArgumentParser(description="Criar e validar tabelas Athena do S&OP")
    parser.add_argument("--bucket", default=BUCKET_PADRAO)
    parser.add_argument("--regiao", default=REGIAO_PADRAO)
    parser.add_argument("--perfil", default=PERFIL_PADRAO)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not DDL_PATH.exists():
        raise SystemExit("DDL não encontrado. Rode antes: python construir_lakehouse.py")

    ddl = DDL_PATH.read_text(encoding="utf-8").replace("SEU-BUCKET-AQUI", args.bucket)
    comandos = dividir_sql(ddl)
    output = f"s3://{args.bucket}/sop-bebidas/athena-results/"
    print(f"Comandos DDL/partições: {len(comandos)}")
    print(f"Resultados Athena: {output}")
    if args.dry_run:
        print("DRY-RUN: nenhuma consulta foi executada.")
        return

    try:
        import boto3
    except ImportError as exc:
        raise SystemExit("Instale boto3: pip install -r requirements.txt") from exc

    sessao = boto3.Session(profile_name=args.perfil, region_name=args.regiao)
    athena = sessao.client("athena")
    for indice, comando in enumerate(comandos, start=1):
        print(f"[{indice}/{len(comandos)}] {comando.splitlines()[0][:100]}")
        executar(athena, comando, output)

    for nome, consulta in VALIDACOES.items():
        print(f"\nValidação: {nome}")
        query_id = executar(athena, consulta, output)
        mostrar_resultado(athena, query_id)


if __name__ == "__main__":
    main()
