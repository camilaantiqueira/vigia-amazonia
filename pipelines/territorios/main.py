"""Camadas de território: terras indígenas, unidades de conservação, florestas públicas e CAR.

Fontes oficiais (baixadas automaticamente e guardadas em pipelines/dados_brutos/):
  ti   Funai, terras indígenas em todas as fases (GeoServer, SHAPE-ZIP)
  uc   MMA, Cadastro Nacional de Unidades de Conservação (CNUC, shapefile)
  fp   Serviço Florestal Brasileiro, Cadastro Nacional de Florestas Públicas (CNFP, shapefile)
  car  SICAR, pelo GeoServer público (WFS), sem captcha. Escolha os estados em CAR_UFS
       e, se quiser só alguns municípios, CAR_MUNICIPIOS (veja territorios/car_wfs.py).
       Arquivos baixados à mão em car.gov.br (.zip "Área do Imóvel") colocados em
       pipelines/dados_brutos/car/ também são lidos, junto com os do GeoServer.

Para usar um arquivo mais novo que o do link, coloque-o em pipelines/dados_brutos/<camada>/
(.zip, .shp, .gpkg ou .geojson): ele tem prioridade sobre o download.

Saída (pasta local ou R2): territorios/ti.geojson, uc.geojson, florestas_publicas.geojson,
car/<UF>.* (um conjunto por estado) e status.json. Cada imóvel do CAR traz a área sobreposta a terra indígena,
unidade de conservação e floresta pública não destinada, e o risco fundiário. O fogo em cada
imóvel vem do pipeline de incêndios (incendios/por_imovel.json), atualizado a cada 30 minutos.

Rodar: na pasta pipelines/, `python -m territorios.main`
Ver as colunas de cada fonte (útil quando a fonte muda): `python -m territorios.main --diagnostico`
"""
from __future__ import annotations

import json
import os
import logging
import re
import unicodedata
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from common.armazenamento import Armazenamento
from common.config import ler_config
from common.limites import RETANGULOS, descricao_recorte, recorte_escolhido

log = logging.getLogger("territorios")

PASTA_BRUTOS = Path(__file__).resolve().parent.parent / "dados_brutos"
CRS_AREA = "EPSG:5880"  # Brasil Policônica, em metros: para calcular áreas
MAX_IDADE_DOWNLOAD = 30 * 24 * 3600  # baixa de novo depois de 30 dias

FONTES = {
    "ti": {
        "nome": "Terras indígenas",
        "orgao": "Funai",
        "url": "https://geoserver.funai.gov.br/geoserver/Funai/ows?service=WFS&version=1.0.0&request=GetFeature"
               "&typeName=Funai%3Atis_poligonais&maxFeatures=10000&outputFormat=SHAPE-ZIP",
        "simplificar": 0.0005,
        "saida": "territorios/ti.geojson",
        "zoom": (3, 12),
    },
    "uc": {
        "nome": "Unidades de conservação",
        "orgao": "MMA/CNUC",
        "url": "https://dados.mma.gov.br/dataset/44b6dc8a-dc82-4a84-8d95-1b0da7c85dac/resource/"
               "6ba9a557-87e8-4882-acb7-b3e0f0ea192d/download/shp_cnuc_2025_08.zip",
        "simplificar": 0.0005,
        "saida": "territorios/uc.geojson",
        "zoom": (3, 12),
    },
    "fp": {
        "nome": "Florestas públicas",
        "orgao": "SFB/CNFP",
        "url": "https://mapas.florestal.gov.br/portal/sharing/rest/content/items/0bbb2f934edc4336ba185f1b82b83319/data",
        "simplificar": 0.001,
        "saida": "territorios/florestas_publicas.geojson",
        "zoom": (3, 12),
    },
    "emb": {
        "nome": "Áreas embargadas",
        "orgao": "Ibama (Pamgia)",
        "url": None,  # vem do serviço do Ibama (embargos_ibama.py), sem dados pessoais
        "simplificar": 0.0001,
        "saida": "territorios/embargos.geojson",
        "zoom": (5, 14),
    },
    "car": {
        "nome": "Imóveis no CAR",
        "orgao": "SICAR",
        "url": None,  # vem do WFS do SICAR (car_wfs.py) e/ou de arquivos em dados_brutos/car/
        "simplificar": 0.0001,
        "saida": "territorios/car.geojson",
        # imóveis só de perto (zoom 9+); de longe o site mostra a mancha de risco (_risco.geojson)
        "zoom": (9, 14),
    },
}

# quadradinhos do CAR leves: no máximo 300 KB cada, desenhos simplificados nos zooms
# intermediários (4 unidades de 4096 por quadradinho) e quase nada no zoom máximo
CAR_PMTILES_OPCOES = {"MAX_SIZE": "300000", "SIMPLIFICATION": "4", "SIMPLIFICATION_MAX_ZOOM": "1"}
GRADE_RISCO_GRAUS = 0.02  # ~2 km: grade da mancha de risco vista de longe
EXTENSOES = (".zip", ".shp", ".gpkg", ".geojson", ".json")


# ---------- obter e ler os arquivos ----------

def _arquivos_locais(chave: str) -> list[Path]:
    pasta = PASTA_BRUTOS / chave
    if not pasta.is_dir():
        return []
    return sorted(p for p in pasta.iterdir() if p.suffix.lower() in EXTENSOES and not p.name.startswith("_download"))


def _baixar(chave: str, url: str) -> Path:
    import requests

    pasta = PASTA_BRUTOS / chave
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / "_download.zip"
    if destino.is_file() and time.time() - destino.stat().st_mtime < MAX_IDADE_DOWNLOAD:
        log.info("%s: usando o download guardado (%s)", chave, destino.name)
        return destino
    log.info("%s: baixando %s", chave, url)
    with requests.get(url, timeout=600, stream=True, headers={"User-Agent": "VigiaAmazonia/0.1"}) as r:
        r.raise_for_status()
        tmp = destino.with_suffix(".parcial")
        with open(tmp, "wb") as f:
            for bloco in r.iter_content(1 << 20):
                f.write(bloco)
        tmp.replace(destino)
    return destino


def _camada_de_poligonos(alvo: str) -> str | None:
    """Arquivos com várias camadas (ex.: CNUC traz polígonos e pontos): escolhe a de polígonos."""
    import pyogrio

    try:
        camadas = pyogrio.list_layers(alvo)
    except Exception:
        return None
    if len(camadas) <= 1:
        return None
    for nome, tipo in camadas:
        if tipo is not None and "Polygon" in str(tipo):
            return str(nome)
    return str(camadas[0][0])


def _consertar_texto(valor):
    """Texto UTF-8 lido como latin-1. Shapefiles cortam campos em 254 bytes e às vezes
    partem uma letra acentuada ao meio; nesse caso, descarta só o pedaço final."""
    if not isinstance(valor, str):
        return valor
    try:
        bruto = valor.encode("latin-1")
    except UnicodeEncodeError:
        return valor
    try:
        return bruto.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.reason == "unexpected end of data":  # letra cortada no fim do campo
            return bruto[:e.start].decode("utf-8", errors="ignore")
        return valor  # o arquivo era mesmo latin-1: mantém


def _ler(caminho: Path) -> gpd.GeoDataFrame:
    alvo = f"zip://{caminho}" if caminho.suffix.lower() == ".zip" else str(caminho)
    camada = _camada_de_poligonos(alvo)
    opcoes = {"layer": camada} if camada else {}
    try:
        gdf = gpd.read_file(alvo, **opcoes)
    except UnicodeDecodeError:
        log.warning("%s: texto com codificação quebrada; lendo em modo tolerante", caminho.name)
        # ENCODING=LATIN1 (opção do GDAL) entrega os bytes crus como latin-1, sem tentar UTF-8;
        # o parâmetro encoding= do pyogrio não basta quando o shapefile tem .cpg dizendo UTF-8
        gdf = gpd.read_file(alvo, ENCODING="LATIN1", **opcoes)
        for col in gdf.columns:
            if col != "geometry" and pd.api.types.is_string_dtype(gdf[col]):
                gdf[col] = gdf[col].map(_consertar_texto)
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4674")  # SIRGAS 2000, padrão dos dados oficiais brasileiros
    return gdf


def _paginas_car() -> list[Path]:
    """Baixa (ou reaproveita) as páginas do WFS do SICAR pedidas em CAR_UFS."""
    from territorios import car_wfs

    try:
        return car_wfs.baixar_configurado(PASTA_BRUTOS / "car")
    except SystemExit:
        raise
    except Exception as e:  # servidor fora do ar: usa o que já tiver sido baixado
        log.warning("car: falha no GeoServer do SICAR (%s); usando páginas já baixadas", e)
        return sorted((PASTA_BRUTOS / "car" / "wfs").glob("*/p_*.geojson"))


def _paginas_embargos() -> list[Path]:
    """Baixa (ou reaproveita) os embargos do Ibama dentro do recorte do mapa."""
    from common.limites import RETANGULOS, recorte_escolhido
    from territorios import embargos_ibama

    try:
        return embargos_ibama.baixar(PASTA_BRUTOS / "emb", RETANGULOS[recorte_escolhido()])
    except Exception as e:  # serviço fora do ar: usa o que já tiver sido baixado
        log.warning("embargos: falha no serviço do Ibama (%s); usando páginas já baixadas", e)
        return sorted((PASTA_BRUTOS / "emb" / "pamgia").glob("p_*.geojson"))


def carregar(chave: str) -> gpd.GeoDataFrame | None:
    locais = _arquivos_locais(chave)
    if chave == "car":
        locais += _paginas_car()
    if chave == "emb":
        locais += _paginas_embargos()
    if locais:
        log.info("%s: lendo %d arquivo(s) de %s", chave, len(locais), PASTA_BRUTOS / chave)
        return _juntar(locais)
    if FONTES[chave]["url"]:
        return _juntar([_baixar(chave, FONTES[chave]["url"])])
    log.warning("%s: nenhum arquivo em %s; camada ignorada.", chave, PASTA_BRUTOS / chave)
    return None


def _juntar(arquivos: list[Path]) -> gpd.GeoDataFrame:
    partes = [_minusculas(_ler(p).to_crs("EPSG:4326")) for p in arquivos]
    gdf = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    return gdf[~shapely.is_missing(gdf.geometry.values) & ~shapely.is_empty(gdf.geometry.values)]


# ---------- CAR por estado ----------
# Cada estado é processado e publicado separado: territorios/car/<UF>.pmtiles (mapa),
# busca/<UF>/<município>.json (busca por código), blocos/<UF>/*.gpkg (para os incêndios), mais
# territorios/car/estados.json (lista para o painel) e cobertura.geojson (onde há CAR).
# Assim o mapa carrega só o estado escolhido, e um estado grande não estoura a memória.

def _uf_da_pasta(p: Path) -> str:
    """dados_brutos/car/wfs/pa_1507300/p_0000000.geojson -> PA"""
    return p.parent.name.split("_")[0].upper()


def fontes_car() -> dict[str, list[Path]]:
    """Arquivos do CAR agrupados por estado. Arquivos baixados à mão ficam em '?'."""
    grupos: dict[str, list[Path]] = {}
    for p in _paginas_car():
        grupos.setdefault(_uf_da_pasta(p), []).append(p)
    manuais = _arquivos_locais("car")
    if manuais:
        grupos["?"] = manuais
    return grupos


def _uf_dos_imoveis(car: gpd.GeoDataFrame) -> pd.Series:
    """UF de cada imóvel: coluna uf quando é uma sigla; senão, o início do código (PA-1507300-...)."""
    uf = car["uf"].astype(str).str.upper().str.strip()
    do_codigo = car["codigo"].astype(str).str.split("-").str[0].str.upper()
    return uf.where(uf.str.fullmatch(r"[A-Z]{2}"), do_codigo)


def _municipio_do_codigo(codigo: pd.Series) -> pd.Series:
    return codigo.astype(str).str.split("-").str[1].fillna("")


def cobertura_municipios(car: gpd.GeoDataFrame, uf: str) -> gpd.GeoDataFrame:
    """Contorno aproximado de cada município com CAR carregado (a partir de pontos dos imóveis)."""
    # os 4 cantos de cada imóvel (e não só um ponto): o contorno chega até a borda dos imóveis
    caixas = car.to_crs(CRS_AREA).geometry.envelope
    mun = _municipio_do_codigo(car["codigo"])
    linhas = []
    for m, grupo in caixas.groupby(mun):
        if not m:
            continue
        cantos = shapely.get_coordinates(grupo.values)
        casca = shapely.concave_hull(shapely.multipoints(cantos), ratio=0.3).buffer(2000)
        linhas.append({"uf": uf, "municipio_ibge": m, "geometry": casca})
    if not linhas:
        return gpd.GeoDataFrame(columns=["uf", "municipio_ibge", "geometry"], geometry="geometry", crs="EPSG:4326")
    return gpd.GeoDataFrame(linhas, geometry="geometry", crs=CRS_AREA).to_crs("EPSG:4326")


def grade_risco(car: gpd.GeoDataFrame, passo: float = GRADE_RISCO_GRAUS) -> dict:
    """Mancha de risco para ver de longe: imóveis com risco contados por quadradinho de
    ~2 km. Um ponto por quadradinho, com quantos imóveis de risco alto (40) e médio (15-25)."""
    c = car[car["risco"] > 0]
    if c.empty:
        return {"type": "FeatureCollection", "features": []}
    pt = c.to_crs("EPSG:4326").geometry.representative_point()
    df = pd.DataFrame({"gx": np.floor(pt.x / passo).astype(int), "gy": np.floor(pt.y / passo).astype(int),
                       "alto": (c["risco"] >= 40).astype(int).values, "medio": (c["risco"] < 40).astype(int).values})
    g = df.groupby(["gx", "gy"], as_index=False)[["alto", "medio"]].sum()
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round((r.gx + .5) * passo, 4), round((r.gy + .5) * passo, 4)]},
         "properties": {"alto": int(r.alto), "medio": int(r.medio)}} for r in g.itertuples()]}


def indice_car(car: gpd.GeoDataFrame) -> list:
    c = car.geometry.representative_point()
    return [[r.codigo, round(p.x, 5), round(p.y, 5), int(r.risco), int(r.sobreposicao != "Nenhuma"),
             0, *_caixa(r.geometry)]  # posição 5 reservada
            for r, p in zip(car.itertuples(), c)]


def publicar_busca_car(arm, uf: str, car: gpd.GeoDataFrame) -> list[str]:
    """Lista para a busca por código do CAR, um arquivo por município
    (territorios/car/busca/<UF>/<código IBGE>.json). O site só baixa o arquivo do
    município do código digitado, e só quando alguém busca. Devolve os municípios."""
    linhas = indice_car(car)
    muns = _municipio_do_codigo(car["codigo"]).tolist()
    por_mun: dict[str, list] = {}
    for m, linha in zip(muns, linhas):
        if m:
            por_mun.setdefault(m, []).append(linha)
    for m, ls in por_mun.items():
        arm.gravar_json(f"territorios/car/busca/{uf}/{m}.json", ls, cache_segundos=3600)
    return sorted(por_mun)


def publicar_car_uf(arm, uf: str, car: gpd.GeoDataFrame, falhas: dict) -> dict:
    """Publica o mapa, a busca e a mancha de risco do estado, e o CAR em blocos para os
    incêndios. Devolve os nomes dos blocos e dos municípios da busca."""
    import tempfile

    import pyogrio

    from common import car_blocos
    from common.blocos import gerar_pmtiles

    base = f"territorios/car/{uf}"
    try:
        zmin, zmax = FONTES["car"]["zoom"]
        arm.gravar(f"{base}.pmtiles", gerar_pmtiles(car, "car", zmin, zmax, CAR_PMTILES_OPCOES),
                   "application/vnd.pmtiles", cache_segundos=3600)
    except Exception as e:
        log.warning("car %s: não consegui gerar o PMTiles (%s)", uf, e)
        falhas[f"car_{uf}_pmtiles"] = str(e)[:300]
    busca = publicar_busca_car(arm, uf, car)
    arm.gravar_json(f"{base}_risco.geojson", grade_risco(car), "application/geo+json", cache_segundos=3600)
    # CAR em blocos de ~28 km, com todos os atributos: a cada rodada, os incêndios leem só os blocos com fogo
    blocos = car_blocos.dividir(car)
    with tempfile.TemporaryDirectory() as pasta:
        for nome, parte in blocos.items():
            arq = Path(pasta) / f"{nome}.gpkg"
            pyogrio.write_dataframe(parte, arq, layer="car", driver="GPKG", encoding="UTF-8")
            arm.gravar(car_blocos.chave_bloco(uf, nome), arq.read_bytes(),
                       "application/geopackage+sqlite3", cache_segundos=3600)
            arq.unlink()
    log.info("car %s: %d blocos para os incêndios, busca em %d municípios", uf, len(blocos), len(busca))
    return {"blocos": sorted(blocos), "busca": busca}


def _minusculas(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Nomes de coluna em minúsculas ANTES de juntar arquivos: assim COD_IMOVEL (shapefile)
    e cod_imovel (GeoServer) viram uma coluna só, e não duas com o mesmo nome."""
    gdf = gdf.rename_geometry("geometry") if gdf.geometry.name != "geometry" else gdf
    novos = {c: str(c).lower() for c in gdf.columns if c != "geometry"}
    gdf = gdf.rename(columns=novos)
    return gdf.loc[:, ~gdf.columns.duplicated()]


# ---------- padronizar atributos ----------

def coluna(gdf: pd.DataFrame, *candidatas: str) -> str | None:
    """Primeira coluna cujo nome é igual a, ou contém, uma das candidatas (sem maiúsculas)."""
    cols = [c for c in gdf.columns if c != "geometry"]
    for cand in candidatas:
        if cand in cols:
            return cand
    for cand in candidatas:
        for c in cols:
            if cand in c:
                return c
    return None


def _texto(gdf: pd.DataFrame, col: str | None) -> pd.Series:
    if col is None:
        return pd.Series([""] * len(gdf), index=gdf.index)
    return gdf[col].fillna("").astype(str).str.strip()


def _sem_acento(s: pd.Series) -> pd.Series:
    return s.str.normalize("NFKD").str.encode("ascii", "ignore").str.decode("ascii").str.upper()


def padronizar_ti(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame({
        "tipo": "Terra Indígena",
        "nome": _texto(g, coluna(g, "terrai_nom", "nome")),
        "etnia": _texto(g, coluna(g, "etnia_nome", "etnia")),
        "fase": _texto(g, coluna(g, "fase_ti", "fase")),
        "modalidade": _texto(g, coluna(g, "modalidade")),
        "uf": _texto(g, coluna(g, "uf_sigla", "uf")),
        "fonte": "Funai",
    }, geometry=g.geometry, crs=g.crs)


# Lei do SNUC (9.985/2000): quais categorias de UC admitem terra particular dentro.
REGIME_PROIBE = "Proíbe imóvel privado"
REGIME_PERMITE = "Permite imóvel privado"
REGIME_VERIFICAR = "Pode ter imóvel privado (verificar)"
UC_PERMITE = ("PROTECAO AMBIENTAL", "RELEVANTE INTERESSE", "PARTICULAR DO PATRIMONIO")
SIGLAS_PERMITE = re.compile(r"\b(APA|ARIE|RPPN)\b")
UC_VERIFICAR = ("MONUMENTO NATURAL", "REFUGIO DE VIDA SILVESTRE")


def regime_uc(categoria: str, nome: str = "") -> str:
    """Parques, reservas biológicas, estações ecológicas, florestas nacionais/estaduais,
    reservas extrativistas, de desenvolvimento sustentável e de fauna são de domínio
    público: imóvel privado dentro delas é indício forte. APA, ARIE e RPPN admitem
    terra particular. Monumento natural e refúgio de vida silvestre podem ter, se o uso
    for compatível."""
    texto = " ".join(str(x) for x in (categoria, nome))
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().upper()
    if any(k in texto for k in UC_PERMITE) or SIGLAS_PERMITE.search(texto):
        return REGIME_PERMITE
    if any(k in texto for k in UC_VERIFICAR):
        return REGIME_VERIFICAR
    return REGIME_PROIBE


def padronizar_uc(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    nome = _texto(g, coluna(g, "nome_uc", "nome"))
    categoria = _texto(g, coluna(g, "categoria", "categ"))
    return gpd.GeoDataFrame({
        "tipo": "Unidade de Conservação",
        "nome": nome,
        "categoria": categoria,
        "regime": [regime_uc(c, n) for c, n in zip(categoria, nome)],
        "grupo": _texto(g, coluna(g, "grupo")),
        "esfera": _texto(g, coluna(g, "esfera")),
        "fonte": "MMA/CNUC",
    }, geometry=g.geometry, crs=g.crs)


# Tipos do CNFP (Resolução SFB nº 2/2007):
#   A = destinada (UC, terra indígena, assentamento etc.)
#   B = domínio público, ainda não destinada
#   C = propriedade não identificada pelo SFB
DESTINACAO_POR_TIPO = {"A": "Destinada", "B": "Não destinada", "C": "Propriedade não identificada"}


def padronizar_fp(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    tipo_col = coluna(g, "tipo", "classe", "destinacao", "categoria")
    tipo = _texto(g, tipo_col)
    letra = tipo.str.upper().str.replace("TIPO", "", regex=False).str.strip()
    destinacao = letra.map(DESTINACAO_POR_TIPO)
    # sem o tipo, procura o texto "não destinada" nos outros campos
    tudo = _sem_acento(g.drop(columns="geometry").fillna("").astype(str).agg(" ".join, axis=1))
    sem_tipo = destinacao.isna()
    destinacao[sem_tipo] = tudo[sem_tipo].str.contains("NAO DESTINADA").map(
        {True: "Não destinada", False: "Sem informação"})
    return gpd.GeoDataFrame({
        "tipo": "Floresta pública",
        "nome": _texto(g, coluna(g, "nome")),
        "destinacao": destinacao,
        "classe": tipo,
        "governo": _texto(g, coluna(g, "governo", "esfera", "dominio")),
        "orgao": _texto(g, coluna(g, "orgao", "gestor")),
        "fonte": "SFB/CNFP",
    }, geometry=g.geometry, crs=g.crs)


STATUS_CAR = {"AT": "Ativo", "PE": "Pendente", "SU": "Suspenso", "CA": "Cancelado"}
TIPO_CAR = {"IRU": "Imóvel rural", "AST": "Assentamento da reforma agrária",
            "PCT": "Território de povos e comunidades tradicionais"}


def _data(gdf: pd.DataFrame, col: str | None) -> pd.Series:
    """Só a data (AAAA-MM-DD) de colunas como 2019-05-25T15:57:11.171Z."""
    return _texto(gdf, col).str.slice(0, 10)


def padronizar_car(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Aceita as colunas do WFS do SICAR e as dos shapefiles baixados à mão."""
    status = _texto(g, coluna(g, "status_imovel", "ind_status", "status"))
    tipo = _texto(g, coluna(g, "tipo_imovel", "tipo_imove", "ind_tipo"))
    out = gpd.GeoDataFrame({
        "tipo": "Imóvel no CAR",
        "codigo": _texto(g, coluna(g, "cod_imovel", "codigo")),
        "situacao": status.map(lambda v: STATUS_CAR.get(v.upper(), v)),
        "condicao": _texto(g, coluna(g, "condicao", "des_condic", "condicao_i")),
        "tipo_imovel": tipo.map(lambda v: TIPO_CAR.get(v.upper(), v)),
        "municipio": _texto(g, coluna(g, "municipio", "nom_munici")),
        "uf": _texto(g, coluna(g, "uf", "cod_estado")),
        "inscrito_em": _data(g, coluna(g, "dat_criacao", "data_criacao")),
        "atualizado_em": _data(g, coluna(g, "data_atualizacao", "dat_atualizacao")),
        "fonte": "SICAR",
    }, geometry=g.geometry, crs=g.crs)
    # cancelados não valem mais; páginas e arquivos repetidos não contam duas vezes
    out = out[out["situacao"] != "Cancelado"]
    com_codigo = out["codigo"] != ""
    return gpd.GeoDataFrame(pd.concat([out[com_codigo].drop_duplicates("codigo"), out[~com_codigo]]),
                            geometry="geometry", crs=g.crs)


def _data_ms(gdf: pd.DataFrame, col: str | None) -> pd.Series:
    """Datas do ArcGIS vêm em milissegundos desde 1970; vira AAAA-MM-DD."""
    if col is None:
        return pd.Series("", index=gdf.index)
    v = gdf[col]
    if pd.api.types.is_numeric_dtype(v):
        return pd.to_datetime(v, unit="ms", errors="coerce", utc=True).dt.strftime("%Y-%m-%d").fillna("")
    return pd.to_datetime(v, errors="coerce", utc=True).dt.strftime("%Y-%m-%d").fillna("")


def padronizar_emb(g: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Embargos do Ibama, só com informações públicas do termo (sem nome nem CPF/CNPJ)."""
    num, serie = _texto(g, coluna(g, "num_tad")), _texto(g, coluna(g, "serie_tad"))
    termo = num.where(serie == "", num + "-" + serie)
    area = pd.to_numeric(g[coluna(g, "qtd_area_embargada")], errors="coerce") if coluna(g, "qtd_area_embargada") else None
    out = gpd.GeoDataFrame({
        "tipo": "Área embargada (Ibama)",
        "termo": termo,
        "data_embargo": _data_ms(g, coluna(g, "dat_embargo")),
        "infracao": _texto(g, coluna(g, "des_infracao")).str.slice(0, 300),
        "area_embargada_ha": area.round(1) if area is not None else None,
        "bioma": _texto(g, coluna(g, "des_tipo_bioma")),
        "municipio": _texto(g, coluna(g, "municipio")),
        "uf": _texto(g, coluna(g, "uf")),
        "fonte": "Ibama",
    }, geometry=g.geometry, crs=g.crs)
    # páginas repetidas não contam duas vezes
    if "objectid" in g.columns:
        out = out[~g["objectid"].duplicated().to_numpy()]
    return out


PADRONIZAR = {"ti": padronizar_ti, "uc": padronizar_uc, "fp": padronizar_fp, "emb": padronizar_emb, "car": padronizar_car}


# ---------- geometria ----------

PRECISAO = 0.00001  # ~1 m: deixa o arquivo menor sem mudar o desenho


def _arredondar_uma(g):
    """Arredonda as coordenadas de um polígono; se o GEOS reclamar, tenta consertar antes."""
    if g is None:
        return g
    for tentativa in (g, shapely.make_valid(g), g.buffer(0)):
        try:
            return shapely.set_precision(tentativa, PRECISAO)
        except shapely.errors.GEOSException:
            continue
    return g  # não deu para arredondar: fica com as coordenadas originais


def arredondar(geom):
    try:
        return shapely.set_precision(geom, PRECISAO)
    except shapely.errors.GEOSException:
        # algum polígono problemático: arredonda um por um, para não perder a camada toda
        log.warning("arredondamento falhou em lote; tratando polígono por polígono")
        return np.array([_arredondar_uma(g) for g in geom], dtype=object)


def recortar_e_simplificar(gdf: gpd.GeoDataFrame, tolerancia: float) -> gpd.GeoDataFrame:
    o, s, l, n = RETANGULOS[recorte_escolhido()]
    gdf = gdf.cx[o:l, s:n].copy()
    geom = shapely.make_valid(gdf.geometry.values)
    geom = shapely.simplify(geom, tolerancia, preserve_topology=True)
    geom = shapely.make_valid(geom)  # simplificar pode criar pequenos cruzamentos
    geom = arredondar(geom)
    gdf = gdf.set_geometry(gpd.GeoSeries(geom, index=gdf.index, crs=gdf.crs))
    gdf = gdf[~shapely.is_missing(gdf.geometry.values) & ~shapely.is_empty(gdf.geometry.values)]
    return gdf[gdf.geom_type.isin(["Polygon", "MultiPolygon", "GeometryCollection"])]


def area_ha(gdf: gpd.GeoDataFrame) -> pd.Series:
    return (gdf.to_crs(CRS_AREA).area / 1e4).round(1)


def sobreposicao_ha(car: gpd.GeoDataFrame, outra: gpd.GeoDataFrame) -> pd.Series:
    """Hectares de cada imóvel do CAR que caem dentro da outra camada."""
    if outra is None or outra.empty or car.empty:
        return pd.Series(0.0, index=car.index)
    a = car.to_crs(CRS_AREA)
    b = outra.to_crs(CRS_AREA)[["geometry"]]
    pares = gpd.sjoin(a[["geometry"]], b, predicate="intersects", how="inner")
    if pares.empty:
        return pd.Series(0.0, index=car.index)
    ga = a.geometry.loc[pares.index].values
    gb = b.geometry.loc[pares["index_right"]].values
    inter = shapely.area(shapely.intersection(shapely.make_valid(ga), shapely.make_valid(gb))) / 1e4
    soma = pd.Series(inter, index=pares.index).groupby(level=0).sum()
    # limita à área do imóvel (camadas sobrepostas entre si não contam duas vezes)
    return soma.reindex(car.index, fill_value=0.0).clip(upper=car["area_ha"]).round(1)


# Risco fundiário (0 a 40): vale a sobreposição mais grave, sem somar.
PESO_TERRA_PUBLICA = 40   # terra indígena, UC de domínio público, floresta pública tipo B
PESO_UC_VERIFICAR = 25    # monumento natural, refúgio de vida silvestre
PESO_UC_PERMITE = 15      # APA, ARIE, RPPN: imóvel privado é permitido, mas há regras a cumprir


def _relevante(ha: float, area: float) -> bool:
    """Ignora sobreposições pequenas de borda (< 1 ha ou < 1% do imóvel)."""
    return ha >= 1 and bool(area) and ha / area >= 0.01


def _nomes_dentro(car: gpd.GeoDataFrame, ucs: gpd.GeoDataFrame | None, ha: pd.Series) -> pd.Series:
    """Nomes das UCs (ex.: APAs) em que cada imóvel está, só para informação."""
    vazio = pd.Series("", index=car.index)
    if ucs is None or ucs.empty:
        return vazio
    pares = gpd.sjoin(car[["geometry"]], ucs[["nome", "geometry"]], predicate="intersects", how="inner")
    nomes = pares.groupby(level=0)["nome"].apply(lambda s: "; ".join(sorted(set(s))[:3]))
    nomes = nomes.reindex(car.index, fill_value="")
    relevante = pd.Series([_relevante(h, a) for h, a in zip(ha, car["area_ha"])], index=car.index)
    return nomes.where(relevante, "")


def cruzar_car(car, ti, uc, fp, emb=None) -> gpd.GeoDataFrame:
    car = car.copy()
    car["area_ha"] = area_ha(car)
    fp_nd = fp[fp["destinacao"] == "Não destinada"] if fp is not None else None
    if uc is not None and "regime" not in uc.columns:
        uc = uc.assign(regime=[regime_uc(c, n) for c, n in zip(uc["categoria"], uc["nome"])])
    uc_proibe = uc[uc["regime"] == REGIME_PROIBE] if uc is not None else None
    uc_verificar = uc[uc["regime"] == REGIME_VERIFICAR] if uc is not None else None
    uc_permite = uc[uc["regime"] == REGIME_PERMITE] if uc is not None else None

    car["ti_ha"] = sobreposicao_ha(car, ti)
    car["uc_ha"] = sobreposicao_ha(car, uc_proibe)
    car["fp_ha"] = sobreposicao_ha(car, fp_nd)
    uc_verif_ha = sobreposicao_ha(car, uc_verificar)
    uc_perm_ha = sobreposicao_ha(car, uc_permite)

    def descreve(r):
        partes = []
        for col, nome in (("ti_ha", "Terra indígena"), ("uc_ha", "Unidade de conservação de domínio público"),
                          ("fp_ha", "Floresta pública não destinada")):
            if _relevante(r[col], r["area_ha"]):
                partes.append(f"{nome}: {r[col]:,.0f} ha ({r[col] / r['area_ha']:.0%})".replace(",", "."))
        return "; ".join(partes) or "Nenhuma"

    car["sobreposicao"] = car.apply(descreve, axis=1)
    # embargo do Ibama: informação de fiscalização, não entra no risco fundiário
    emb_ha = sobreposicao_ha(car, emb)
    car["embargo_ibama"] = [
        f"{h:,.0f} ha ({h / a:.0%} do imóvel)".replace(",", ".") if _relevante(h, a) else ""
        for h, a in zip(emb_ha, car["area_ha"])]
    # informações que não contam como irregularidade
    car["dentro_de_uc"] = _nomes_dentro(car, uc_permite, uc_perm_ha)
    car["verificar"] = [
        f"Monumento natural ou refúgio de vida silvestre: {h:,.0f} ha (pode ser privado; verificar)".replace(",", ".")
        if _relevante(h, a) else "" for h, a in zip(uc_verif_ha, car["area_ha"])]
    tem_sob = car["sobreposicao"] != "Nenhuma"
    tem_verif = car["verificar"] != ""
    tem_permite = car["dentro_de_uc"] != ""
    # peso da sobreposição: vale a mais grave (não soma)
    base = pd.Series(0, index=car.index)
    base = base.mask(tem_permite, PESO_UC_PERMITE).mask(tem_verif, PESO_UC_VERIFICAR).mask(tem_sob, PESO_TERRA_PUBLICA)
    # Risco fundiário (prevenção). O fogo tem nota própria, no pipeline de incêndios,
    # atualizada a cada 30 minutos; os dois aparecem lado a lado no mapa.
    car["risco"] = base.astype(int)

    def motivo(b):
        partes = []
        if b == PESO_TERRA_PUBLICA:
            partes.append(f"terra pública ou protegida (+{b})")
        elif b == PESO_UC_VERIFICAR:
            partes.append(f"monumento natural ou refúgio de vida silvestre (+{b})")
        elif b == PESO_UC_PERMITE:
            partes.append(f"dentro de APA, ARIE ou RPPN (+{b})")
        return "; ".join(partes) or "Nenhuma sobreposição"

    car["motivo_risco"] = [motivo(b) for b in base]
    return car


# ---------- publicação ----------

def para_geojson(gdf: gpd.GeoDataFrame) -> dict:
    return json.loads(gdf.to_json(drop_id=True, ensure_ascii=False))


def publicar(arm, chave: str, gdf: gpd.GeoDataFrame, falhas: dict) -> None:
    """Grava a camada em GeoJSON (download e arrastar para o mapa) e em PMTiles (o que o mapa usa)."""
    from common.blocos import gerar_pmtiles

    arm.gravar_json(FONTES[chave]["saida"], para_geojson(gdf), "application/geo+json", cache_segundos=3600)
    try:
        zmin, zmax = FONTES[chave]["zoom"]
        dados = gerar_pmtiles(gdf, chave, zmin, zmax)
        arm.gravar(FONTES[chave]["saida"].replace(".geojson", ".pmtiles"), dados,
                   "application/vnd.pmtiles", cache_segundos=3600)
    except Exception as e:  # sem PMTiles o mapa ainda funciona com o GeoJSON, só mais pesado
        log.warning("%s: não consegui gerar o PMTiles (%s)", chave, e)
        falhas[f"{chave}_pmtiles"] = str(e)[:300]


def _caixa(g) -> list[float]:
    return [round(v, 5) for v in g.bounds]


def indice(camadas: dict) -> dict:
    """Arquivo leve para a busca e os números do painel, sem as geometrias completas."""
    out = {}  # o CAR tem índice próprio por estado (territorios/car/<UF>_indice.json)
    for chave in ("ti", "uc", "fp"):
        g = camadas.get(chave)
        if g is None or g.empty:
            continue
        com_nome = g[g["nome"] != ""]
        out[chave] = [[r.nome, *_caixa(r.geometry)] for r in com_nome.itertuples()]
    return out


def diagnostico() -> None:
    for chave in FONTES:
        gdf = carregar(chave)
        if gdf is None:
            continue
        print(f"\n=== {chave}: {len(gdf)} feições, CRS {gdf.crs} ===")
        print("Colunas:", ", ".join(c for c in gdf.columns if c != "geometry"))
        print(gdf.drop(columns="geometry").head(3).to_string())


def publicar_estados(arm, falhas: dict) -> None:
    """Limites dos estados (IBGE), para o mapa destacar o estado escolhido."""
    from territorios import limites_estados

    try:
        g = limites_estados.estados(limites_estados.baixar_malha(PASTA_BRUTOS / "ibge"))
        arm.gravar_json("territorios/estados.geojson", para_geojson(g), "application/geo+json", cache_segundos=86400)
    except Exception as e:
        log.warning("estados: não consegui os limites do IBGE (%s)", e)
        falhas["estados"] = str(e)[:300]


def publicar_municipios(arm, falhas: dict) -> None:
    """Limites e nomes dos municípios (IBGE), para o mapa e para os incêndios."""
    from territorios import limites_municipios

    try:
        limites_municipios.publicar(arm, falhas)
    except Exception as e:
        log.warning("municípios: não consegui publicar (%s)", e)
        falhas["municipios"] = str(e)[:300]


# Páginas do WFS lidas de cada vez (2.000 imóveis por página). O arquivo bruto do SICAR
# tem as coordenadas completas e muitas colunas: ler um estado grande inteiro de uma vez
# estoura a memória. Em lotes, cada parte é simplificada e cruzada antes de ler a próxima.
LOTE_PAGINAS_CAR = int(os.environ.get("CAR_LOTE_PAGINAS", "10"))


def _preparar_car(car: gpd.GeoDataFrame, camadas: dict) -> gpd.GeoDataFrame:
    car = recortar_e_simplificar(car, FONTES["car"]["simplificar"])
    return cruzar_car(car, camadas.get("ti"), camadas.get("uc"), camadas.get("fp"), camadas.get("emb"))


def preparar_car_em_lotes(uf: str, arquivos: list[Path], camadas: dict, lote: int | None = None) -> list:
    import gc

    lote = lote or LOTE_PAGINAS_CAR
    log.info("car %s: lendo %d arquivo(s), de %d em %d", uf, len(arquivos), lote, lote)
    partes = []
    for i in range(0, len(arquivos), lote):
        bruto = padronizar_car(_juntar(arquivos[i:i + lote]))
        partes.append(_preparar_car(bruto, camadas))
        del bruto
        gc.collect()
        log.info("car %s: %d de %d arquivo(s) processados", uf, min(i + lote, len(arquivos)), len(arquivos))
    return partes


def processar_car(arm, camadas: dict, falhas: dict, agora) -> dict:
    """Processa e publica o CAR estado por estado. Devolve o resumo dos estados desta execução."""
    from territorios import car_wfs

    try:
        grupos = fontes_car()
    except SystemExit:
        raise
    except Exception as e:
        log.error("car: falha ao obter os dados (%s)", e)
        falhas["car"] = str(e)[:300]
        return {}
    extra: dict[str, gpd.GeoDataFrame] = {}
    if "?" in grupos:  # arquivos baixados à mão: o estado sai de cada imóvel
        manuais = padronizar_car(_juntar(grupos.pop("?")))
        for uf, parte in manuais.groupby(_uf_dos_imoveis(manuais)):
            extra[uf] = parte
    ufs = sorted(set(grupos) | set(extra))
    if not ufs:
        log.warning("car: nenhum dado configurado (CAR_MUNICIPIOS / CAR_UFS) nem arquivo em %s", PASTA_BRUTOS / "car")
        return {}

    estados = arm.ler_json("territorios/car/estados.json") or {}
    cob_antiga = arm.ler_json("territorios/car/cobertura.geojson")
    coberturas = [gpd.GeoDataFrame.from_features(cob_antiga["features"], crs="EPSG:4326")] \
        if cob_antiga and cob_antiga.get("features") else []
    parcial = bool(car_wfs.ler_municipios())
    feitos: dict[str, dict] = {}
    for uf in ufs:
        try:
            partes = []
            if grupos.get(uf):
                partes += preparar_car_em_lotes(uf, grupos[uf], camadas)
            if uf in extra:
                partes.append(_preparar_car(extra[uf], camadas))
            car = gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry="geometry", crs="EPSG:4326")
            del partes
            car = car.drop_duplicates("codigo") if "codigo" in car else car
            publicado = publicar_car_uf(arm, uf, car, falhas)
        except Exception as e:
            log.exception("car %s: falha ao processar", uf)
            falhas[f"car_{uf}"] = str(e)[:300]
            continue
        sob = int((car["sobreposicao"] != "Nenhuma").sum())
        feitos[uf] = {
            "imoveis": len(car), "com_sobreposicao": sob,
            "municipios": int(_municipio_do_codigo(car["codigo"]).nunique()),
            "parcial": parcial,
            "caixa": [round(v, 4) for v in car.total_bounds],
            "blocos": publicado["blocos"],
            "busca": publicado["busca"],
            "atualizado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        coberturas = [c[c["uf"] != uf] for c in coberturas] + [cobertura_municipios(car, uf)]
        log.info("car %s: %d imóveis, %d com sobreposição", uf, len(car), sob)
    estados.update(feitos)
    arm.gravar_json("territorios/car/estados.json", estados, cache_segundos=300)
    if coberturas:
        cob = gpd.GeoDataFrame(pd.concat(coberturas, ignore_index=True), geometry="geometry", crs="EPSG:4326")
        arm.gravar_json("territorios/car/cobertura.geojson", para_geojson(cob), "application/geo+json", cache_segundos=3600)
    return feitos


def executar() -> dict:
    cfg = ler_config()
    arm = Armazenamento(cfg)
    agora = datetime.now(timezone.utc)
    camadas: dict[str, gpd.GeoDataFrame | None] = {}
    resumo = {}
    por_destinacao: dict[str, int] = {}
    falhas = {}

    def carregar_seguro(chave):
        # uma fonte fora do ar não derruba as outras; o arquivo publicado antes continua valendo
        try:
            return carregar(chave)
        except SystemExit:
            raise
        except Exception as e:
            log.error("%s: falha ao obter os dados (%s). Camada ignorada nesta execução.", chave, e)
            falhas[chave] = str(e)[:300]
            return None

    for chave in ("ti", "uc", "fp", "emb"):
        bruto = carregar_seguro(chave)
        if bruto is None:
            camadas[chave] = None
            continue
        try:
            gdf = recortar_e_simplificar(PADRONIZAR[chave](bruto), FONTES[chave]["simplificar"])
            gdf["area_ha"] = area_ha(gdf)
        except Exception as e:
            log.exception("%s: falha ao processar a camada", chave)
            falhas[chave] = f"processamento: {e}"[:300]
            camadas[chave] = None
            continue
        camadas[chave] = gdf
        publicar(arm, chave, gdf, falhas)
        resumo[chave] = len(gdf)
        if chave == "fp":
            por_destinacao = {k: int(v) for k, v in gdf["destinacao"].value_counts().items()}
        log.info("%s: %d feições publicadas", chave, len(gdf))

    publicar_estados(arm, falhas)
    publicar_municipios(arm, falhas)
    car_por_uf = processar_car(arm, camadas, falhas, agora)
    if car_por_uf:
        resumo["car"] = sum(v["imoveis"] for v in car_por_uf.values())
        resumo["car_com_sobreposicao"] = sum(v["com_sobreposicao"] for v in car_por_uf.values())

    arm.gravar_json("territorios/indice.json", indice(camadas), cache_segundos=3600)
    status = {
        "camada": "territorios",
        "atualizado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "recorte": descricao_recorte(),
        "feicoes": resumo,
        "falhas": falhas,
        "fp_por_destinacao": por_destinacao,
        "car_por_uf": {uf: v["imoveis"] for uf, v in car_por_uf.items()},
        "fontes": {k: v["orgao"] for k, v in FONTES.items()},
    }
    arm.gravar_json("territorios/status.json", status, cache_segundos=60)
    log.info("Publicado: %s", status)
    # refaz os incêndios com as camadas novas (contexto e fogo por imóvel)
    try:
        from incendios.main import executar as executar_incendios

        executar_incendios(arm)
    except Exception as e:
        log.warning("Não consegui atualizar os incêndios: %s", e)
    return status


if __name__ == "__main__":
    from common.rede import usar_certificados_do_sistema

    usar_certificados_do_sistema()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if "--diagnostico" in sys.argv:
        diagnostico()
    else:
        executar()
