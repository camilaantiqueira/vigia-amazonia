"""Lista os municípios com mais incêndios agora, para escolher onde baixar o CAR.

Usa o resultado do pipeline de incêndios (rode antes `python -m fogo.main`) e os
limites dos municípios do IBGE (baixados uma vez e guardados em dados_brutos/ibge/).

Rodar, na pasta pipelines/:
    python -m territorios.municipios_com_fogo                 # Norte e Nordeste
    python -m territorios.municipios_com_fogo --ufs MA,PI     # só alguns estados
    python -m territorios.municipios_com_fogo --top 30

No final aparece uma linha pronta para colar no .env (CAR_MUNICIPIOS=...).
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import geopandas as gpd
import pandas as pd

from territorios.car_wfs import UF_POR_CODIGO

log = logging.getLogger("municipios_com_fogo")

PASTA_IBGE = Path(__file__).resolve().parent.parent / "dados_brutos" / "ibge"
URL_MALHA = ("https://servicodados.ibge.gov.br/api/v3/malhas/estados/{cod}"
             "?formato=application/vnd.geo%2Bjson&intrarregiao=municipio&qualidade=minima")
URL_NOMES = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{cod}/municipios"
CODIGO_POR_UF = {uf: cod for cod, uf in UF_POR_CODIGO.items()}
NORTE_NORDESTE = "AC,AM,AP,PA,RO,RR,TO,MA,PI,CE,RN,PB,PE,AL,SE,BA"


def _baixar_json(url: str):
    import requests

    r = requests.get(url, timeout=120, headers={"User-Agent": "VigiaAmazonia/0.1"})
    r.raise_for_status()
    return r.json()


def municipios(uf: str, baixar=_baixar_json) -> gpd.GeoDataFrame:
    """Limites e nomes dos municípios de um estado (guardados depois do primeiro download)."""
    cod = CODIGO_POR_UF[uf]
    PASTA_IBGE.mkdir(parents=True, exist_ok=True)
    arq = PASTA_IBGE / f"municipios_{uf.lower()}.geojson"
    if not arq.is_file():
        malha = baixar(URL_MALHA.format(cod=cod))
        try:
            nomes = {str(m["id"]): m["nome"] for m in baixar(URL_NOMES.format(cod=cod))}
        except Exception as e:  # sem nomes ainda dá para usar os códigos
            log.warning("%s: não consegui os nomes dos municípios (%s)", uf, e)
            nomes = {}
        for f in malha["features"]:
            c = str(f["properties"].get("codarea", ""))
            f["properties"] = {"codigo": c, "nome": nomes.get(c, c), "uf": uf}
        arq.write_text(json.dumps(malha, ensure_ascii=False), encoding="utf-8")
    return gpd.read_file(arq).set_crs("EPSG:4674", allow_override=True).to_crs("EPSG:4326")


def ranking(incendios: gpd.GeoDataFrame, mun: gpd.GeoDataFrame) -> pd.DataFrame:
    """Incêndios por município, do que tem mais fogo ativo para o que tem menos."""
    if incendios.empty or mun.empty:
        return pd.DataFrame(columns=["codigo", "nome", "uf", "ativos", "graves", "novos", "ult_24h", "area_ha_ativa",
                                     "total", "area_ha_total"])
    pts = incendios.copy()
    pts["geometry"] = pts.geometry.representative_point()
    pts["ativo"] = pts["estado"].astype(str).str.startswith("Ativo")
    pts["grave"] = pts["ativo"] & (pts["gravidade"] >= 50)
    pts["novo_"] = pts["novo"].astype(bool)
    pts["area_ativa"] = pts["area_ha"].where(pts["ativo"], 0)
    fase = pts["fase"] if "fase" in pts else pts["estado"].astype(str).map(lambda e: "apagado" if "apagado" in e else "ativo")
    pts["ult24"] = fase.isin(["ativo", "recente"])
    j = gpd.sjoin(pts, mun[["codigo", "nome", "uf", "geometry"]], predicate="within", how="inner")
    r = j.groupby(["codigo", "nome", "uf"]).agg(
        ativos=("ativo", "sum"), graves=("grave", "sum"), novos=("novo_", "sum"),
        ult_24h=("ult24", "sum"), area_ha_ativa=("area_ativa", "sum"), total=("id", "count"),
        area_ha_total=("area_ha", "sum")).reset_index()
    # fogo agora primeiro; de manhã, quando quase nada está ativo, desempata pelas
    # últimas 24 h e depois pelas 48 h inteiras
    ordem = ["ativos", "graves", "ult_24h", "total", "area_ha_total"]
    return r.sort_values(ordem, ascending=False).reset_index(drop=True)


def main(argv=None):
    from common.armazenamento import Armazenamento
    from common.config import ler_config
    from common.rede import usar_certificados_do_sistema

    usar_certificados_do_sistema()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ufs", default=NORTE_NORDESTE, help="estados, separados por vírgula")
    ap.add_argument("--top", type=int, default=15)
    a = ap.parse_args(argv)

    gj = Armazenamento(ler_config()).ler_json("incendios/incendios.geojson")
    if not gj or not gj.get("features"):
        raise SystemExit("Sem incêndios calculados. Rode antes: python -m fogo.main")
    inc = gpd.GeoDataFrame.from_features(gj["features"], crs="EPSG:4326")

    partes = []
    for uf in [u.strip().upper() for u in a.ufs.split(",") if u.strip()]:
        if uf not in CODIGO_POR_UF:
            raise SystemExit(f"Estado inválido: {uf}")
        log.info("%s: carregando municípios", uf)
        try:
            partes.append(municipios(uf))
        except Exception as e:
            log.warning("%s: não consegui os limites dos municípios (%s)", uf, e)
    if not partes:
        raise SystemExit("Nenhum limite de município disponível.")
    mun = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), crs="EPSG:4326")

    r = ranking(inc, mun).head(a.top)
    if r.empty:
        print("Nenhum incêndio dentro desses estados.")
        return
    print()
    print("ativos = vistos nas últimas 6 h; 24 h e 48 h = todos os incêndios vistos nesse período")
    print(f"{'código':<9} {'município':<28} {'UF':<3} {'ativos':>6} {'graves':>6} {'novos':>5} {'24 h':>5} {'48 h':>5} {'ha (48 h)':>10}")
    for x in r.itertuples():
        print(f"{x.codigo:<9} {x.nome[:28]:<28} {x.uf:<3} {int(x.ativos):>6} {int(x.graves):>6} {int(x.novos):>5} "
              f"{int(x.ult_24h):>5} {int(x.total):>5} {x.area_ha_total:>10,.0f}".replace(",", "."))
    print()
    print("Para baixar o CAR dos 3 primeiros, ponha no .env:")
    print("CAR_MUNICIPIOS=" + ",".join(r["codigo"].head(3)))


if __name__ == "__main__":
    main()
