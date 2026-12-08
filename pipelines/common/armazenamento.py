"""Leitura e gravação dos arquivos publicados: no Cloudflare R2 ou numa pasta local.

O R2 usa a mesma API do Amazon S3, por isso o cliente é o boto3.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Config


class Armazenamento:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._s3 = None
        if cfg.usa_r2:
            import boto3  # importado só quando necessário (os testes não precisam dele)

            self._s3 = boto3.client(
                "s3",
                endpoint_url=f"https://{cfg.r2_account_id}.r2.cloudflarestorage.com",
                aws_access_key_id=cfg.r2_key_id,
                aws_secret_access_key=cfg.r2_secret,
                region_name="auto",
            )

    # --- bytes ---
    def ler(self, chave: str) -> bytes | None:
        """Devolve o conteúdo do arquivo, ou None se ele ainda não existir."""
        if self._s3 is None:
            arq = Path(self.cfg.saida_local) / chave
            return arq.read_bytes() if arq.is_file() else None
        try:
            obj = self._s3.get_object(Bucket=self.cfg.r2_bucket, Key=chave)
            return obj["Body"].read()
        except self._s3.exceptions.NoSuchKey:
            return None

    def gravar(self, chave: str, dados: bytes, tipo: str, cache_segundos: int = 300) -> None:
        if self._s3 is None:
            arq = Path(self.cfg.saida_local) / chave
            arq.parent.mkdir(parents=True, exist_ok=True)
            arq.write_bytes(dados)
            return
        self._s3.put_object(
            Bucket=self.cfg.r2_bucket,
            Key=chave,
            Body=dados,
            ContentType=tipo,
            CacheControl=f"public, max-age={cache_segundos}",
        )

    # --- JSON ---
    def ler_json(self, chave: str) -> Any | None:
        dados = self.ler(chave)
        return json.loads(dados) if dados else None

    def gravar_json(self, chave: str, obj: Any, tipo: str = "application/json", cache_segundos: int = 300) -> None:
        dados = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.gravar(chave, dados, tipo, cache_segundos)
