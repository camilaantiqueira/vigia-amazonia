"""Incêndios: transforma focos de calor em incêndios, cada um com uma nota de gravidade.

Um foco de calor é um pixel quente visto por um satélite. Um mesmo fogo aparece em
pixels vizinhos e é visto de novo a cada satélite que passa, então contar focos
infla o número. Aqui os focos viram incêndios:

1. Grade de ~375 m (tamanho do pixel do VIIRS, o sensor mais detalhado). A extensão
   de um incêndio é o número de células da grade queimando, não o de focos.
   - VIIRS (NPP, NOAA-20, NOAA-21): marca a célula onde caiu (375 m).
   - MODIS e AVHRR (~1 km) e geoestacionários (GOES, MSG, ~2 km): servem para detectar
     cedo e confirmar que o fogo continua ativo. Só entram na extensão quando o incêndio
     ainda não foi visto pelo VIIRS, e aí contam como uma célula por pixel de 1 km.
2. Focos próximos (distância compatível com o tamanho do pixel de cada satélite) com
   até 24 h de diferença pertencem ao mesmo incêndio.

Gravidade (0 a 100), medida pelo fogo, nunca pelo tipo de terreno:
   ativo agora   visto há até 6 h: +35; entre 6 e 24 h: +15
   extensão      células queimando, escala que cresce rápido no começo: até +40
   crescimento   células novas nas últimas 6 h (fogo se espalhando): até +25
Incêndio que começou nas últimas 6 h recebe a etiqueta NOVO, seja qual for a nota.

O lugar (terra indígena, UC, floresta pública, CAR) entra como contexto, sem mudar
a nota. Incêndio grave sobre imóvel do CAR em terra pública, ou dentro de área embargada
pelo Ibama, vira prioridade máxima.

Entrada: fogo/focos_48h.geojson (pipeline fogo) e, se existirem, as camadas de
territorios/. Saída: incendios/incendios.geojson, incendios.pmtiles, por_imovel.json
e status.json.

Rodar: na pasta pipelines/, `python -m incendios.main` (o `python -m fogo.main` já
chama este passo no final).
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict
from datetime import datetime, timezone

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

log = logging.getLogger("incendios")

CRS_METROS = "EPSG:5880"  # Brasil Policônica
CELULA_M = 375.0
PIXEL_M = {"viirs": 375.0, "1km": 1000.0, "geo": 2000.0}
JANELA_LIGACAO_H = 24
HORA = 3600 * 1000  # em milissegundos

PESO_ATIVO_6H, PESO_ATIVO_24H = 35, 15
PESO_EXTENSAO, CELULAS_EXTENSAO_MAX = 40, 100      # 100 células ≈ 14 km²
PESO_CRESCIMENTO, CELULAS_CRESCIMENTO_MAX = 25, 20
GRAVIDADE_ALTA = 50
RISCO_TERRA_PUBLICA = 40  # risco fundiário de imóvel do CAR sobre terra pública

CHAVE_FOCOS = "fogo/focos_48h.geojson"
SAIDA = "incendios/incendios.geojson"


# ---------- funções puras ----------

def tipo_sensor(satelite: str) -> str:
    s = (satelite or "").upper()
    if "NPP" in s or "NOAA-20" in s or "NOAA-21" in s or "VIIRS" in s or "375" in s:
        return "viirs"
    if "GOES" in s or "MSG" in s or "METEOSAT" in s or "HIMAWARI" in s:
        return "geo"
    return "1km"


def _escala(n: int, maximo: int) -> float:
    """0 para 0; cresce rápido no começo e chega a 1 em `maximo`."""
    return min(1.0, math.log1p(n) / math.log1p(maximo)) if n > 0 else 0.0


def gravidade(horas_desde_ultima: float, celulas: int, celulas_novas_6h: int) -> int:
    ativo = PESO_ATIVO_6H if horas_desde_ultima <= 6 else PESO_ATIVO_24H if horas_desde_ultima <= 24 else 0
    ext = PESO_EXTENSAO * _escala(celulas, CELULAS_EXTENSAO_MAX)
    cresc = PESO_CRESCIMENTO * _escala(celulas_novas_6h, CELULAS_CRESCIMENTO_MAX)
    return int(round(ativo + ext + cresc))


class _Grupos:
    """Union-find: junta focos em incêndios."""

    def __init__(self, n):
        self.pai = list(range(n))

    def raiz(self, i):
        while self.pai[i] != i:
            self.pai[i] = self.pai[self.pai[i]]
            i = self.pai[i]
        return i

    def unir(self, a, b):
        ra, rb = self.raiz(a), self.raiz(b)
        if ra != rb:
            self.pai[max(ra, rb)] = min(ra, rb)


def agrupar(focos: pd.DataFrame) -> np.ndarray:
    """Recebe x, y (metros), t (ms), sensor; devolve o número do incêndio de cada foco.

    Dois focos se ligam se estão a menos de 0,75 × (pixel A + pixel B) e com no
    máximo 24 h de diferença. Usa uma grade de busca para não comparar todos com todos.
    """
    n = len(focos)
    if n == 0:
        return np.array([], dtype=int)
    x, y, t = focos["x"].to_numpy(), focos["y"].to_numpy(), focos["t"].to_numpy()
    raio = focos["sensor"].map(PIXEL_M).to_numpy() * 0.75
    passo = max(PIXEL_M.values()) * 1.5  # maior distância de ligação possível
    gx, gy = np.floor(x / passo).astype(int), np.floor(y / passo).astype(int)
    baldes = defaultdict(list)
    for i, chave in enumerate(zip(gx, gy)):
        baldes[chave].append(i)
    g = _Grupos(n)
    janela = JANELA_LIGACAO_H * HORA
    for (bx, by), membros in baldes.items():
        vizinhos = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in baldes.get((bx + dx, by + dy), ())]
        viz = np.array(vizinhos)
        for i in membros:
            cand = viz[viz > i]
            if not len(cand):
                continue
            d = np.hypot(x[cand] - x[i], y[cand] - y[i])
            ok = (d <= raio[cand] + raio[i]) & (np.abs(t[cand] - t[i]) <= janela)
            for j in cand[ok]:
                g.unir(i, int(j))
    raizes = np.array([g.raiz(i) for i in range(n)])
    _, rotulos = np.unique(raizes, return_inverse=True)
    return rotulos


def _celula(x, y, tamanho):
    return (int(math.floor(x / tamanho)), int(math.floor(y / tamanho)), int(tamanho))


def medir(focos: pd.DataFrame, agora_ms: int) -> pd.DataFrame:
    """Métricas e gravidade por incêndio. `focos` precisa da coluna `incendio`."""
    linhas = []
    for inc, g in focos.groupby("incendio"):
        viirs = g[g["sensor"] == "viirs"]
        base = viirs if len(viirs) else g  # extensão: VIIRS quando houver
        tamanho = CELULA_M if len(viirs) else PIXEL_M["1km"]
        primeira_por_celula = {}
        for xx, yy, tt in zip(base["x"], base["y"], base["t"]):
            c = _celula(xx, yy, tamanho)
            primeira_por_celula[c] = min(tt, primeira_por_celula.get(c, tt))
        celulas = len(primeira_por_celula)
        novas = sum(1 for tt in primeira_por_celula.values() if agora_ms - tt <= 6 * HORA)
        ultima, primeira = int(g["t"].max()), int(g["t"].min())
        horas = (agora_ms - ultima) / HORA
        linhas.append({
            "incendio": int(inc),
            "gravidade": gravidade(horas, celulas, novas),
            "novo": bool(agora_ms - primeira <= 6 * HORA),
            "celulas": celulas,
            "celulas_novas_6h": novas,
            "area_ha": round(celulas * (tamanho / 100) ** 2, 1),
            "focos": int(len(g)),
            "satelites": ", ".join(sorted(set(g["satelite"]))),
            "primeira_t": primeira,
            "ultima_t": ultima,
            "horas_desde_ultima": round(horas, 1),
            "duracao_h": round((ultima - primeira) / HORA, 1),
            "_celulas": list(primeira_por_celula),
        })
    return pd.DataFrame(linhas)


def _situacao(horas: float) -> str:
    if horas <= 6:
        return "Ativo agora (visto nas últimas 6 h)"
    if horas <= 24:
        return f"Visto há {horas:.0f} h"
    return f"Sem detecção há {horas:.0f} h (provavelmente apagado)"


def _fase(horas: float) -> str:
    """Para o mapa separar o que acontece agora do histórico."""
    return "ativo" if horas <= 6 else "recente" if horas <= 24 else "apagado"


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------- geometria e contexto ----------

def _desenhar(med: pd.DataFrame) -> gpd.GeoDataFrame:
    geoms = []
    for cels in med["_celulas"]:
        caixas = [shapely.box(cx * tam, cy * tam, (cx + 1) * tam, (cy + 1) * tam) for cx, cy, tam in cels]
        geoms.append(shapely.union_all(caixas))
    gdf = gpd.GeoDataFrame(med.drop(columns="_celulas"), geometry=geoms, crs=CRS_METROS)
    return gdf


def _nomes(inc: gpd.GeoDataFrame, camada: gpd.GeoDataFrame | None, campo="nome", limite=3) -> pd.Series:
    vazio = pd.Series("", index=inc.index)
    if camada is None or camada.empty:
        return vazio
    pares = gpd.sjoin(inc[["geometry"]], camada[[campo, "geometry"]].to_crs(inc.crs), predicate="intersects", how="inner")
    if pares.empty:
        return vazio
    return pares.groupby(level=0)[campo].apply(lambda s: "; ".join(sorted(set(map(str, s)))[:limite])).reindex(inc.index, fill_value="")


def cobertura_car(car: gpd.GeoDataFrame | None, crs) -> object | None:
    """Área aproximada onde o CAR foi baixado: um contorno por município, a partir dos
    próprios imóveis (o código do CAR traz o município: PA-1507300-...)."""
    if car is None or car.empty:
        return None
    c = car.to_crs(crs)
    mun = c["codigo"].astype(str).str.split("-").str[1].fillna("")
    contornos = [shapely.concave_hull(shapely.union_all(g.geometry.values), ratio=0.3) for _, g in c.groupby(mun)]
    return shapely.union_all(contornos).buffer(2000)


def contexto(inc: gpd.GeoDataFrame, ti=None, uc=None, fp=None, car=None, emb=None) -> gpd.GeoDataFrame:
    """Onde cada incêndio está. Só informação: não muda a gravidade."""
    inc = inc.copy()
    inc["terra_indigena"] = _nomes(inc, ti)
    uc_pub = uc[uc["regime"] == "Proíbe imóvel privado"] if uc is not None and "regime" in uc else uc
    uc_out = uc[uc["regime"] != "Proíbe imóvel privado"] if uc is not None and "regime" in uc else None
    inc["uc_dominio_publico"] = _nomes(inc, uc_pub)
    inc["uc_outras"] = _nomes(inc, uc_out)
    fp_b = fp[fp["destinacao"] == "Não destinada"] if fp is not None and "destinacao" in fp else None
    inc["floresta_nao_destinada"] = _nomes(inc, fp_b).map(lambda s: "Sim" if s else "")
    # área embargada não pode ser usada: fogo ali é descumprimento do embargo
    inc["area_embargada"] = _nomes(inc, emb, campo="termo") if emb is not None and "termo" in emb else ""

    por_imovel: dict[str, list] = {}
    area_car = cobertura_car(car, inc.crs)
    inc["car_carregado"] = inc.geometry.intersects(area_car) if area_car is not None else False
    inc["imoveis_car"] = 0
    inc["imoveis_car_terra_publica"] = 0
    if car is not None and not car.empty:
        pares = gpd.sjoin(inc[["geometry", "gravidade", "incendio"]], car[["codigo", "risco", "geometry"]].to_crs(inc.crs),
                          predicate="intersects", how="inner")
        if not pares.empty:
            inc["imoveis_car"] = pares.groupby(level=0).size().reindex(inc.index, fill_value=0)
            tp = pares[pares["risco"] >= RISCO_TERRA_PUBLICA]
            inc["imoveis_car_terra_publica"] = tp.groupby(level=0).size().reindex(inc.index, fill_value=0)
            for r in pares.itertuples():
                atual = por_imovel.get(r.codigo)
                if atual is None or r.gravidade > atual[0]:
                    por_imovel[r.codigo] = [int(r.gravidade), int(r.incendio)]

    def onde(r):
        partes = []
        if r.terra_indigena:
            partes.append(f"Terra indígena: {r.terra_indigena}")
        if r.uc_dominio_publico:
            partes.append(f"UC de domínio público: {r.uc_dominio_publico}")
        if r.area_embargada:
            partes.append(f"Área embargada pelo Ibama (termo {r.area_embargada})")
        if r.floresta_nao_destinada:
            partes.append("Floresta pública não destinada")
        if r.imoveis_car:
            extra = f", {r.imoveis_car_terra_publica} em terra pública" if r.imoveis_car_terra_publica else ""
            partes.append(f"{r.imoveis_car} imóvel(is) do CAR{extra}")
        if r.uc_outras:
            partes.append(f"Dentro de: {r.uc_outras}")
        if not r.car_carregado:
            # não dá para dizer que não há imóvel aqui: o CAR desta região não foi baixado
            partes.append("CAR não carregado nesta região")
        elif not r.imoveis_car:
            partes.append("Nenhum imóvel do CAR")
        if not (r.terra_indigena or r.uc_dominio_publico or r.floresta_nao_destinada or r.uc_outras or r.area_embargada):
            partes.insert(0, "Fora de terra indígena, UC e floresta pública não destinada")
        return "; ".join(partes)

    inc["onde"] = inc.apply(onde, axis=1)
    # grave E (sobre imóvel do CAR em terra pública OU dentro de área embargada)
    inc["prioridade_maxima"] = (inc["gravidade"] >= GRAVIDADE_ALTA) & (
        (inc["imoveis_car_terra_publica"] > 0) | (inc["area_embargada"] != ""))
    inc.attrs["por_imovel"] = por_imovel
    return inc


# ---------- execução ----------

def focos_para_tabela(gj: dict) -> pd.DataFrame:
    linhas = []
    for f in gj.get("features", []):
        g, p = f.get("geometry") or {}, f.get("properties") or {}
        if g.get("type") != "Point" or not p.get("t"):
            continue
        lon, lat = g["coordinates"][:2]
        sat = str(p.get("satelite", ""))
        linhas.append({"lon": lon, "lat": lat, "t": int(p["t"]), "satelite": sat, "sensor": tipo_sensor(sat)})
    df = pd.DataFrame(linhas, columns=["lon", "lat", "t", "satelite", "sensor"])
    if len(df):
        x, y = Transformer.from_crs("EPSG:4326", CRS_METROS, always_xy=True).transform(df["lon"].to_numpy(), df["lat"].to_numpy())
        df["x"], df["y"] = x, y
    return df


def _ler_camada(arm, chave):
    gj = arm.ler_json(chave)
    if not gj or not gj.get("features"):
        return None
    return gpd.GeoDataFrame.from_features(gj["features"], crs="EPSG:4326")


def calcular(focos_gj: dict, agora: datetime, camadas: dict | None = None) -> tuple[gpd.GeoDataFrame, dict]:
    camadas = camadas or {}
    df = focos_para_tabela(focos_gj)
    if df.empty:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326"), {}
    df["incendio"] = agrupar(df)
    med = medir(df, int(agora.timestamp() * 1000))
    inc = _desenhar(med)
    inc = contexto(inc, camadas.get("ti"), camadas.get("uc"), camadas.get("fp"), camadas.get("car"), camadas.get("emb"))
    por_imovel = inc.attrs.get("por_imovel", {})
    inc["estado"] = inc["horas_desde_ultima"].map(_situacao)
    inc["fase"] = inc["horas_desde_ultima"].map(_fase)
    inc["primeira_deteccao"] = inc["primeira_t"].map(_iso)
    inc["ultima_deteccao"] = inc["ultima_t"].map(_iso)
    inc["tipo"] = "Incêndio"
    inc = inc.sort_values("gravidade", ascending=False).reset_index(drop=True)
    inc["id"] = [f"I{i + 1}" for i in range(len(inc))]
    ids = dict(zip(inc["incendio"], inc["id"]))
    por_imovel = {cod: [grav, ids.get(n, "")] for cod, (grav, n) in por_imovel.items()}
    colunas = ["tipo", "id", "gravidade", "novo", "prioridade_maxima", "fase", "estado", "onde", "area_ha", "celulas",
               "celulas_novas_6h", "focos", "satelites", "primeira_deteccao", "ultima_deteccao", "duracao_h",
               "terra_indigena", "uc_dominio_publico", "floresta_nao_destinada", "area_embargada", "imoveis_car",
               "imoveis_car_terra_publica", "geometry"]
    inc = inc[colunas].to_crs("EPSG:4326")
    return inc, por_imovel


def executar(arm=None, agora: datetime | None = None) -> dict:
    import json

    from common.armazenamento import Armazenamento
    from common.blocos import gerar_pmtiles
    from common.config import ler_config

    arm = arm or Armazenamento(ler_config())
    agora = agora or datetime.now(timezone.utc)
    focos = arm.ler_json(CHAVE_FOCOS) or {"features": []}
    camadas = {k: _ler_camada(arm, f"territorios/{arq}.geojson")
               for k, arq in (("ti", "ti"), ("uc", "uc"), ("fp", "florestas_publicas"), ("car", "car"), ("emb", "embargos"))}
    inc, por_imovel = calcular(focos, agora, camadas)

    gj = json.loads(inc.to_json(drop_id=True, ensure_ascii=False)) if len(inc) else {"type": "FeatureCollection", "features": []}
    arm.gravar_json(SAIDA, gj, "application/geo+json", cache_segundos=300)
    falhas = {}
    if len(inc):
        try:
            arm.gravar(SAIDA.replace(".geojson", ".pmtiles"), gerar_pmtiles(inc, "inc", 3, 13),
                       "application/vnd.pmtiles", cache_segundos=300)
        except Exception as e:
            log.warning("incêndios: não consegui gerar o PMTiles (%s)", e)
            falhas["pmtiles"] = str(e)[:300]
    arm.gravar_json("incendios/por_imovel.json", por_imovel, cache_segundos=300)
    status = {
        "camada": "incendios",
        "atualizado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "incendios": int(len(inc)),
        "ativos_6h": int((inc["estado"].str.startswith("Ativo")).sum()) if len(inc) else 0,
        "novos_6h": int(inc["novo"].sum()) if len(inc) else 0,
        "graves": int((inc["gravidade"] >= GRAVIDADE_ALTA).sum()) if len(inc) else 0,
        "prioridade_maxima": int(inc["prioridade_maxima"].sum()) if len(inc) else 0,
        "camadas_de_contexto": [k for k, v in camadas.items() if v is not None],
        "falhas": falhas,
    }
    arm.gravar_json("incendios/status.json", status, cache_segundos=60)
    log.info("Incêndios: %s", status)
    return status


if __name__ == "__main__":
    from common.rede import usar_certificados_do_sistema

    usar_certificados_do_sistema()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    executar()
