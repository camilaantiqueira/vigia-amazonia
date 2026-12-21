import geopandas as gpd
import pyogrio
from shapely.geometry import Polygon, box

from common import car_blocos
from territorios import refazer_pmtiles


def test_refaz_pmtiles_a_partir_dos_blocos(tmp_path, monkeypatch):
    car = gpd.GeoDataFrame({
        "codigo": ["BA-2900108-A", "BA-2900108-B", "BA-2900108-C"],
        "risco": [0, 40, 15], "sobreposicao": ["Nenhuma", "TI", "UC"],
        "geometry": [box(-40.0, -12.0, -39.9, -11.9),
                     box(-40.3, -12.3, -39.6, -11.6),  # atravessa vários blocos
                     Polygon([(-40, -12), (-39.9, -11.9), (-39.9, -12), (-40, -11.9)])],  # inválido (gravata)
    }, crs="EPSG:4326")
    pasta = tmp_path / "territorios" / "car" / "blocos" / "BA"
    pasta.mkdir(parents=True)
    for nome, parte in car_blocos.dividir(car).items():
        pyogrio.write_dataframe(parte, pasta / f"{nome}.gpkg", layer="car", driver="GPKG")
    monkeypatch.setenv("SAIDA_LOCAL", str(tmp_path))
    monkeypatch.setenv("PMTILES_TMP", str(tmp_path))

    lido = refazer_pmtiles.consertar(refazer_pmtiles.ler_blocos(pasta))
    assert sorted(lido["codigo"]) == sorted(car["codigo"])  # sem repetidos
    assert lido.geometry.is_valid.all()

    refazer_pmtiles.refazer("BA")
    saida = tmp_path / "territorios" / "car" / "BA.pmtiles"
    assert saida.read_bytes()[:7] == b"PMTiles"
