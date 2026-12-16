import geopandas as gpd
import shapely
from shapely.geometry import box

from common import car_blocos
from common.armazenamento import Armazenamento
from common.config import ler_config


def _car():
    return gpd.GeoDataFrame(
        {"codigo": ["PA-1-A", "PA-1-B", "PA-1-C"], "risco": [40, 0, 15], "sobreposicao": ["TI", "Nenhuma", "UC"]},
        geometry=[box(-52.2, -6.2, -52.1, -6.1),     # dentro de um bloco só
                  box(-52.05, -6.2, -51.95, -6.1),   # atravessa a borda de -52°: dois blocos
                  box(-45.2, -2.2, -45.1, -2.1)],    # longe dos outros
        crs="EPSG:4326")


def test_divide_sem_perder_imovel_na_borda():
    blocos = car_blocos.dividir(_car())
    assert set(blocos) == {"-209_-25", "-208_-25", "-181_-9"}
    assert sorted(blocos["-209_-25"]["codigo"]) == ["PA-1-A", "PA-1-B"]
    assert list(blocos["-208_-25"]["codigo"]) == ["PA-1-B"]
    juntos = car_blocos.juntar(list(blocos.values()))
    assert sorted(juntos["codigo"]) == ["PA-1-A", "PA-1-B", "PA-1-C"]   # sem repetir o B


def test_blocos_que_tocam_a_mascara():
    m = shapely.union_all([box(-52.1, -6.2, -52.05, -6.15), box(-45.2, -2.2, -45.15, -2.15)])
    assert car_blocos.blocos_que_tocam(m) == {"-209_-25", "-181_-9"}
    assert car_blocos.blocos_que_tocam(None) == set()


def _arm(tmp_path, monkeypatch):
    for v in ("R2_ACCOUNT_ID", "R2_KEY_ID", "R2_SECRET"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("SAIDA_LOCAL", str(tmp_path))
    return Armazenamento(ler_config())


def test_incendios_leem_so_os_blocos_perto_do_fogo(tmp_path, monkeypatch):
    from incendios import main as inc
    from territorios import main as terr

    arm = _arm(tmp_path, monkeypatch)
    nomes = terr.publicar_car_uf(arm, "PA", _car(), {})["blocos"]
    assert nomes == ["-181_-9", "-208_-25", "-209_-25"]
    assert not (tmp_path / "territorios" / "car" / "PA.gpkg").exists()
    arm.gravar_json("territorios/car/estados.json", {"PA": {"imoveis": 3, "blocos": nomes}})

    lidos = []
    ler = arm.ler
    monkeypatch.setattr(arm, "ler", lambda chave: (lidos.append(chave), ler(chave))[1])
    mascara = box(-52.08, -6.18, -52.02, -6.12)          # fogo só perto do imóvel B
    car = inc.ler_car_dos_estados(arm, mascara)
    assert sorted(car["codigo"]) == ["PA-1-B"]
    blocos_lidos = [c for c in lidos if "/blocos/" in c]
    assert blocos_lidos == ["territorios/car/blocos/PA/-209_-25.gpkg"]   # os outros dois não são baixados


def test_estado_antigo_em_arquivo_unico_continua_funcionando(tmp_path, monkeypatch):
    import pyogrio

    from incendios import main as inc

    arm = _arm(tmp_path, monkeypatch)
    arq = tmp_path / "territorios" / "car" / "MA.gpkg"
    arq.parent.mkdir(parents=True)
    pyogrio.write_dataframe(_car()[["codigo", "risco", "geometry"]], arq, layer="car", driver="GPKG")
    arm.gravar_json("territorios/car/estados.json", {"MA": {"imoveis": 3}})
    car = inc.ler_car_dos_estados(arm, box(-45.3, -2.3, -45.0, -2.0))
    assert list(car["codigo"]) == ["PA-1-C"]


def test_car_em_lotes_da_o_mesmo_resultado(tmp_path):
    """Ler as páginas do SICAR em lotes (para caber na memória) não muda o resultado."""
    import json

    from territorios import main as terr

    arquivos = []
    for p in range(3):
        feats = [{"type": "Feature",
                  "properties": {"cod_imovel": f"PA-1500107-{p}{i}", "status_imovel": "AT", "municipio": "X", "uf": "PA"},
                  "geometry": {"type": "Polygon", "coordinates": [[
                      [-52 + p * .1 + i * .01, -6], [-52 + p * .1 + i * .01 + .005, -6],
                      [-52 + p * .1 + i * .01 + .005, -5.995], [-52 + p * .1 + i * .01, -6]]]}}
                 for i in range(4)]
        arq = tmp_path / f"p_{p:07d}.geojson"
        arq.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
        arquivos.append(arq)
    camadas = {"ti": None, "uc": None, "fp": None, "emb": None}
    juntos = gpd.GeoDataFrame(__import__("pandas").concat(terr.preparar_car_em_lotes("PA", arquivos, camadas, lote=10)))
    em_lotes = gpd.GeoDataFrame(__import__("pandas").concat(terr.preparar_car_em_lotes("PA", arquivos, camadas, lote=1)))
    assert len(juntos) == len(em_lotes) == 12
    assert sorted(juntos["codigo"]) == sorted(em_lotes["codigo"])
    a = juntos.set_index("codigo").sort_index()
    b = em_lotes.set_index("codigo").sort_index()
    assert (a["risco"] == b["risco"]).all() and (a["area_ha"] == b["area_ha"]).all()
