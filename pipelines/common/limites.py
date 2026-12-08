"""Limite da Amazônia Legal, para recortar os dados.

Coloque o polígono oficial do IBGE em pipelines/common/dados/amazonia_legal.geojson
(baixe em https://www.ibge.gov.br/geociencias/cartas-e-mapas/mapas-regionais/15819-amazonia-legal.html,
converta para GeoJSON em EPSG:4326 e simplifique para algumas centenas de KB).

Enquanto o arquivo não existir, usa um retângulo que envolve a Amazônia Legal.
O retângulo inclui áreas de fora (partes do Nordeste e do Centro-Oeste), então
serve só para testes.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ARQUIVO = Path(__file__).parent / "dados" / "amazonia_legal.geojson"
RETANGULO = (-74.0, -18.1, -43.9, 5.3)  # oeste, sul, leste, norte


def _no_anel(x: float, y: float, anel: list) -> bool:
    dentro = False
    j = len(anel) - 1
    for i in range(len(anel)):
        xi, yi = anel[i][0], anel[i][1]
        xj, yj = anel[j][0], anel[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            dentro = not dentro
        j = i
    return dentro


def _no_poligono(x: float, y: float, poligono: list) -> bool:
    """poligono = [anel externo, buracos...] no formato GeoJSON."""
    if not _no_anel(x, y, poligono[0]):
        return False
    return not any(_no_anel(x, y, buraco) for buraco in poligono[1:])


@lru_cache(maxsize=1)
def _poligonos() -> tuple[list, tuple[float, float, float, float]] | None:
    if not ARQUIVO.is_file():
        return None
    gj = json.loads(ARQUIVO.read_text(encoding="utf-8"))
    geoms = [f["geometry"] for f in gj["features"]] if gj.get("type") == "FeatureCollection" else [gj.get("geometry", gj)]
    polis: list = []
    for g in geoms:
        if g["type"] == "Polygon":
            polis.append(g["coordinates"])
        elif g["type"] == "MultiPolygon":
            polis.extend(g["coordinates"])
    xs = [p[0] for poli in polis for p in poli[0]]
    ys = [p[1] for poli in polis for p in poli[0]]
    return polis, (min(xs), min(ys), max(xs), max(ys))


def usando_poligono_oficial() -> bool:
    return _poligonos() is not None


def na_amazonia_legal(lon: float, lat: float) -> bool:
    dados = _poligonos()
    if dados is None:
        o, s, l, n = RETANGULO
        return o <= lon <= l and s <= lat <= n
    polis, (o, s, l, n) = dados
    if not (o <= lon <= l and s <= lat <= n):
        return False
    return any(_no_poligono(lon, lat, p) for p in polis)
