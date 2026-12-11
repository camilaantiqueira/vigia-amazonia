"""Área de recorte dos dados.

Escolha a área pela variável de ambiente RECORTE (no .env ou na nuvem):

  norte_nordeste  (padrão) Norte, Nordeste e arredores: Amazônia Legal inteira,
                  todo o Nordeste, partes do Centro-Oeste e faixas de fronteira
                  dos países vizinhos.
  amazonia_legal  só a Amazônia Legal. Usa o polígono oficial do IBGE se existir em
                  pipelines/common/dados/amazonia_legal.geojson; senão, um retângulo.
  brasil          o Brasil inteiro e faixas de fronteira.

Os recortes por retângulo são de propósito largos: o foco é não perder incêndios
perto dos limites.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

ARQUIVO = Path(__file__).parent / "dados" / "amazonia_legal.geojson"

# oeste, sul, leste, norte (graus)
RETANGULOS = {
    "norte_nordeste": (-74.0, -18.5, -34.7, 5.3),
    "amazonia_legal": (-74.0, -18.1, -43.9, 5.3),
    "brasil": (-74.0, -33.8, -34.7, 5.3),
}
DESCRICOES = {
    "norte_nordeste": "Norte, Nordeste e arredores",
    "amazonia_legal": "Amazônia Legal",
    "brasil": "Brasil",
}
PADRAO = "norte_nordeste"


def recorte_escolhido() -> str:
    nome = os.getenv("RECORTE", PADRAO).strip() or PADRAO
    if nome not in RETANGULOS:
        raise SystemExit(f"RECORTE inválido: {nome!r}. Use um de: {', '.join(RETANGULOS)}.")
    return nome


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
def _poligonos_amazonia() -> tuple[list, tuple[float, float, float, float]] | None:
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


def descricao_recorte() -> str:
    nome = recorte_escolhido()
    if nome == "amazonia_legal" and _poligonos_amazonia() is not None:
        return "Amazônia Legal (polígono do IBGE)"
    return DESCRICOES[nome] + " (retângulo)"


def no_recorte(lon: float, lat: float) -> bool:
    nome = recorte_escolhido()
    if nome == "amazonia_legal":
        dados = _poligonos_amazonia()
        if dados is not None:
            polis, (o, s, l, n) = dados
            if not (o <= lon <= l and s <= lat <= n):
                return False
            return any(_no_poligono(lon, lat, p) for p in polis)
    o, s, l, n = RETANGULOS[nome]
    return o <= lon <= l and s <= lat <= n
