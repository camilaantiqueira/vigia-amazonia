"""Limites dos estados (IBGE), para o mapa destacar o estado selecionado.

Baixa uma vez a malha simplificada do IBGE e guarda em dados_brutos/ibge/estados.geojson.
Publica territorios/estados.geojson com: uf, nome, a caixa do estado e um ponto para o rótulo.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import geopandas as gpd

from territorios.car_wfs import UF_POR_CODIGO

log = logging.getLogger("territorios.estados")

URL_BRASIL = ("https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR"
              "?formato=application/vnd.geo%2Bjson&intrarregiao=UF&qualidade=minima")
URL_ESTADO = ("https://servicodados.ibge.gov.br/api/v3/malhas/estados/{cod}"
              "?formato=application/vnd.geo%2Bjson&qualidade=minima")
NOMES = {
    "AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará",
    "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MG": "Minas Gerais",
    "MS": "Mato Grosso do Sul", "MT": "Mato Grosso", "PA": "Pará", "PB": "Paraíba", "PE": "Pernambuco",
    "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RO": "Rondônia",
    "RR": "Roraima", "RS": "Rio Grande do Sul", "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo",
    "TO": "Tocantins",
}


def _baixar_json(url: str):
    import requests

    r = requests.get(url, timeout=120, headers={"User-Agent": "VigiaAmazonia/0.1"})
    r.raise_for_status()
    return r.json()


def baixar_malha(pasta: Path, baixar=None) -> dict:
    """Malha dos estados; uma chamada para o Brasil todo, ou uma por estado se ela falhar."""
    baixar = baixar or _baixar_json
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "estados.geojson"
    if arq.is_file():
        return json.loads(arq.read_text(encoding="utf-8"))
    try:
        malha = baixar(URL_BRASIL)
        if not malha.get("features"):
            raise ValueError("malha vazia")
    except Exception as e:
        log.info("estados: malha do Brasil indisponível (%s); baixando estado por estado", e)
        feats = []
        for cod in UF_POR_CODIGO:
            m = baixar(URL_ESTADO.format(cod=cod))
            for f in m.get("features", []):
                f["properties"] = {"codarea": cod}
                feats.append(f)
        malha = {"type": "FeatureCollection", "features": feats}
    arq.write_text(json.dumps(malha), encoding="utf-8")
    return malha


def estados(malha: dict) -> gpd.GeoDataFrame:
    g = gpd.GeoDataFrame.from_features(malha["features"], crs="EPSG:4674").to_crs("EPSG:4326")
    g["uf"] = g["codarea"].astype(str).str[:2].map(UF_POR_CODIGO)
    g = g[g["uf"].notna()].dissolve(by="uf", as_index=False)
    ponto = g.geometry.representative_point()
    g["nome"] = g["uf"].map(NOMES)
    g["rotulo_x"], g["rotulo_y"] = ponto.x.round(4), ponto.y.round(4)
    g["caixa"] = [json.dumps([round(v, 4) for v in b]) for b in g.geometry.bounds.values]
    g["geometry"] = g.geometry.simplify(0.01, preserve_topology=True)
    return g[["uf", "nome", "rotulo_x", "rotulo_y", "caixa", "geometry"]]
