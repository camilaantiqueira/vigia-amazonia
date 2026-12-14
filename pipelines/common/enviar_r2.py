"""Copia a pasta de saída local (SAIDA_LOCAL, por padrão `saida`) para o bucket do R2.

Uso, na pasta pipelines:
    python -m common.enviar_r2            # envia só o que é novo ou mudou
    python -m common.enviar_r2 --simular  # só mostra o que seria enviado

Precisa de R2_ACCOUNT_ID, R2_KEY_ID e R2_SECRET no .env (nunca no GitHub).
Cada arquivo leva a sua "impressão digital" (md5) nos metadados: na próxima vez, o que não
mudou não é enviado de novo, e a cota de gravações do R2 quase não é gasta.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path

from .config import carregar_env

TIPOS = {
    ".pmtiles": "application/vnd.pmtiles",
    ".geojson": "application/geo+json",
    ".json": "application/json",
    ".gpkg": "application/geopackage+sqlite3",
    ".csv": "text/csv; charset=utf-8",
}
# focos e incêndios mudam a cada rodada; terras e CAR, raramente
CACHE_CURTO = ("fogo/", "incendios/")


def tipo_de(nome: str) -> str:
    return TIPOS.get(Path(nome).suffix.lower(), "application/octet-stream")


def cache_de(chave: str) -> int:
    return 300 if chave.startswith(CACHE_CURTO) else 3600


def md5_de(arq: Path) -> str:
    h = hashlib.md5()
    with arq.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def arquivos(pasta: Path):
    """(chave no bucket, caminho local) de cada arquivo da pasta, com / como separador."""
    for arq in sorted(pasta.rglob("*")):
        if arq.is_file() and not arq.name.startswith("."):
            yield arq.relative_to(pasta).as_posix(), arq


def precisa_enviar(s3, bucket: str, chave: str, md5: str) -> bool:
    try:
        meta = s3.head_object(Bucket=bucket, Key=chave).get("Metadata", {})
    except Exception:  # ainda não existe no bucket
        return True
    return meta.get("md5") != md5


def enviar(pasta: Path, s3, bucket: str, simular: bool = False) -> dict:
    enviados, iguais, total_bytes = [], 0, 0
    for chave, arq in arquivos(pasta):
        md5 = md5_de(arq)
        if not precisa_enviar(s3, bucket, chave, md5):
            iguais += 1
            continue
        tamanho = arq.stat().st_size
        print(f"{'(simulação) ' if simular else ''}enviando {chave} ({tamanho / 1e6:.1f} MB)", flush=True)
        if not simular:
            s3.upload_file(str(arq), bucket, chave, ExtraArgs={
                "ContentType": tipo_de(chave),
                "CacheControl": f"public, max-age={cache_de(chave)}",
                "Metadata": {"md5": md5},
            })
        enviados.append(chave)
        total_bytes += tamanho
    return {"enviados": len(enviados), "sem_mudanca": iguais, "mb_enviados": round(total_bytes / 1e6, 1)}


def cliente_r2():
    import boto3

    faltando = [n for n in ("R2_ACCOUNT_ID", "R2_KEY_ID", "R2_SECRET") if not os.getenv(n)]
    if faltando:
        raise SystemExit("Faltam no .env: " + ", ".join(faltando))
    return boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET"],
        region_name="auto",
    )


def main():
    ap = argparse.ArgumentParser(description="Envia a pasta de saída local para o R2.")
    ap.add_argument("--simular", action="store_true", help="só mostra o que seria enviado")
    args = ap.parse_args()
    carregar_env()
    pasta = Path(os.getenv("SAIDA_LOCAL") or "saida")
    if not pasta.is_dir():
        raise SystemExit(f"Pasta {pasta} não encontrada. Rode os pipelines antes (fogo.main, territorios.main).")
    bucket = os.getenv("R2_BUCKET", "vigia-mapas")
    print(f"Enviando {pasta.resolve()} para o bucket {bucket}...")
    print("Resultado:", enviar(pasta, cliente_r2(), bucket, args.simular))


if __name__ == "__main__":
    main()
