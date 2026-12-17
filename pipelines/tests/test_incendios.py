"""Agrupamento de focos em incêndios e nota de gravidade (sem internet)."""
from datetime import datetime, timedelta, timezone

import geopandas as gpd
from shapely.geometry import box

from incendios import main as inc

AGORA = datetime(2026, 9, 10, 18, 0, tzinfo=timezone.utc)
MS = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731
# 1 grau de latitude ≈ 111 km; 375 m ≈ 0,0034°
D = 0.0034


def foco(lon, lat, horas_atras, sat="NPP-375"):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"satelite": sat, "t": MS(AGORA - timedelta(hours=horas_atras))}}


def colecao(fs):
    return {"type": "FeatureCollection", "features": fs}


def test_tipo_sensor():
    assert inc.tipo_sensor("NPP-375D") == "viirs" and inc.tipo_sensor("NOAA-21") == "viirs"
    assert inc.tipo_sensor("GOES-16") == "geo" and inc.tipo_sensor("MSG-03") == "geo"
    assert inc.tipo_sensor("AQUA_M-T") == "1km" and inc.tipo_sensor("NOAA-19") == "1km"


def test_varios_satelites_no_mesmo_fogo_contam_uma_vez():
    # o mesmo ponto visto por VIIRS, MODIS e GOES várias vezes: um incêndio, uma célula
    fs = [foco(-52.0, -6.6, h, s) for h in (1, 2, 3) for s in ("NPP-375", "AQUA_M-T", "GOES-16")]
    gdf, _ = inc.calcular(colecao(fs), AGORA)
    assert len(gdf) == 1
    r = gdf.iloc[0]
    assert r["celulas"] == 1 and r["focos"] == 9


def test_fogo_novo_chama_atencao():
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 0.5, "GOES-16")]), AGORA)
    r = gdf.iloc[0]
    assert r["novo"] and r["estado"].startswith("Ativo")
    assert 40 <= r["gravidade"] <= 55  # chama atenção logo, sem esperar crescer


def test_gravidade_cresce_com_extensao_e_espalhamento():
    grande = [foco(-52.0 + i * D, -6.6 + j * D, 1) for i in range(10) for j in range(10)]  # 100 células agora
    pequeno_velho = [foco(-50.0, -5.0, 30)]                                                 # apagado há 30 h
    gdf, _ = inc.calcular(colecao(grande + pequeno_velho), AGORA)
    assert len(gdf) == 2
    g, p = gdf.iloc[0], gdf.iloc[1]
    assert g["gravidade"] == 100 and g["celulas"] == 100
    assert p["gravidade"] < 20 and not p["novo"] and p["fase"] == "apagado" and "Não detectado" in p["estado"]
    assert g["fase"] == "ativo" and p["fase"] == "apagado"


def test_fogo_grande_parado_continua_grave():
    fs = [foco(-52.0 + i * D, -6.6 + j * D, 20) for i in range(10) for j in range(10)]  # começou há 20 h
    fs.append(foco(-52.0, -6.6, 1))  # ainda ativo, sem células novas
    r = inc.calcular(colecao(fs), AGORA)[0].iloc[0]
    assert r["celulas_novas_6h"] == 0 and r["gravidade"] == 75


def test_focos_distantes_sao_incendios_diferentes():
    fs = [foco(-52.0, -6.6, 1), foco(-52.05, -6.6, 1)]  # ~5,5 km
    assert len(inc.calcular(colecao(fs), AGORA)[0]) == 2


def test_contexto_e_prioridade():
    fs = [foco(-52.0 + i * D, -6.6, 1) for i in range(6)]
    car = gpd.GeoDataFrame({"codigo": ["PA-1", "PA-2"], "risco": [40, 0]},
                           geometry=[box(-52.01, -6.61, -51.995, -6.59), box(-51.99, -6.61, -51.97, -6.59)], crs="EPSG:4326")
    ti = gpd.GeoDataFrame({"nome": ["TI Teste"]}, geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")
    gdf, por_imovel = inc.calcular(colecao(fs), AGORA, {"car": car, "ti": ti})
    r = gdf.iloc[0]
    assert r["gravidade"] >= inc.GRAVIDADE_ALTA and r["prioridade_maxima"]
    assert r["imoveis_car"] == 2 and r["imoveis_car_terra_publica"] == 1
    assert "Terra indígena: TI Teste" in r["onde"]
    assert por_imovel["PA-1"] == [int(r["gravidade"]), "I1"]


def test_sem_focos():
    gdf, por_imovel = inc.calcular(colecao([]), AGORA)
    assert len(gdf) == 0 and por_imovel == {}


def test_executar_grava_saidas(tmp_path, monkeypatch):
    import json

    from common.armazenamento import Armazenamento
    from common.config import ler_config

    monkeypatch.setenv("SAIDA_LOCAL", str(tmp_path))
    arm = Armazenamento(ler_config())
    arm.gravar_json(inc.CHAVE_FOCOS, colecao([foco(-52.0, -6.6, 1), foco(-50.0, -5.0, 2)]))
    status = inc.executar(arm, AGORA)
    assert status["incendios"] == 2 and status["novos_6h"] == 2 and status["falhas"] == {}
    gj = json.loads((tmp_path / "incendios" / "incendios.geojson").read_text(encoding="utf-8"))
    assert gj["features"][0]["properties"]["id"] == "I1"
    assert (tmp_path / "incendios" / "incendios.pmtiles").read_bytes()[:7] == b"PMTiles"
    prot = json.loads((tmp_path / "incendios" / "terras_protegidas.json").read_text(encoding="utf-8"))
    assert prot["janelas"]["48h"]["completo"] and not prot["janelas"]["7d"]["completo"]
    assert "terras_protegidas" in status


def test_contexto_diferencia_sem_car_de_car_nao_baixado():
    car = gpd.GeoDataFrame({"codigo": ["PA-1507300-A", "PA-1507300-B"], "risco": [0, 0]},
                           geometry=[box(-52.2, -6.8, -52.1, -6.7), box(-52.0, -6.6, -51.9, -6.5)], crs="EPSG:4326")
    fs = [foco(-52.05, -6.65, 1),   # dentro da área onde o CAR foi baixado, mas fora dos imóveis
          foco(-45.0, -3.0, 1)]     # longe: CAR não baixado
    gdf, _ = inc.calcular(colecao(fs), AGORA, {"car": car})
    perto = gdf[gdf["onde"] == "Situação da terra não verificada"]  # CAR baixado aqui, sem imóvel no local
    longe = gdf[gdf["onde"].str.contains("CAR não carregado")]
    assert len(perto) == 1 and len(longe) == 1
    assert longe.iloc[0]["onde"] == "Situação da terra não verificada; CAR não carregado nesta região"


def test_fogo_sobre_imovel_nunca_diz_car_nao_carregado():
    car = gpd.GeoDataFrame({"codigo": ["PA-1507300-A"], "risco": [0]}, geometry=[box(-52.01, -6.61, -51.99, -6.59)], crs="EPSG:4326")
    longe = gpd.GeoDataFrame({"uf": ["PA"]}, geometry=[box(-40, -10, -39.9, -9.9)], crs="EPSG:4326")  # cobertura errada de propósito
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 1)]), AGORA, {"car": car, "car_cobertura": longe})
    assert "CAR não carregado" not in gdf.iloc[0]["onde"] and "1 imóvel(is) do CAR" in gdf.iloc[0]["onde"]


def test_mesmo_lugar_ate_48h_e_um_incendio_so():
    # visto há 30 h e de novo há 1 h no mesmo ponto (nuvens no meio): um incêndio, não novo
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 30), foco(-52.0, -6.6, 1)]), AGORA)
    assert len(gdf) == 1 and not gdf.iloc[0]["novo"] and gdf.iloc[0]["duracao_h"] == 29
    # vizinho (outra célula, ~700 m), também 29 h depois: continua separado (regra das 24 h)
    gdf2, _ = inc.calcular(colecao([foco(-52.0, -6.6, 30), foco(-52.0 + 2 * D, -6.6, 1)]), AGORA)
    assert len(gdf2) == 2


def test_nota_cai_aos_poucos_sem_degrau_nas_6h():
    assert inc.pontos_ativo(5.9) == inc.pontos_ativo(6) == 35
    assert 33 < inc.pontos_ativo(7) < 35          # 1 h depois: quase igual, não despenca para 15
    assert inc.pontos_ativo(24) == 15 and inc.pontos_ativo(48) == 0
    seq = [inc.pontos_ativo(h) for h in range(0, 49)]
    assert all(a >= b for a, b in zip(seq, seq[1:]))  # nunca sobe com o tempo


def test_area_estimada_sem_viirs():
    so_goes = inc.calcular(colecao([foco(-52.0, -6.6, 1, "GOES-19")]), AGORA)[0].iloc[0]
    com_viirs = inc.calcular(colecao([foco(-52.0, -6.6, 1, "NOAA-21")]), AGORA)[0].iloc[0]
    assert so_goes["area_estimada"] and so_goes["area_ha"] == 100.0   # pixel de 1 km
    assert not com_viirs["area_estimada"]


def test_passagem_do_viirs_depois_da_ultima_deteccao():
    fogo = [foco(-52.0, -6.6, 10, "NOAA-20")]                    # visto há 10 h
    outro_lugar = [foco(-51.0, -5.0, 2, "NOAA-20"), foco(-51.01, -5.0, 2, "NOAA-20")]  # ~200 km, há 2 h
    longe = [foco(-40.0, -3.0, 1, "NOAA-21")]                    # ~1.300 km: não cobre
    gdf, _ = inc.calcular(colecao(fogo + outro_lugar + longe), AGORA)
    r = gdf.set_index(gdf["horas_desde_ultima"]).loc[10.0]
    assert r["passagens_viirs"] == 1                             # os 2 focos = 1 passagem
    assert r["ultima_passagem_viirs_h"] == 2.0


def test_sem_passagem_do_viirs():
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 5, "NOAA-20"), foco(-52.0, -6.6, 1, "GOES-19")]), AGORA)
    r = gdf.iloc[0]
    assert r["passagens_viirs"] == 0
    assert r["ultima_passagem_viirs_h"] != r["ultima_passagem_viirs_h"]  # NaN: não passou


def _fp(destinacao):
    return gpd.GeoDataFrame({"nome": ["Gleba"], "destinacao": [destinacao]},
                            geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")


def test_prioridade_em_terra_publica_sem_car():
    fs = [foco(-52.0 + i * D, -6.6, 1) for i in range(6)]  # grave, sem CAR baixado
    for destinacao, prioridade in (("Não destinada", True), ("Propriedade não identificada", True), ("Destinada", False)):
        r = inc.calcular(colecao(fs), AGORA, {"fp": _fp(destinacao)})[0].iloc[0]
        assert r["gravidade"] >= inc.GRAVIDADE_ALTA
        assert bool(r["prioridade_maxima"]) is prioridade, destinacao
    r = inc.calcular(colecao(fs), AGORA, {"fp": _fp("Propriedade não identificada")})[0].iloc[0]
    assert "propriedade não identificada" in r["onde"]


def test_apa_e_imovel_privado_nao_sao_prioridade():
    fs = [foco(-52.0 + i * D, -6.6, 1) for i in range(6)]
    apa = gpd.GeoDataFrame({"nome": ["APA Teste"], "regime": ["Permite imóvel privado"]},
                           geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")
    car = gpd.GeoDataFrame({"codigo": ["PA-9"], "risco": [15]}, geometry=[box(-52.01, -6.61, -51.99, -6.59)], crs="EPSG:4326")
    r = inc.calcular(colecao(fs), AGORA, {"uc": apa, "car": car})[0].iloc[0]
    assert r["gravidade"] >= inc.GRAVIDADE_ALTA and r["imoveis_car"] == 1
    assert not r["prioridade_maxima"]


def test_assentamento_ambiental_e_prioridade():
    fs = [foco(-52.0 + i * D, -6.6, 1) for i in range(6)]
    for nome, prioridade in (("PDS SAO MALAQUIAS", True), ("PAE Ilha Grande", True),
                             ("PROJETO DE ASSENTAMENTO FLORESTAL X", True), ("PA Nova Esperança", False),
                             # PA comum batizado com o nome da antiga fazenda "Florestal Maracassumé"
                             ("PA FLORESTAL/MARACASSUMÉ", False)):
        fp = gpd.GeoDataFrame({"nome": [nome], "destinacao": ["Destinada"]},
                              geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")
        r = inc.calcular(colecao(fs), AGORA, {"fp": fp})[0].iloc[0]
        assert bool(r["prioridade_maxima"]) is prioridade, nome
        assert ("Assentamento ambiental" in r["onde"]) is prioridade


def test_municipio_do_incendio():
    mun = gpd.GeoDataFrame({"nome": ["Altamira", "Outro"], "uf": ["PA", "PA"]},
                           geometry=[box(-52.5, -7, -51.5, -6), box(-40, -5, -39, -4)], crs="EPSG:4326")
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 1), foco(-30.0, -6.6, 1)]), AGORA, {"mun": mun})
    assert sorted(gdf["municipio"]) == ["", "Altamira (PA)"]


def test_floresta_destinada_aparece_no_onde_mas_nao_e_prioridade():
    fs = [foco(-52.0 + i * D, -6.6, 1) for i in range(6)]
    fp = gpd.GeoDataFrame({"nome": ["PA NOVA ESPERANCA"], "destinacao": ["Destinada"]},
                          geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")
    r = inc.calcular(colecao(fs), AGORA, {"fp": fp})[0].iloc[0]
    assert "Floresta pública destinada: PA NOVA ESPERANCA" in r["onde"]
    assert "não verificada" not in r["onde"]
    assert not r["prioridade_maxima"]


def _linha(lon, lat, horas, sat="NPP-375"):
    return [lon, lat, MS(AGORA - timedelta(hours=horas)), sat]


def test_onde_estao_os_incendios_por_janela():
    ti = gpd.GeoDataFrame({"nome": ["TI A"]}, geometry=[box(-52.1, -6.7, -51.9, -6.5)], crs="EPSG:4326")
    uc = gpd.GeoDataFrame({"nome": ["Parque", "APA"], "regime": ["Proíbe imóvel privado", "Permite imóvel privado"]},
                          geometry=[box(-50.1, -5.1, -49.9, -4.9), box(-48.1, -4.1, -47.9, -3.9)], crs="EPSG:4326")
    fp = gpd.GeoDataFrame({"nome": ["FP", "FP2"], "destinacao": ["Não destinada", "Destinada"]},
                          geometry=[box(-52.1, -6.7, -51.9, -6.5), box(-46.1, -3.1, -45.9, -2.9)], crs="EPSG:4326")
    car = gpd.GeoDataFrame({"codigo": ["PA-1500000-X"], "risco": [0]}, geometry=[box(-44.1, -2.1, -43.9, -1.9)], crs="EPSG:4326")
    hist = {"desde": (AGORA - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%SZ"), "focos": [
        _linha(-52.0, -6.6, 2), _linha(-52.0 + D, -6.6, 3),   # um incêndio, em TI e FP ao mesmo tempo (48 h)
        _linha(-50.0, -5.0, 60),                              # parque: só a partir de 3 dias
        _linha(-48.0, -4.0, 5),                               # APA: outras terras identificadas
        _linha(-46.0, -3.0, 5),                               # floresta destinada: outras
        _linha(-44.0, -2.0, 30),                              # imóvel do CAR
        _linha(-40.0, -8.0, 100),                             # fora de tudo: sem identificação (semana)
        _linha(-52.05, -6.55, 150),                           # TI, 6 dias atrás (outro incêndio)
    ]}
    camadas = {"ti": ti, "uc": uc, "fp": fp, "car": car}
    r = inc.contar_onde(hist, AGORA, camadas)["janelas"]
    assert {k: r["48h"][k] for k in ("todos", "prot", "ti", "uc", "fp", "car", "outras", "sem")} == \
        {"todos": 4, "prot": 1, "ti": 1, "uc": 0, "fp": 1, "car": 1, "outras": 2, "sem": 0}
    assert r["3d"]["todos"] == 5 and r["3d"]["prot"] == 2 and r["3d"]["uc"] == 1
    w = r["7d"]
    assert w["todos"] == 7 and w["prot"] == 3 and w["sem"] == 1 and w["completo"] is True
    assert w["prot"] + w["car"] + w["outras"] + w["sem"] == w["todos"]  # cada incêndio numa linha só


def test_48h_usa_os_mesmos_incendios_do_mapa():
    gdf, _ = inc.calcular(colecao([foco(-52.0, -6.6, 1), foco(-50.0, -5.0, 2)]), AGORA)
    hist = {"desde": (AGORA - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"), "focos": []}
    r = inc.contar_onde(hist, AGORA, {}, inc_48h=gdf)["janelas"]
    assert r["48h"]["todos"] == len(gdf) == 2 and r["48h"]["sem"] == 2


def test_contagem_marca_janela_incompleta():
    hist = {"desde": (AGORA - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"), "focos": []}
    r = inc.contar_onde(hist, AGORA)["janelas"]
    assert r["48h"]["completo"] and not r["3d"]["completo"] and not r["7d"]["completo"]
