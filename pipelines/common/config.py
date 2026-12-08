"""Configuração dos pipelines, lida de variáveis de ambiente.

No computador, os valores vêm do arquivo .env na raiz do repositório.
Na nuvem (Cloud Run), vêm do Secret Manager, injetados como variáveis de ambiente.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def carregar_env() -> None:
    """Lê o primeiro .env encontrado subindo a partir da pasta atual.

    Não sobrescreve variáveis que já existem no ambiente (as da nuvem têm prioridade).
    """
    pasta = Path.cwd().resolve()
    for p in [pasta, *pasta.parents]:
        arq = p / ".env"
        if arq.is_file():
            for linha in arq.read_text(encoding="utf-8").splitlines():
                linha = linha.strip()
                if not linha or linha.startswith("#") or "=" not in linha:
                    continue
                chave, valor = linha.split("=", 1)
                os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))
            return


@dataclass(frozen=True)
class Config:
    r2_account_id: str
    r2_key_id: str
    r2_secret: str
    r2_bucket: str
    saida_local: str  # pasta local; vazia = enviar ao R2
    firms_map_key: str

    @property
    def usa_r2(self) -> bool:
        return not self.saida_local


def ler_config() -> Config:
    carregar_env()
    cfg = Config(
        r2_account_id=os.getenv("R2_ACCOUNT_ID", ""),
        r2_key_id=os.getenv("R2_KEY_ID", ""),
        r2_secret=os.getenv("R2_SECRET", ""),
        r2_bucket=os.getenv("R2_BUCKET", "vigia-mapas"),
        saida_local=os.getenv("SAIDA_LOCAL", ""),
        firms_map_key=os.getenv("FIRMS_MAP_KEY", ""),
    )
    if cfg.usa_r2:
        faltando = [n for n, v in [("R2_ACCOUNT_ID", cfg.r2_account_id), ("R2_KEY_ID", cfg.r2_key_id), ("R2_SECRET", cfg.r2_secret)] if not v]
        if faltando:
            raise SystemExit(
                "Faltam variáveis do R2: " + ", ".join(faltando)
                + ". Preencha o .env ou defina SAIDA_LOCAL=saida para gravar numa pasta local."
            )
    return cfg
