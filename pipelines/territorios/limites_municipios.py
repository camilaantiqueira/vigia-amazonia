"""Limites e nomes dos municípios do Norte e do Nordeste (IBGE), para o mapa.

Usa a malha simplificada do IBGE, baixada uma vez por estado e guardada em
dados_brutos/ibge/municipios_<uf>.geojson (a mesma de municipios_com_fogo).

Publica:
  territorios/municipios.pmtiles          contornos, em quadradinhos (o site baixa só o que está na tela)
  territorios/municipios_rotulos.geojson  um ponto por município, para o nome da cidade
  territorios/municipios.geojson          contornos simplificados, para os incêndios saberem o município
"""
from __future__ import annotations

import logging

import geopandas as gpd
import pandas as pd

from territorios import municipios_com_fogo as mcf

log = logging.getLogger("territorios.municipios")

UFS = mcf.NORTE_NORDESTE.split(",")
SIMPLIFICAR_GRAUS = 0.001  # ~100 m: a malha "mínima" do IBGE já é leve
ZOOM = (6, 12)


def montar(ufs=UFS, carregar=mcf.municipios) -> tuple[gpd.GeoDataFrame, dict]:
    """Junta os municípios dos estados pedidos. Um estado que falhar não derruba os outros."""
    partes, falhas = [], {}
    for uf in ufs:
        try:
            partes.append(carregar(uf)[["codigo", "nome", "uf", "geometry"]])
        except Exception as e:  # IBGE fora do ar para um estado
            log.warning("municípios de %s: %s", uf, e)
            falhas[uf] = str(e)[:200]
    if not partes:
        return gpd.GeoDataFrame(columns=["codigo", "nome", "uf", "geometry"], geometry="geometry", crs="EPSG:4326"), falhas
    g = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    g["codigo"] = g["codigo"].astype(str)
    g["geometry"] = g.geometry.simplify(SIMPLIFICAR_GRAUS, preserve_topology=True).make_valid()
    return g, falhas


def rotulos(g: gpd.GeoDataFrame) -> dict:
    """Um ponto dentro de cada município, para escrever o nome."""
    pt = g.geometry.representative_point()
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(p.x, 4), round(p.y, 4)]},
         "properties": {"nome": n, "uf": u}} for p, n, u in zip(pt, g["nome"], g["uf"])]}


def publicar(arm, falhas: dict, carregar=mcf.municipios) -> int:
    from common.blocos import gerar_pmtiles
    from territorios.main import para_geojson

    g, erros = montar(carregar=carregar)
    if erros:
        falhas["municipios"] = erros
    if g.empty:
        return 0
    arm.gravar_json("territorios/municipios.geojson", para_geojson(g), "application/geo+json", cache_segundos=86400)
    arm.gravar_json("territorios/municipios_rotulos.geojson", rotulos(g), "application/geo+json", cache_segundos=86400)
    arm.gravar("territorios/municipios.pmtiles", gerar_pmtiles(g, "municipios", *ZOOM),
               "application/vnd.pmtiles", cache_segundos=86400)
    log.info("municípios: %d publicados", len(g))
    return len(g)
