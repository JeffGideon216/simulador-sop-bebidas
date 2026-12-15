"""Envia o lakehouse local do S&OP para o S3, com dry-run por padrão.

Uso seguro:
    python enviar_lakehouse_s3.py
    python enviar_lakehouse_s3.py --executar

Credenciais nunca entram no código: o script usa o perfil local da AWS CLI.
"""

from __future__ import annotations

import argparse
import os
import hashlib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LAKEHOUSE_DIR = BASE_DIR / "lakehouse"
BUCKET_PADRAO = os.environ.get("SOP_BUCKET", "SEU-BUCKET-AQUI")
PREFIXO_PADRAO = "sop-bebidas"
REGIAO_PADRAO = "us-east-2"
PERFIL_PADRAO = "lakehouse"


def sha256(arquivo: Path) -> str:
    digest = hashlib.sha256()
    with arquivo.open("rb") as stream:
        for bloco in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def listar_arquivos(somente_gold: bool = False, somente_limpos: bool = False) -> list[Path]:
    if somente_limpos:
        pastas = [LAKEHOUSE_DIR / "silver", LAKEHOUSE_DIR / "gold", LAKEHOUSE_DIR / "_metadados"]
    elif somente_gold:
        pastas = [LAKEHOUSE_DIR / "gold", LAKEHOUSE_DIR / "_metadados"]
    else:
        pastas = [LAKEHOUSE_DIR]
    arquivos: list[Path] = []
    for pasta in pastas:
        arquivos.extend(path for path in pasta.rglob("*") if path.is_file())
    return sorted(set(arquivos))


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload do Lakehouse S&OP para S3")
    parser.add_argument("--bucket", default=BUCKET_PADRAO)
    parser.add_argument("--prefixo", default=PREFIXO_PADRAO)
    parser.add_argument("--regiao", default=REGIAO_PADRAO)
    parser.add_argument("--perfil", default=PERFIL_PADRAO)
    parser.add_argument("--somente-gold", action="store_true")
    parser.add_argument(
        "--somente-limpos",
        action="store_true",
        help="Envia apenas Silver + Gold + metadados, sem Bronze.",
    )
    parser.add_argument(
        "--executar",
        action="store_true",
        help="Sem esta opção, apenas mostra o dry-run e não envia nada.",
    )
    args = parser.parse_args()

    if not LAKEHOUSE_DIR.exists():
        raise SystemExit("Pasta lakehouse/ não existe. Rode antes: python construir_lakehouse.py")

    arquivos = listar_arquivos(args.somente_gold, args.somente_limpos)
    total_bytes = sum(arquivo.stat().st_size for arquivo in arquivos)
    print(f"Arquivos locais: {len(arquivos)}")
    print(f"Tamanho total: {total_bytes / 1024 / 1024:.2f} MB")
    print(f"Destino: s3://{args.bucket}/{args.prefixo.strip('/')}/")
    print(f"Região: {args.regiao} | Perfil local: {args.perfil}")

    if not args.executar:
        print("\nDRY-RUN: nada foi enviado. Use --executar para confirmar o upload.")
        for arquivo in arquivos[:15]:
            print("-", arquivo.relative_to(LAKEHOUSE_DIR))
        if len(arquivos) > 15:
            print(f"... e mais {len(arquivos) - 15} arquivos")
        return

    try:
        import boto3
    except ImportError as exc:
        raise SystemExit("Instale boto3: pip install -r requirements.txt") from exc

    sessao = boto3.Session(profile_name=args.perfil, region_name=args.regiao)
    s3 = sessao.client("s3")
    enviados = 0
    ignorados = 0
    for arquivo in arquivos:
        relativo = arquivo.relative_to(LAKEHOUSE_DIR).as_posix()
        chave = f"{args.prefixo.strip('/')}/{relativo}"
        checksum = sha256(arquivo)
        try:
            existente = s3.head_object(Bucket=args.bucket, Key=chave)
            if existente.get("Metadata", {}).get("sha256") == checksum:
                ignorados += 1
                continue
        except s3.exceptions.ClientError as exc:
            if exc.response["Error"]["Code"] not in {"404", "NoSuchKey", "NotFound"}:
                raise
        s3.upload_file(
            str(arquivo),
            args.bucket,
            chave,
            ExtraArgs={"Metadata": {"sha256": checksum}},
        )
        enviados += 1
        print(f"Enviado: {chave}")

    print(f"\nConcluído. Enviados/atualizados: {enviados}. Sem alteração: {ignorados}.")


if __name__ == "__main__":
    main()
