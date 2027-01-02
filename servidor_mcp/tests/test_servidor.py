"""Testes sem internet: os arquivos do Vigia são trocados por dados de exemplo."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
import requests
from mcp import Client

import dados
from servidor import mcp


def incendio(municipio, fase, gravidade, onde="Situação da terra não verificada", prioridade=False, lon=-52.0, lat=-3.0):
    return {"type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[[lon, lat], [lon + .02, lat], [lon + .02, lat + .01], [lon, lat + .01], [lon, lat]]]},
            "properties": {"municipio": municipio, "fase": fase, "estado": {"ativo": "Ativo agora (visto nas últimas 6 h)", "recente": "Visto há 8 h",
                                                                          "apagado": "Não detectado há 30 h"}[fase],
                           "gravidade": gravidade, "prioridade_maxima": prioridade, "novo": False, "onde": onde, "area_ha": 70.3, "area_estimada": False,
                           "primeira_deteccao": "2026-12-29T16:00:00Z", "ultima_deteccao": "2026-12-30T14:00:00Z"}}


QUADRADO = {"type": "Polygon", "coordinates": [[[-53, -4], [-51, -4], [-51, -2], [-53, -2], [-53, -4]]]}

def agora_menos(minutos):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutos)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture(autouse=True)
def arquivos(monkeypatch):
    conteudo = {
        dados.INCENDIOS: {"features": [
            incendio("Altamira (PA)", "ativo", 40),
            incendio("Altamira (PA)", "ativo", 72, "Terra indígena: Exemplo", prioridade=True),
            incendio("Altamira (PA)", "apagado", 5),
            incendio("São Félix do Xingu (PA)", "recente", 60),
            incendio("Bom Jesus (PI)", "ativo", 30),
            incendio("", "ativo", 20),
        ]},
        dados.STATUS: {"atualizado_em": agora_menos(12), "incendios": 100, "ativos_6h": 30, "novos_6h": 20,"graves": 10, "prioridade_maxima": 5},
        dados.PROTEGIDAS: {"janelas": {"48h": {"ti": 1, "uc": 2, "fp": 3},
                                       "3d": {"ti": 4, "uc": 5, "fp": 6},
                                       "7d": {"ti": 7, "uc": 8, "fp": 9}}},
        dados.TERRAS_INDIGENAS: {"features": [{"geometry": QUADRADO, "properties": {"nome": "TI Exemplo"}}]},
        dados.UNIDADES: {"features": [{"geometry": QUADRADO, "properties": {"nome": "Parque Exemplo"}}]},
        dados.FLORESTAS: {"features": [{"geometry": QUADRADO, "properties": {"nome": "Gleba Exemplo", "destinacao": "Não destinada"}}]},
        dados.EMBARGOS: {"features": [{"geometry": QUADRADO, "properties": {"termo": "123-E", "data_embargo": "2024-05-10"}}]},
        dados.STATUS_TERRAS: {"atualizado_em": "2026-12-21T03:54:16Z"},
        dados.MUNICIPIOS: {"features": [{"properties": {"nome": n, "uf": u}} for n, u in [
            ("Altamira", "PA"), ("São Félix do Xingu", "PA"), ("Bom Jesus", "PI"), ("Bom Jesus", "RN"), ("Marabá", "PA")]]},
    }
    dados._cache.clear()
    monkeypatch.setattr(dados, "_baixar", lambda chave: conteudo[chave])
    return conteudo


def chamar(ferramenta="incendios_ativos", **argumentos):
    """Chama a ferramenta como um assistente faria, passando pelo protocolo MCP."""
    async def _():
        async with Client(mcp) as cliente:
            return await cliente.call_tool(ferramenta, argumentos)
    return asyncio.run(_())


def test_assistente_encontra_a_ferramenta():
    async def _():
        async with Client(mcp) as cliente:
            return (await cliente.list_tools()).tools
    ferramentas = {f.name: f for f in asyncio.run(_())}
    assert set(ferramentas) == {"incendios_ativos", "resumo_da_situacao", "o_que_existe_no_ponto"}
    assert all(f.annotations.read_only_hint for f in ferramentas.values())
    f = ferramentas["incendios_ativos"]
    assert set(f.input_schema["properties"]) == {"municipio", "uf", "incluir_recentes", "gravidade_minima", "limite"}


def test_municipio_do_mais_grave_para_o_menos_grave():
    r = chamar(municipio="altamira").structured_content
    assert r["lugar"] == "Altamira (PA)" and r["encontrados"] == 2
    assert [i["gravidade"] for i in r["incendios"]] == [72, 40]
    assert r["incendios"][0]["prioridade_maxima"] and r["incendios"][0]["ver_no_mapa"].endswith("#11.0/-2.995/-51.99")
    assert not r["dados_atrasados"] and "indícios" in r["aviso"]


def test_sem_ativos_mostra_que_ha_fogo_recente():
    r = chamar(municipio="Sao Felix do Xingu").structured_content
    assert r["encontrados"] == 0 and r["contagem"]["vistos_entre_6h_e_24h"] == 1
    assert chamar(municipio="Sao Felix do Xingu", incluir_recentes=True).structured_content["encontrados"] == 1


def test_municipio_sem_fogo_e_diferente_de_municipio_errado():
    assert chamar(municipio="Marabá").structured_content["encontrados"] == 0
    r = chamar(municipio="Altamiro")
    assert r.is_error and "Altamira (PA)" in r.content[0].text


def test_mesmo_nome_em_dois_estados():
    assert chamar(municipio="Bom Jesus").structured_content["lugar"] == "Bom Jesus (PI), Bom Jesus (RN)"
    assert chamar(municipio="Bom Jesus/RN").structured_content["encontrados"] == 0
    assert chamar(municipio="Bom Jesus", uf="PI").structured_content["encontrados"] == 1


def test_estado_regiao_e_filtros():
    assert chamar(uf="PA").structured_content["encontrados"] == 2
    tudo = chamar().structured_content
    assert tudo["lugar"] == "Norte e Nordeste" and tudo["encontrados"] == 4
    assert chamar(gravidade_minima=50).structured_content["encontrados"] == 1
    um = chamar(limite=1).structured_content
    assert um["encontrados"] == 4 and len(um["incendios"]) == 1
    assert chamar(uf="SP").is_error and chamar(limite=500).is_error

def test_resumo_da_situacao():
    r = chamar("resumo_da_situacao").structured_content
    assert r["total_incendios"] == 100 and r["novos"] == 20
    assert r["terras"]["incendios_ultimas_48h"]["terra_indigena"] == 1
    assert r["terras"]["incendios_ultimos_7_dias"]["floresta_nao_destinada"] == 9
    assert not chamar("resumo_da_situacao").is_error


def test_avisa_quando_os_dados_estao_atrasados(arquivos):
    arquivos[dados.STATUS]["atualizado_em"] = agora_menos(400)
    assert chamar().structured_content["dados_atrasados"]

def test_terras_no_ponto():
    quadrado = {"type": "Polygon", "coordinates": [[[-53, -4], [-51, -4], [-51, -2], [-53, -2], [-53, -4]]]}
    camada = dados.preparar({"features": [{"geometry": quadrado, "properties": {"nome": "Exemplo"}}]})
    assert dados.terras_no_ponto(camada, latitude=-3, longitude=-52) == [{"nome": "Exemplo"}]
    assert dados.terras_no_ponto(camada, latitude=-10, longitude=-52) == []


def test_o_que_existe_no_ponto():
    r = chamar("o_que_existe_no_ponto", latitude=-3, longitude=-52).structured_content
    assert r["terras_indigenas"] == ["TI Exemplo"]
    assert r["unidades_de_conservacao"] == ["Parque Exemplo"]
    assert r["bases_atualizadas_em"] == "2026-12-21T03:54:16Z"
    assert r["florestas_publicas"] == ["Gleba Exemplo (Não destinada)"]
    assert r["embargos_ibama"] == ["Termo 123-E, de 2024-05-10"]
    fora = chamar("o_que_existe_no_ponto", latitude=-10, longitude=-52).structured_content
    assert fora["terras_indigenas"] == []
    assert chamar("o_que_existe_no_ponto", latitude=-25.4, longitude=-49.3).is_error


def test_falha_na_internet(monkeypatch):
    def cair(chave):
        raise requests.ConnectionError("fora do ar")

    chamar()                                                   # guarda uma cópia
    monkeypatch.setattr(dados, "_baixar", cair)
    monkeypatch.setattr(dados, "VALIDADE_S", dict.fromkeys(dados.VALIDADE_S, 0))
    assert chamar().structured_content["encontrados"] == 4      # usa a cópia antiga
    dados._cache.clear()
    r = chamar()
    assert r.is_error and "alguns minutos" in r.content[0].text


@pytest.mark.parametrize("texto", ["Altamira", "Altamira (PA)", "ALTAMIRA/pa", "Altamira, PA", "Altamira - PA", " altamira "])
def test_formas_de_escrever(texto, arquivos):
    assert dados.achar_municipios(arquivos[dados.MUNICIPIOS], texto) == ["Altamira (PA)"]
