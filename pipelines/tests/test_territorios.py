"""Teste de ponta a ponta das camadas de território com dados sintéticos (sem internet)."""
import json

import geopandas as gpd
import pytest
from shapely.geometry import box

from territorios import main as t

# Perto de São Félix do Xingu (PA). Polígonos inventados só para o teste.
X, Y = -52.0, -6.6


def _salvar(pasta, nome, gdf):
    pasta.mkdir(parents=True, exist_ok=True)
    gdf.to_file(pasta / f"{nome}.gpkg", driver="GPKG")


def _car(ambiente, uf="PA"):
    """CAR publicado de um estado, como GeoJSON (o pipeline grava o estado em blocos de ~55 km)."""
    from common import car_blocos
    blocos = sorted((ambiente / "territorios" / "car" / "blocos" / uf).glob("*.gpkg"))
    return json.loads(car_blocos.juntar([gpd.read_file(b) for b in blocos]).to_json())


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    brutos = tmp_path / "brutos"
    monkeypatch.setattr(t, "PASTA_BRUTOS", brutos)
    monkeypatch.setenv("SAIDA_LOCAL", str(tmp_path / "saida"))
    monkeypatch.setenv("RECORTE", "norte_nordeste")
    # o teste nunca acessa o SICAR, mesmo com CAR_UFS/CAR_MUNICIPIOS no .env
    monkeypatch.setenv("CAR_UFS", "")
    monkeypatch.setenv("CAR_MUNICIPIOS", "")
    monkeypatch.setattr(t, "_paginas_embargos", lambda: [])  # nem o Ibama
    monkeypatch.setattr(t, "publicar_estados", lambda arm, falhas: None)  # nem o IBGE
    monkeypatch.setattr(t, "publicar_municipios", lambda arm, falhas: None)
    _salvar(brutos / "emb", "emb", gpd.GeoDataFrame(
        {"objectid": [1], "num_tad": ["123456"], "serie_tad": ["E"], "dat_embargo": [1704067200000],
         "des_infracao": ["Desmatar sem autorização"], "qtd_area_embargada": [80.5], "uf": ["PA"], "municipio": ["Teste"]},
        geometry=[box(X + 0.85, Y, X + 0.95, Y + 0.05)], crs="EPSG:4674"))
    _salvar(brutos / "ti", "ti", gpd.GeoDataFrame(
        {"TERRAI_NOM": ["TI Teste"], "ETNIA_NOME": ["Povo Teste"], "FASE_TI": ["Homologada"], "UF_SIGLA": ["PA"]},
        geometry=[box(X, Y, X + 0.1, Y + 0.1)], crs="EPSG:4674"))
    _salvar(brutos / "uc", "uc", gpd.GeoDataFrame(
        {"NOME_UC": ["Flona Teste"], "CATEGORIA": ["Floresta"], "GRUPO": ["US"], "ESFERA": ["Federal"]},
        geometry=[box(X + 0.3, Y, X + 0.4, Y + 0.1)], crs="EPSG:4674"))
    _salvar(brutos / "fp", "fp", gpd.GeoDataFrame(
        {"NOME": ["Gleba A", "Gleba B"], "TIPO": ["B", "A"]},
        geometry=[box(X + 0.6, Y, X + 0.7, Y + 0.1), box(X + 0.8, Y, X + 0.9, Y + 0.1)], crs="EPSG:4674"))
    _salvar(brutos / "car", "car", gpd.GeoDataFrame(
        {"COD_IMOVEL": ["PA-1", "PA-2", "PA-3"], "DES_CONDIC": ["Aguardando análise"] * 3, "NOM_MUNICI": ["Teste"] * 3},
        geometry=[
            box(X + 0.05, Y, X + 0.15, Y + 0.05),   # metade sobre a TI
            box(X + 0.65, Y, X + 0.75, Y + 0.05),   # metade sobre floresta não destinada
            box(X + 0.85, Y, X + 0.95, Y + 0.05),   # sobre floresta destinada: não conta
        ], crs="EPSG:4674"))
    return tmp_path / "saida"


def test_padronizar_fp_identifica_nao_destinada():
    g = gpd.GeoDataFrame({"tipo": ["B", "TIPO A", "Tipo C", ""], "nome": ["x", "Gleba NÃO DESTINADA", "z", "w"]},
                         geometry=[box(0, 0, 1, 1)] * 4, crs="EPSG:4326")
    assert list(t.padronizar_fp(g)["destinacao"]) == ["Não destinada", "Destinada", "Propriedade não identificada", "Sem informação"]


def test_ponta_a_ponta(ambiente):
    status = t.executar()
    assert status["feicoes"] == {"ti": 1, "uc": 1, "fp": 2, "emb": 1, "car": 3, "car_com_sobreposicao": 2}
    assert status["falhas"] == {}
    assert status["fp_por_destinacao"] == {"Não destinada": 1, "Destinada": 1}
    car = _car(ambiente)
    por_codigo = {f["properties"]["codigo"]: f["properties"] for f in car["features"]}
    assert por_codigo["PA-1"]["sobreposicao"].startswith("Terra indígena")
    assert 45 <= por_codigo["PA-1"]["ti_ha"] / por_codigo["PA-1"]["area_ha"] * 100 <= 55
    assert por_codigo["PA-2"]["sobreposicao"].startswith("Floresta pública não destinada")
    assert por_codigo["PA-3"]["sobreposicao"] == "Nenhuma"
    assert por_codigo["PA-1"]["risco"] == 40
    ti = json.loads((ambiente / "territorios" / "ti.geojson").read_text(encoding="utf-8"))
    assert ti["features"][0]["properties"]["nome"] == "TI Teste"


def test_fonte_fora_do_ar_nao_derruba_as_outras(ambiente, monkeypatch):
    original = t.carregar

    def falha_na_ti(chave):
        if chave == "ti":
            raise ConnectionError("certificado inválido")
        return original(chave)

    monkeypatch.setattr(t, "carregar", falha_na_ti)
    status = t.executar()
    assert "ti" in status["falhas"] and "ti" not in status["feicoes"]
    assert status["feicoes"]["uc"] == 1 and status["feicoes"]["car"] == 3


def test_arredondar_nao_quebra_com_poligono_problematico(monkeypatch):
    import numpy as np
    import shapely
    from shapely.geometry import Polygon

    boa = box(0, 0, 1, 1)
    gravata = Polygon([(0, 0), (1, 1), (1, 0), (0, 1)])  # se cruza: inválida
    original = shapely.set_precision

    def falha_em_lote(geom, grid):
        if isinstance(geom, np.ndarray):
            raise shapely.errors.GEOSException("TopologyException: side location conflict")
        return original(geom, grid)

    monkeypatch.setattr(shapely, "set_precision", falha_em_lote)
    out = t.arredondar(np.array([boa, gravata], dtype=object))
    assert len(out) == 2 and out[0].equals(boa) and not out[1].is_empty


def test_consertar_texto_cortado_no_meio_da_letra():
    cortado = "Floresta Nacional Tapajó".encode("utf-8")[:-1]  # parte o "ó" ao meio
    lido_como_latin1 = cortado.decode("latin-1")
    assert t._consertar_texto(lido_como_latin1) == "Floresta Nacional Tapaj"
    assert t._consertar_texto("São".encode("utf-8").decode("latin-1")) == "São"
    assert t._consertar_texto("São".encode("latin-1").decode("latin-1")) == "São"  # já era latin-1
    assert t._consertar_texto(None) is None


def test_escolhe_camada_de_poligonos(tmp_path):
    from shapely.geometry import Point

    arq = tmp_path / "cnuc.gpkg"
    gpd.GeoDataFrame({"nome": ["p"]}, geometry=[Point(-52, -6)], crs="EPSG:4674").to_file(arq, layer="a_pontos", driver="GPKG")
    gpd.GeoDataFrame({"nome": ["uc"]}, geometry=[box(-52, -6, -51, -5)], crs="EPSG:4674").to_file(arq, layer="b_poligonos", driver="GPKG")
    g = t._ler(arq)
    assert list(g["nome"]) == ["uc"]


def test_junta_shapefile_e_geoserver_sem_coluna_repetida(ambiente):
    # o .gpkg do ambiente tem COD_IMOVEL (maiúsculas, como nos shapefiles);
    # este .geojson tem cod_imovel (minúsculas, como no GeoServer)
    gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"cod_imovel": "PA-9", "status_imovel": "AT"},
          "geometry": {"type": "Polygon", "coordinates": [[[-51.5, -6.6], [-51.45, -6.6], [-51.45, -6.55], [-51.5, -6.6]]]}}]}
    (t.PASTA_BRUTOS / "car" / "geoserver.geojson").write_text(json.dumps(gj), encoding="utf-8")
    g = t.carregar("car")
    assert list(g.columns).count("cod_imovel") == 1
    assert set(g["cod_imovel"]) == {"PA-1", "PA-2", "PA-3", "PA-9"}
    assert len(t.padronizar_car(g)) == 4


def test_le_shapefile_com_letra_cortada_no_fim_do_campo(tmp_path):
    """Reproduz o arquivo do CNUC: campo UTF-8 cortado no meio de uma letra acentuada."""
    import struct
    import zipfile

    shp = tmp_path / "uc.shp"
    gpd.GeoDataFrame({"nome": ["x" * 10]}, geometry=[box(-52, -6, -51, -5)], crs="EPSG:4674").to_file(shp, encoding="utf-8")
    dbf = tmp_path / "uc.dbf"
    d = bytearray(dbf.read_bytes())
    inicio = struct.unpack("<H", d[8:10])[0]
    tamanho = d[32 + 16]
    valor = "Floresta Tapajó".encode("utf-8")[:-1]  # parte o "ó"
    d[inicio + 1:inicio + 1 + tamanho] = valor + b" " * (tamanho - len(valor))
    dbf.write_bytes(bytes(d))
    arq = tmp_path / "uc.zip"
    with zipfile.ZipFile(arq, "w") as z:
        for ext in ("shp", "shx", "dbf", "prj", "cpg"):
            if (tmp_path / f"uc.{ext}").exists():
                z.write(tmp_path / f"uc.{ext}", f"uc.{ext}")
    g = t._ler(arq)
    assert g["nome"].iloc[0] == "Floresta Tapaj"


def test_gera_pmtiles_e_indice(ambiente):
    status = t.executar()
    for nome in ("ti", "uc", "florestas_publicas", "embargos"):
        arq = ambiente / "territorios" / f"{nome}.pmtiles"
        assert arq.is_file() and arq.read_bytes()[:7] == b"PMTiles"
    # CAR: um conjunto de arquivos por estado
    pasta = ambiente / "territorios" / "car"
    assert (pasta / "PA.pmtiles").read_bytes()[:7] == b"PMTiles"
    # busca por código: um arquivo por município (o código do CAR traz o município: UF-IBGE-...)
    assert not (pasta / "PA_indice.json").exists()
    idx = json.loads((pasta / "busca" / "PA" / "1.json").read_text(encoding="utf-8"))
    linha = next(r for r in idx if r[0] == "PA-1")
    assert linha[3] == 40 and linha[4] == 1 and len(linha) == 10
    risco = json.loads((pasta / "PA_risco.geojson").read_text(encoding="utf-8"))
    assert sum(f["properties"]["alto"] for f in risco["features"]) >= 1  # PA-1 tem risco 40
    estados = json.loads((pasta / "estados.json").read_text(encoding="utf-8"))
    assert "1" in estados["PA"]["busca"]
    assert estados["PA"]["imoveis"] == 3 and estados["PA"]["com_sobreposicao"] == 2 and len(estados["PA"]["caixa"]) == 4
    cob = json.loads((pasta / "cobertura.geojson").read_text(encoding="utf-8"))
    assert cob["features"] and cob["features"][0]["properties"]["uf"] == "PA"
    assert status["car_por_uf"] == {"PA": 3}
    principal = json.loads((ambiente / "territorios" / "indice.json").read_text(encoding="utf-8"))
    assert "car" not in principal and principal["ti"][0][0] == "TI Teste"


def test_regime_uc():
    assert t.regime_uc("Área de Proteção Ambiental") == t.REGIME_PERMITE
    assert t.regime_uc("Reserva Particular do Patrimônio Natural") == t.REGIME_PERMITE
    assert t.regime_uc("Área de Relevante Interesse Ecológico") == t.REGIME_PERMITE
    assert t.regime_uc("Refúgio de Vida Silvestre") == t.REGIME_VERIFICAR
    assert t.regime_uc("Parque") == t.REGIME_PROIBE
    assert t.regime_uc("Floresta") == t.REGIME_PROIBE
    assert t.regime_uc("", "APA DO TAPAJÓS") == t.REGIME_PERMITE  # categoria vazia: usa o nome
    assert t.regime_uc("", "ÁREA DE PROTEÇÃO AMBIENTAL TRIUNFO DO XINGU") == t.REGIME_PERMITE
    assert t.regime_uc("Parque", "PARQUE ESTADUAL SERRA DOS MARTÍRIOS/ANDORINHAS") == t.REGIME_PROIBE  # "ANDORINHAS" não é APA


def test_apa_nao_conta_como_sobreposicao(ambiente):
    _salvar(t.PASTA_BRUTOS / "uc", "uc", gpd.GeoDataFrame(
        {"NOME_UC": ["APA Triunfo Teste", "Parque Teste"], "CATEGORIA": ["Área de Proteção Ambiental", "Parque"]},
        geometry=[box(X + 0.84, Y - 0.01, X + 0.96, Y + 0.06), box(X + 0.3, Y, X + 0.4, Y + 0.1)], crs="EPSG:4674"))
    t.executar()
    car = _car(ambiente)
    pa3 = next(f["properties"] for f in car["features"] if f["properties"]["codigo"] == "PA-3")
    assert pa3["sobreposicao"] == "Nenhuma" and pa3["risco"] == 15
    assert pa3["motivo_risco"] == "dentro de APA, ARIE ou RPPN (+15)"
    pa1 = next(f["properties"] for f in car["features"] if f["properties"]["codigo"] == "PA-1")
    assert pa1["risco"] == 40 and pa1["motivo_risco"].startswith("terra pública")
    assert pa3["dentro_de_uc"] == "APA Triunfo Teste" and pa3["uc_ha"] == 0


def test_embargos_sem_dados_pessoais_e_cruzamento(ambiente):
    t.executar()
    emb = json.loads((ambiente / "territorios" / "embargos.geojson").read_text(encoding="utf-8"))
    p = emb["features"][0]["properties"]
    assert p["termo"] == "123456-E" and p["data_embargo"] == "2024-01-01" and p["area_embargada_ha"] == 80.5
    assert not {"nome_embargado", "cpf_cnpj_embargado", "nome_imovel"} & set(p)
    car = _car(ambiente)
    pa3 = next(f["properties"] for f in car["features"] if f["properties"]["codigo"] == "PA-3")
    assert pa3["embargo_ibama"].endswith("do imóvel)")


def test_car_de_dois_estados_sai_separado(ambiente, monkeypatch):
    def pagina(pasta, cod, uf, x):
        pasta.mkdir(parents=True, exist_ok=True)
        gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"cod_imovel": cod, "status_imovel": "AT", "uf": uf},
              "geometry": {"type": "Polygon", "coordinates": [[[x, -3.0], [x + 0.01, -3.0], [x + 0.01, -2.99], [x, -3.0]]]}}]}
        (pasta / "p_0000000.geojson").write_text(json.dumps(gj), encoding="utf-8")
        return pasta / "p_0000000.geojson"

    wfs = t.PASTA_BRUTOS / "car" / "wfs"
    paginas = [pagina(wfs / "pa_1507300", "PA-1507300-X", "PA", -52.0), pagina(wfs / "ma_2108256", "MA-2108256-Y", "MA", -45.0)]
    monkeypatch.setattr(t, "_paginas_car", lambda: paginas)
    status = t.executar()
    assert status["car_por_uf"] == {"MA": 1, "PA": 4}  # PA: 3 do arquivo manual + 1 do SICAR
    assert {f["properties"]["codigo"] for f in _car(ambiente, "MA")["features"]} == {"MA-2108256-Y"}
    estados = json.loads((ambiente / "territorios" / "car" / "estados.json").read_text(encoding="utf-8"))
    assert set(estados) == {"PA", "MA"}


def test_incendios_usam_o_car_por_estado(ambiente):
    from datetime import datetime, timezone

    agora_ms = int(datetime.now(timezone.utc).timestamp() * 1000) - 3600 * 1000
    focos = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [X + 0.06 + i * 0.0034, Y + 0.02]},
         "properties": {"satelite": "NOAA-20", "t": agora_ms}} for i in range(6)]
        + [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [-40.0, -8.0]},  # longe do CAR
            "properties": {"satelite": "NOAA-20", "t": agora_ms}}]}
    saida = ambiente / "fogo"
    saida.mkdir(parents=True, exist_ok=True)
    (saida / "focos_48h.geojson").write_text(json.dumps(focos), encoding="utf-8")
    t.executar()  # no fim, recalcula os incêndios lendo os blocos do CAR do PA
    por_imovel = json.loads((ambiente / "incendios" / "por_imovel.json").read_text(encoding="utf-8"))
    assert "PA-1" in por_imovel
    inc = json.loads((ambiente / "incendios" / "incendios.geojson").read_text(encoding="utf-8"))
    ondes = [f["properties"]["onde"] for f in inc["features"]]
    assert any("imóvel(is) do CAR" in o for o in ondes)
    assert "Situação da terra não verificada; CAR não carregado nesta região" in ondes


def test_limites_dos_estados(tmp_path):
    from territorios import limites_estados as le

    def falso(url):
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"codarea": "15"}, "geometry": box(-58, -10, -46, 2).__geo_interface__},
            {"type": "Feature", "properties": {"codarea": "21"}, "geometry": box(-48, -10, -41, -1).__geo_interface__}]}

    g = le.estados(le.baixar_malha(tmp_path, baixar=falso))
    pa = g[g["uf"] == "PA"].iloc[0]
    assert pa["nome"] == "Pará" and json.loads(pa["caixa"])[0] == -58 and -58 < pa["rotulo_x"] < -46
    assert (tmp_path / "estados.geojson").is_file()


def test_grade_risco_conta_por_quadradinho():
    car = gpd.GeoDataFrame({"risco": [40, 15, 0, 40]}, crs="EPSG:4326", geometry=[
        box(-50.001, -3.001, -50.0, -3.0), box(-50.002, -3.002, -50.001, -3.001),  # mesmo quadradinho
        box(-49.0, -3.0, -48.99, -2.99),   # sem risco: fora da mancha
        box(-48.0, -2.0, -47.99, -1.99)])  # outro quadradinho
    fs = t.grade_risco(car)["features"]
    assert len(fs) == 2
    assert sorted((f["properties"]["alto"], f["properties"]["medio"]) for f in fs) == [(1, 0), (1, 1)]


def test_municipios_publicados(tmp_path):
    from common.armazenamento import Armazenamento
    from common.config import Config
    from territorios import limites_municipios as lm

    def carregar(uf):
        if uf == "AC":
            raise RuntimeError("IBGE fora do ar")
        if uf != "PA":
            return gpd.GeoDataFrame(columns=["codigo", "nome", "uf", "geometry"], geometry="geometry", crs="EPSG:4326")
        return gpd.GeoDataFrame({"codigo": ["1507300", "1500602"], "nome": ["São Félix do Xingu", "Altamira"], "uf": ["PA", "PA"]},
                                geometry=[box(-53, -7, -51, -6), box(-55, -6, -53, -3)], crs="EPSG:4326")

    arm = Armazenamento(Config("", "", "", "b", str(tmp_path), ""))
    falhas = {}
    assert lm.publicar(arm, falhas, carregar=carregar) == 2
    assert "AC" in falhas["municipios"]                     # um estado falhou, os outros seguiram
    rot = arm.ler_json("territorios/municipios_rotulos.geojson")
    assert {f["properties"]["nome"] for f in rot["features"]} == {"São Félix do Xingu", "Altamira"}
    assert arm.ler("territorios/municipios.pmtiles")
    assert len(arm.ler_json("territorios/municipios.geojson")["features"]) == 2
