"""Embargos do Ibama: download por páginas e proteção de dados pessoais (servidor falso)."""
import json
from datetime import datetime, timedelta, timezone

import geopandas as gpd
from shapely.geometry import box

from incendios import main as inc
from territorios import embargos_ibama as eb


class Resp:
    def __init__(self, dados):
        self.dados = dados

    def raise_for_status(self):
        pass

    def json(self):
        return self.dados


class PamgiaFalso:
    """5 embargos, páginas de 2; devolve até colunas proibidas, para testar a barreira."""
    def __init__(self):
        self.pedidos = []

    def get(self, url, params, timeout):
        self.pedidos.append(dict(params))
        if params.get("returnCountOnly"):
            return Resp({"count": 5})
        ini, qtd = int(params["resultOffset"]), int(params["resultRecordCount"])
        fs = [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[-52, -6], [-51.9, -6], [-51.9, -5.9], [-52, -6]]]},
               "properties": {"objectid": i, "num_tad": str(i), "nome_embargado": "Fulano", "cpf_cnpj_embargado": "000"}}
              for i in range(5)][ini:ini + qtd]
        return Resp({"type": "FeatureCollection", "features": fs})


def test_pede_so_colunas_permitidas():
    p = eb.parametros((-74, -18, -34, 5), 2000)
    pedidas = set(p["outFields"].split(","))
    assert not pedidas & eb.PROIBIDAS
    assert p["resultOffset"] == "2000" and p["orderByFields"] == "objectid ASC" and p["inSR"] == "4326"


def test_baixa_por_paginas_e_apaga_dados_pessoais(tmp_path, monkeypatch):
    monkeypatch.setattr(eb, "POR_PAGINA", 2)
    srv = PamgiaFalso()
    arqs = eb.baixar(tmp_path, (-74, -18, -34, 5), sessao=srv, pausa=0)
    assert [a.name for a in arqs] == ["p_0000000.geojson", "p_0000002.geojson", "p_0000004.geojson"]
    texto = "".join(a.read_text(encoding="utf-8") for a in arqs)
    assert "Fulano" not in texto and "cpf_cnpj" not in texto
    # de novo: ainda válido, nenhum pedido
    srv2 = PamgiaFalso()
    eb.baixar(tmp_path, (-74, -18, -34, 5), sessao=srv2, pausa=0)
    assert srv2.pedidos == []


def test_fogo_em_area_embargada_e_prioridade():
    agora = datetime(2026, 9, 10, 18, tzinfo=timezone.utc)
    ms = int((agora - timedelta(hours=1)).timestamp() * 1000)
    fs = [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [-52.0 + i * 0.0034, -6.6]},
           "properties": {"satelite": "NOAA-20", "t": ms}} for i in range(6)]
    emb = gpd.GeoDataFrame({"termo": ["123-E"]}, geometry=[box(-52.01, -6.61, -51.97, -6.59)], crs="EPSG:4326")
    gdf, _ = inc.calcular({"features": fs}, agora, {"emb": emb})
    r = gdf.iloc[0]
    assert r["area_embargada"] == "123-E" and "Área embargada pelo Ibama (termo 123-E)" in r["onde"]
    assert r["gravidade"] >= inc.GRAVIDADE_ALTA and r["prioridade_maxima"]
