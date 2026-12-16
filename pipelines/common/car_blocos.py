"""CAR guardado em pedaços (blocos) de 0,25° x 0,25° (~28 km), para os incêndios lerem só o
que fica perto do fogo.

Cada bloco é um GeoPackage pequeno em territorios/car/blocos/<UF>/<x>_<y>.gpkg, com todos os
atributos de cada imóvel (os incêndios leem só o código e o risco). Um imóvel que
atravessa a borda entra em todos os blocos que toca; quem lê junta e tira as repetições
pelo código. A lista de blocos de cada estado fica em territorios/car/estados.json.
"""
from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

PASSO_BLOCOS = 0.25  # graus: menor = lê menos dados por rodada, mas com mais arquivos


def nome_bloco(ix: int, iy: int) -> str:
    return f"{ix}_{iy}"


def chave_bloco(uf: str, nome: str) -> str:
    return f"territorios/car/blocos/{uf}/{nome}.gpkg"


def dividir(car: gpd.GeoDataFrame, passo: float = PASSO_BLOCOS) -> dict[str, gpd.GeoDataFrame]:
    """Separa os imóveis por bloco (pela caixa de cada imóvel, sem deixar nenhum de fora)."""
    car = car.to_crs("EPSG:4326")
    b = car.geometry.bounds
    x0, x1 = np.floor(b["minx"] / passo).astype(int), np.floor(b["maxx"] / passo).astype(int)
    y0, y1 = np.floor(b["miny"] / passo).astype(int), np.floor(b["maxy"] / passo).astype(int)
    linhas, nomes = [], []
    for i, (a, c, d, e) in enumerate(zip(x0, x1, y0, y1)):
        for ix in range(a, c + 1):
            for iy in range(d, e + 1):
                linhas.append(i)
                nomes.append(nome_bloco(ix, iy))
    sub = car.iloc[linhas].reset_index(drop=True)
    sub["_bloco"] = nomes
    return {n: g.drop(columns="_bloco").reset_index(drop=True) for n, g in sub.groupby("_bloco")}


def blocos_que_tocam(geom, passo: float = PASSO_BLOCOS) -> set[str]:
    """Nomes dos blocos que a área (ex.: a máscara em volta dos focos) toca."""
    nomes: set[str] = set()
    if geom is None:
        return nomes
    for parte in shapely.get_parts(geom):
        minx, miny, maxx, maxy = parte.bounds
        for ix in range(math.floor(minx / passo), math.floor(maxx / passo) + 1):
            for iy in range(math.floor(miny / passo), math.floor(maxy / passo) + 1):
                nomes.add(nome_bloco(ix, iy))
    return nomes


def juntar(partes: list[gpd.GeoDataFrame]) -> gpd.GeoDataFrame | None:
    partes = [p for p in partes if len(p)]
    if not partes:
        return None
    g = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    return g.drop_duplicates("codigo").reset_index(drop=True) if "codigo" in g else g
