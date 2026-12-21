"""Refaz só o mapa (PMTiles) do CAR de um estado, a partir dos blocos já gerados na pasta local.

Serve para quando o territorios.main processou o estado inteiro, mas falhou só na hora de
gerar o PMTiles (por exemplo, falta de espaço na pasta temporária). Assim não precisa
baixar e processar o estado de novo.

    python -m territorios.refazer_pmtiles BA
    PMTILES_TMP=~/tmp_pmtiles python -m territorios.refazer_pmtiles BA   # pasta temporária noutro lugar

Precisa de SAIDA_LOCAL no .env (a pasta onde o territorios.main gravou os blocos).
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import shapely

from common import car_blocos
from common.armazenamento import Armazenamento
from common.blocos import gerar_pmtiles
from common.config import ler_config
from territorios.main import CAR_PMTILES_OPCOES, FONTES

log = logging.getLogger("refazer_pmtiles")


def ler_blocos(pasta: Path) -> gpd.GeoDataFrame:
    arquivos = sorted(pasta.glob("*.gpkg"))
    if not arquivos:
        raise SystemExit(f"Nenhum bloco em {pasta}. Rode o territorios.main para este estado antes.")
    log.info("lendo %d blocos de %s", len(arquivos), pasta)
    partes = [pyogrio.read_dataframe(a, layer="car") for a in arquivos]
    car = car_blocos.juntar(partes)
    del partes
    return car


def consertar(car: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Tira desenhos vazios e conserta os inválidos (buffer(0) mantém só polígonos)."""
    g = car.geometry.values
    car = car[~shapely.is_missing(g) & ~shapely.is_empty(g)].copy()
    invalidos = ~shapely.is_valid(car.geometry.values)
    if invalidos.any():
        log.info("consertando %d desenho(s) inválido(s)", int(invalidos.sum()))
        car.loc[invalidos, "geometry"] = shapely.buffer(car.geometry.values[invalidos], 0)
        g = car.geometry.values
        car = car[~shapely.is_empty(g)]
    return car.reset_index(drop=True)


def refazer(uf: str) -> None:
    cfg = ler_config()
    if not cfg.saida_local:
        raise SystemExit("Defina SAIDA_LOCAL no .env (a pasta onde estão os blocos).")
    arm = Armazenamento(cfg)
    pasta = Path(cfg.saida_local) / "territorios" / "car" / "blocos" / uf
    car = consertar(ler_blocos(pasta))
    log.info("%s: %d imóveis para o mapa", uf, len(car))
    tmp = os.environ.get("PMTILES_TMP") or None
    livre = shutil.disk_usage(tmp or "/tmp").free / 1e9
    log.info("espaço livre na pasta temporária (%s): %.1f GB", tmp or "/tmp", livre)
    zmin, zmax = FONTES["car"]["zoom"]
    dados = gerar_pmtiles(car, "car", zmin, zmax, CAR_PMTILES_OPCOES)
    arm.gravar(f"territorios/car/{uf}.pmtiles", dados, "application/vnd.pmtiles", cache_segundos=3600)
    log.info("pronto: territorios/car/%s.pmtiles (%.1f MB)", uf, len(dados) / 1e6)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("pyogrio").setLevel(logging.WARNING)
    if len(sys.argv) != 2:
        raise SystemExit("Uso: python -m territorios.refazer_pmtiles <UF>   (ex.: BA)")
    refazer(sys.argv[1].upper())
