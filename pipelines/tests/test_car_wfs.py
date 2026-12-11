"""Download do CAR pelo WFS do SICAR, com um servidor falso (sem internet)."""
import json

import geopandas as gpd
import pytest
from shapely.geometry import box

from territorios import car_wfs
from territorios import main as t


def _feature(i, status="AT"):
    x = -52.0 + i * 0.01
    return {
        "type": "Feature", "id": f"sicar_imoveis_pa.{i}",
        "geometry": {"type": "MultiPolygon", "coordinates": [[[[x, -6.6], [x + 0.005, -6.6], [x + 0.005, -6.595], [x, -6.595], [x, -6.6]]]]},
        "properties": {"cod_imovel": f"PA-1507300-{i:04d}", "status_imovel": status, "dat_criacao": "2019-05-25T15:57:11.171Z",
                       "data_atualizacao": "2024-11-10T09:11:59.172Z", "area": 3.48, "condicao": "Aguardando análise",
                       "uf": "PA", "municipio": "São Félix do Xingu", "cod_municipio_ibge": 1507300, "m_fiscal": 0.05, "tipo_imovel": "IRU"},
    }


class Resposta:
    def __init__(self, texto):
        self.text = texto

    def raise_for_status(self):
        pass

    def json(self):
        return json.loads(self.text)


class ServidorFalso:
    """Imita o GeoServer: 5 imóveis, páginas de 2."""
    def __init__(self, n=5):
        self.feicoes = [_feature(i) for i in range(n)]
        self.pedidos = []

    def get(self, url, params, timeout):
        self.pedidos.append(dict(params))
        if params.get("resultType") == "hits":
            return Resposta(f'<wfs:FeatureCollection numberMatched="{len(self.feicoes)}" numberReturned="0"/>')
        ini, qtd = int(params["startIndex"]), int(params["count"])
        return Resposta(json.dumps({"type": "FeatureCollection", "features": self.feicoes[ini:ini + qtd]}))


def test_parametros_com_municipios():
    p = car_wfs.parametros("PA", 4000, 2000, ["1507300", "1500602"])
    assert p["typeNames"] == "sicar:sicar_imoveis_pa"
    assert p["startIndex"] == "4000" and p["outputFormat"] == "application/json"
    assert p["CQL_FILTER"] == "cod_municipio_ibge IN (1507300,1500602)"


def test_valida_env(monkeypatch):
    monkeypatch.setenv("CAR_UFS", "pa, mt")
    assert car_wfs.ler_ufs() == ["PA", "MT"]
    monkeypatch.setenv("CAR_UFS", "XX")
    with pytest.raises(SystemExit):
        car_wfs.ler_ufs()
    monkeypatch.setenv("CAR_MUNICIPIOS", "1507300; drop table")
    with pytest.raises(SystemExit):
        car_wfs.ler_municipios()


def test_baixa_em_paginas_e_retoma(tmp_path, monkeypatch):
    monkeypatch.setattr(car_wfs, "POR_PAGINA", 2)
    srv = ServidorFalso(5)
    pasta = car_wfs.baixar_uf(tmp_path, "PA", ["1507300"], sessao=srv, pausa=0)
    assert sorted(p.name for p in pasta.glob("p_*.geojson")) == ["p_0000000.geojson", "p_0000002.geojson", "p_0000004.geojson"]
    assert json.loads((pasta / "_completo.json").read_text())["imoveis"] == 5
    # segunda execução: download ainda válido, nenhum pedido novo
    srv2 = ServidorFalso(5)
    car_wfs.baixar_uf(tmp_path, "PA", ["1507300"], sessao=srv2, pausa=0)
    assert srv2.pedidos == []
    # download interrompido: sem a marca, só as páginas que faltam são pedidas
    (pasta / "_completo.json").unlink()
    (pasta / "p_0000004.geojson").unlink()
    srv3 = ServidorFalso(5)
    car_wfs.baixar_uf(tmp_path, "PA", ["1507300"], sessao=srv3, pausa=0)
    assert [p.get("startIndex") for p in srv3.pedidos] == [None, "4"]


def test_padronizar_car_colunas_do_wfs():
    feats = [_feature(0), _feature(1, "CA"), _feature(0)]  # um cancelado, um repetido
    g = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4674")
    g.columns = [c.lower() for c in g.columns]
    p = t.padronizar_car(g)
    assert len(p) == 1
    r = p.iloc[0]
    assert r["codigo"] == "PA-1507300-0000" and r["situacao"] == "Ativo"
    assert r["tipo_imovel"] == "Imóvel rural" and r["municipio"] == "São Félix do Xingu"
    assert r["inscrito_em"] == "2019-05-25" and r["condicao"] == "Aguardando análise"


def test_contexto_tls_continua_seguro():
    import ssl

    ctx = car_wfs.contexto_tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2
    nomes = {c["name"] for c in ctx.get_ciphers()}
    assert "AES256-GCM-SHA384" in nomes  # troca de chaves RSA, aceita pelo SICAR
    assert not any("NULL" in n or "RC4" in n or "DES-CBC3" in n for n in nomes)


def test_sessao_monta_adaptador():
    s = car_wfs._sessao()
    assert type(s.get_adapter("https://geoserver.car.gov.br")).__name__ == "AdaptadorTLS"


def test_plano_de_download():
    assert car_wfs.plano_de_download([], ["1507300", "2105302"]) == [("PA", ["1507300"]), ("MA", ["2105302"])]
    assert car_wfs.plano_de_download(["PA"], []) == [("PA", None)]
    # com municípios, CAR_UFS é ignorado: nunca baixa um estado inteiro sem querer
    assert car_wfs.plano_de_download(["PA", "TO"], ["2105302"]) == [("MA", ["2105302"])]
    with pytest.raises(SystemExit):
        car_wfs.plano_de_download([], ["9900000"])


def test_ranking_de_municipios():
    import geopandas as gpd
    from shapely.geometry import box

    from territorios import municipios_com_fogo as mf

    mun = gpd.GeoDataFrame({"codigo": ["2100001", "2100002"], "nome": ["Norte", "Sul"], "uf": ["MA", "MA"]},
                           geometry=[box(-46, -3, -45, -2), box(-46, -5, -45, -4)], crs="EPSG:4326")
    def inc(x, y, estado, grav, novo):
        return {"id": f"I{x}{y}", "estado": estado, "gravidade": grav, "novo": novo, "area_ha": 14.1, "geometry": box(x, y, x + 0.003, y + 0.003)}
    incs = gpd.GeoDataFrame([inc(-45.5, -4.5, "Ativo agora", 60, True), inc(-45.6, -4.6, "Ativo agora", 40, False),
                             inc(-45.5, -2.5, "Ativo agora", 55, True), inc(-45.4, -2.4, "Sem detecção há 30 h", 20, False)],
                            crs="EPSG:4326")
    r = mf.ranking(incs, mun)
    assert list(r["nome"]) == ["Sul", "Norte"]
    # de manhã, sem nada ativo: vale quem teve mais fogo nas últimas 24/48 h
    manha = incs.assign(estado="Visto há 10 h", fase=["recente", "apagado", "recente", "recente"])
    assert list(mf.ranking(manha, mun)["nome"]) == ["Norte", "Sul"]
    assert r.iloc[0][["ativos", "graves", "novos", "total"]].tolist() == [2, 1, 1, 2]
    assert r.iloc[1][["ativos", "total"]].tolist() == [1, 2]


def test_municipios_usa_ibge_e_guarda(tmp_path, monkeypatch):
    from territorios import municipios_com_fogo as mf

    monkeypatch.setattr(mf, "PASTA_IBGE", tmp_path)
    pedidos = []

    def falso(url):
        pedidos.append(url)
        if "malhas" in url:
            return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"codarea": "2100001"},
                    "geometry": {"type": "Polygon", "coordinates": [[[-46, -3], [-45, -3], [-45, -2], [-46, -3]]]}}]}
        return [{"id": 2100001, "nome": "Município Teste"}]

    g = mf.municipios("MA", baixar=falso)
    assert g.iloc[0]["nome"] == "Município Teste" and "/estados/21" in pedidos[0]
    mf.municipios("MA", baixar=falso)
    assert len(pedidos) == 2  # segunda vez lê do disco
