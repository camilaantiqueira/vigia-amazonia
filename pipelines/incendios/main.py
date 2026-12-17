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
   até 24 h de diferença pertencem ao mesmo incêndio; no mesmo quadradinho de 375 m,
   até 48 h (o fogo pode ter seguido queimando sob nuvens, sem ser visto).

Gravidade (0 a 100), medida pelo fogo, nunca pelo tipo de terreno:
   ativo agora   visto há até 6 h: +35; depois cai aos poucos (15 em 24 h, 0 em 48 h)
   extensão      células queimando, escala que cresce rápido no começo: até +40
   crescimento   células novas nas últimas 6 h (fogo se espalhando): até +25
Incêndio que começou nas últimas 6 h recebe a etiqueta NOVO, seja qual for a nota.

Para o card explicar por que um fogo "sumiu":
   area_estimada      sem nenhuma detecção do VIIRS, a área vem de pixels de 1 km e
                      tende a ficar maior que a real.
   passagens_viirs    quantas passagens do VIIRS cobriram o lugar depois da última
                      detecção. Passagem = focos do mesmo satélite VIIRS no arquivo,
                      seguidos, sem pausa de mais de 20 min. Se algum foco dela caiu a
                      até 500 km do incêndio, considera que a faixa do satélite (~3.000 km
                      de largura) cobriu o lugar. É uma estimativa: sem passagem, o fogo
                      pode continuar queimando sem ser visto; com passagem e sem
                      detecção, pode ter apagado ou estar sob nuvens ou fumaça.

O lugar (terra indígena, UC, floresta pública, CAR) entra como contexto, sem mudar
a nota. Prioridade máxima = incêndio grave dentro de terra pública protegida (terra
indígena, UC de domínio público, floresta pública não destinada ou de propriedade não
identificada, assentamento ambiental do Incra: PDS, PAE, PAF) ou de área embargada pelo Ibama. Não depende do CAR: vale também onde o
CAR não foi baixado. APA e outras UCs que permitem imóvel privado ficam de fora.

Entrada: fogo/focos_48h.geojson (pipeline fogo) e, se existirem, as camadas de
territorios/. Saída: incendios/incendios.geojson, incendios.pmtiles, por_imovel.json
e status.json. Com fogo/historico_7d.json (uma semana de focos), também
incendios/terras_protegidas.json: quantos incêndios tiveram focos em terra indígena,
UC de domínio público e floresta pública não destinada nas últimas 48 h, 3 e 7 dias.

Rodar: na pasta pipelines/, `python -m incendios.main` (o `python -m fogo.main` já
chama este passo no final).
"""
from __future__ import annotations

import logging
import math
import unicodedata
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

log = logging.getLogger("incendios")

CRS_METROS = "EPSG:5880"  # Brasil Policônica
CELULA_M = 375.0
PIXEL_M = {"viirs": 375.0, "1km": 1000.0, "geo": 2000.0}
JANELA_LIGACAO_H = 24        # fogo se espalhando: focos perto, com até 24 h entre eles
JANELA_MESMO_LUGAR_H = 48    # mesmo quadradinho de 375 m: até 48 h (fogo que seguiu sob nuvens)
HORA = 3600 * 1000  # em milissegundos

PESO_ATIVO_6H, PESO_ATIVO_24H = 35, 15
PESO_EXTENSAO, CELULAS_EXTENSAO_MAX = 40, 100      # 100 células ≈ 14 km²
PESO_CRESCIMENTO, CELULAS_CRESCIMENTO_MAX = 25, 20
GRAVIDADE_ALTA = 50
RISCO_TERRA_PUBLICA = 40  # risco fundiário de imóvel do CAR sobre terra pública
# assentamentos ambientais do Incra: terra pública com floresta, uso coletivo de baixo impacto
# (PDS = desenvolvimento sustentável, PAE = agroextrativista, PAF = florestal). Os convencionais
# (lotes para agricultura, onde a queima de roça é comum) ficam de fora da prioridade.
ASSENTAMENTO_AMBIENTAL = re.compile(
    r"^\s*(?:PDS|PAE|PAEX|PAF)\b|DESENVOLVIMENTO SUSTENTAVEL|AGROEXTRATIVISTA|ASSENTAMENTO FLORESTAL")
PAUSA_PASSAGEM_MIN = 20      # focos do mesmo VIIRS com pausa maior que isso: outra passagem
RAIO_PASSAGEM_M = 500_000    # foco da passagem a até 500 km: a faixa cobriu o incêndio
MARGEM_PASSAGEM_MIN = 15     # a passagem que fez a última detecção não conta

CHAVE_FOCOS = "fogo/focos_48h.geojson"
SAIDA = "incendios/incendios.geojson"
CHAVE_HISTORICO = "fogo/historico_7d.json"
SAIDA_PROTEGIDAS = "incendios/terras_protegidas.json"
JANELAS_PROTEGIDAS = {"48h": 48, "3d": 72, "7d": 168}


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


def pontos_ativo(horas: float) -> float:
    """Pontos por estar ativo, caindo aos poucos (sem degrau na marca das 6 h):
    até 6 h: 35; de 6 a 24 h: de 35 a 15; de 24 a 48 h: de 15 a 0."""
    if horas <= 6:
        return PESO_ATIVO_6H
    if horas <= 24:
        return PESO_ATIVO_6H - (PESO_ATIVO_6H - PESO_ATIVO_24H) * (horas - 6) / 18
    return max(0.0, PESO_ATIVO_24H * (1 - (horas - 24) / 24))


def gravidade(horas_desde_ultima: float, celulas: int, celulas_novas_6h: int) -> int:
    ativo = pontos_ativo(horas_desde_ultima)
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

    Dois focos se ligam (são do mesmo incêndio) se:
      - estão a menos de 0,75 × (pixel A + pixel B) e com até 24 h de diferença
        (fogo se espalhando), ou
      - caem no mesmo quadradinho de 375 m, com até 48 h de diferença. Satélite não vê
        fogo através de nuvem espessa: sem esta regra, um fogo que continuou queimando
        sob um dia inteiro de nuvens apareceria como dois incêndios.
    Usa uma grade de busca para não comparar todos com todos.
    """
    n = len(focos)
    if n == 0:
        return np.array([], dtype=int)
    x, y, t = focos["x"].to_numpy(), focos["y"].to_numpy(), focos["t"].to_numpy()
    raio = focos["sensor"].map(PIXEL_M).to_numpy() * 0.75
    cx, cy = np.floor(x / CELULA_M).astype(np.int64), np.floor(y / CELULA_M).astype(np.int64)
    passo = max(PIXEL_M.values()) * 1.5  # maior distância de ligação possível
    gx, gy = np.floor(x / passo).astype(int), np.floor(y / passo).astype(int)
    baldes = defaultdict(list)
    for i, chave in enumerate(zip(gx, gy)):
        baldes[chave].append(i)
    g = _Grupos(n)
    janela, janela_lugar = JANELA_LIGACAO_H * HORA, JANELA_MESMO_LUGAR_H * HORA
    for (bx, by), membros in baldes.items():
        vizinhos = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in baldes.get((bx + dx, by + dy), ())]
        viz = np.array(vizinhos)
        for i in membros:
            cand = viz[viz > i]
            if not len(cand):
                continue
            d = np.hypot(x[cand] - x[i], y[cand] - y[i])
            dt = np.abs(t[cand] - t[i])
            espalhando = (d <= raio[cand] + raio[i]) & (dt <= janela)
            mesmo_lugar = (cx[cand] == cx[i]) & (cy[cand] == cy[i]) & (dt <= janela_lugar)
            ok = espalhando | mesmo_lugar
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
            "area_estimada": not len(viirs),
            "focos": int(len(g)),
            "satelites": ", ".join(sorted(set(g["satelite"]))),
            "primeira_t": primeira,
            "ultima_t": ultima,
            "horas_desde_ultima": round(horas, 1),
            "duracao_h": round((ultima - primeira) / HORA, 1),
            "_celulas": list(primeira_por_celula),
            "_cx": float(g["x"].mean()),
            "_cy": float(g["y"].mean()),
        })
    return pd.DataFrame(linhas)


def passagens_viirs(focos: pd.DataFrame) -> list[tuple[int, np.ndarray]]:
    """Agrupa os focos do VIIRS em passagens: (instante, coordenadas x/y dos focos)."""
    v = focos[focos["sensor"] == "viirs"]
    saida = []
    for _, g in v.groupby("satelite"):
        g = g.sort_values("t")
        t = g["t"].to_numpy()
        quebra = np.flatnonzero(np.diff(t) > PAUSA_PASSAGEM_MIN * 60 * 1000) + 1
        for idx in np.split(np.arange(len(g)), quebra):
            if len(idx):
                saida.append((int(np.median(t[idx])), g[["x", "y"]].to_numpy()[idx]))
    return sorted(saida, key=lambda p: p[0])


def _perto(centros: np.ndarray, pontos: np.ndarray, raio: float) -> np.ndarray:
    """True para cada centro com algum ponto a até `raio` metros. Os pontos são
    reduzidos a uma grade de 50 km (precisão de sobra para um raio de 500 km)."""
    grade = 50_000.0
    pontos = np.unique(np.floor(pontos / grade), axis=0) * grade + grade / 2
    raio += grade  # compensa o arredondamento da grade
    perto = np.zeros(len(centros), dtype=bool)
    for i in range(0, len(centros), 2000):
        c = centros[i:i + 2000]
        d2 = ((c[:, None, :] - pontos[None, :, :]) ** 2).sum(axis=2)
        perto[i:i + 2000] = (d2 <= raio * raio).any(axis=1)
    return perto


def passou_depois(med: pd.DataFrame, passagens: list, agora_ms: int) -> pd.DataFrame:
    """Para cada incêndio: passagens do VIIRS sobre o lugar depois da última detecção."""
    n = len(med)
    contagem = np.zeros(n, dtype=int)
    ultima = np.full(n, np.nan)
    if n:
        centros = med[["_cx", "_cy"]].to_numpy()
        limite = med["ultima_t"].to_numpy() + MARGEM_PASSAGEM_MIN * 60 * 1000
        for t, xy in passagens:
            depois = np.flatnonzero(t > limite)
            if not len(depois):
                continue
            cobriu = depois[_perto(centros[depois], xy, RAIO_PASSAGEM_M)]
            contagem[cobriu] += 1
            ultima[cobriu] = np.fmax(ultima[cobriu], t)
    med = med.copy()
    med["passagens_viirs"] = contagem
    med["ultima_passagem_viirs_h"] = np.round((agora_ms - ultima) / HORA, 1)
    return med


def _situacao(horas: float) -> str:
    if horas <= 6:
        return "Ativo agora (visto nas últimas 6 h)"
    if horas <= 24:
        return f"Visto há {horas:.0f} h"
    return f"Não detectado há {horas:.0f} h"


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


def contexto(inc: gpd.GeoDataFrame, ti=None, uc=None, fp=None, car=None, emb=None,
             cobertura: gpd.GeoDataFrame | None = None) -> gpd.GeoDataFrame:
    """Onde cada incêndio está. Só informação: não muda a gravidade."""
    inc = inc.copy()
    inc["terra_indigena"] = _nomes(inc, ti)
    uc_pub = uc[uc["regime"] == "Proíbe imóvel privado"] if uc is not None and "regime" in uc else uc
    uc_out = uc[uc["regime"] != "Proíbe imóvel privado"] if uc is not None and "regime" in uc else None
    inc["uc_dominio_publico"] = _nomes(inc, uc_pub)
    inc["uc_outras"] = _nomes(inc, uc_out)
    fp_b = fp[fp["destinacao"] == "Não destinada"] if fp is not None and "destinacao" in fp else None
    inc["floresta_nao_destinada"] = _nomes(inc, fp_b).map(lambda s: "Sim" if s else "")
    fp_c = fp[fp["destinacao"] == "Propriedade não identificada"] if fp is not None and "destinacao" in fp else None
    inc["floresta_propriedade_nao_identificada"] = _nomes(inc, fp_c).map(lambda s: "Sim" if s else "")
    fp_amb = None
    if fp is not None and "destinacao" in fp and "nome" in fp:
        nomes = fp["nome"].fillna("").astype(str).map(
            lambda t: unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().upper())
        fp_amb = fp[(fp["destinacao"] == "Destinada") & nomes.str.contains(ASSENTAMENTO_AMBIENTAL)]
    inc["assentamento_ambiental"] = _nomes(inc, fp_amb)
    # floresta pública já destinada (assentamento convencional, concessão etc.): não é prioridade,
    # mas a terra é conhecida, e o texto "Onde" não pode dizer que ela não foi verificada
    fp_a = None
    if fp is not None and "destinacao" in fp:
        fp_a = fp[fp["destinacao"] == "Destinada"]
        if fp_amb is not None:
            fp_a = fp_a.drop(index=fp_amb.index, errors="ignore")
    inc["floresta_destinada"] = _nomes(inc, fp_a)
    # área embargada não pode ser usada: fogo ali é descumprimento do embargo
    inc["area_embargada"] = _nomes(inc, emb, campo="termo") if emb is not None and "termo" in emb else ""

    por_imovel: dict[str, list] = {}
    # onde o CAR foi baixado: o contorno pronto (territorios/car/cobertura.geojson) ou, sem ele,
    # calculado a partir dos imóveis recebidos
    if cobertura is not None and not cobertura.empty:
        area_car = shapely.union_all(cobertura.to_crs(inc.crs).geometry.values)
    else:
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
        if r.floresta_propriedade_nao_identificada:
            partes.append("Floresta pública de propriedade não identificada")
        if r.assentamento_ambiental:
            partes.append(f"Assentamento ambiental do Incra: {r.assentamento_ambiental}")
        if r.floresta_destinada:
            partes.append(f"Floresta pública destinada: {r.floresta_destinada}")
        if r.imoveis_car:
            extra = f", {r.imoveis_car_terra_publica} em terra pública" if r.imoveis_car_terra_publica else ""
            partes.append(f"{r.imoveis_car} imóvel(is) do CAR{extra}")
        if r.uc_outras:
            partes.append(f"Dentro de: {r.uc_outras}")
        protegida = (r.terra_indigena or r.uc_dominio_publico or r.floresta_nao_destinada
                     or r.floresta_propriedade_nao_identificada or r.assentamento_ambiental or r.floresta_destinada
                     or r.uc_outras or r.area_embargada)
        if not protegida and not r.imoveis_car:
            # o mapa não sabe de quem é a terra: dizer isso, sem adivinhar
            partes.insert(0, "Situação da terra não verificada")
        if not (r.car_carregado or r.imoveis_car):  # se o fogo toca um imóvel, o CAR dali está carregado
            # não dá para dizer que não há imóvel aqui: o CAR desta região não foi baixado
            partes.append("CAR não carregado nesta região")
        return "; ".join(partes)

    inc["onde"] = inc.apply(onde, axis=1)
    # grave E dentro de terra pública protegida ou de área embargada (não depende do CAR)
    terra_publica = ((inc["terra_indigena"] != "") | (inc["uc_dominio_publico"] != "")
                     | (inc["floresta_nao_destinada"] != "") | (inc["floresta_propriedade_nao_identificada"] != "")
                     | (inc["assentamento_ambiental"] != ""))
    inc["prioridade_maxima"] = (inc["gravidade"] >= GRAVIDADE_ALTA) & (terra_publica | (inc["area_embargada"] != ""))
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


def mascara_dos_focos(focos_gj: dict, passo: float = 0.05):
    """Quadradinhos de ~5 km em volta dos focos: só o CAR dessa área precisa ser lido."""
    celulas = set()
    for f in focos_gj.get("features", []):
        g = f.get("geometry") or {}
        if g.get("type") == "Point":
            x, y = g["coordinates"][:2]
            celulas.add((math.floor(x / passo), math.floor(y / passo)))
    if not celulas:
        return None
    return shapely.union_all([shapely.box(cx * passo, cy * passo, (cx + 1) * passo, (cy + 1) * passo) for cx, cy in celulas])


def _ler_gpkg(arm, chave: str, mascara) -> gpd.GeoDataFrame | None:
    import tempfile
    from pathlib import Path

    import pyogrio

    dados = arm.ler(chave)
    if not dados:
        return None
    with tempfile.TemporaryDirectory() as pasta:
        arq = Path(pasta) / "car.gpkg"
        arq.write_bytes(dados)
        g = pyogrio.read_dataframe(arq, layer="car", columns=["codigo", "risco"], mask=mascara)
    return g.to_crs("EPSG:4326") if len(g) else None


def ler_car_dos_estados(arm, mascara) -> gpd.GeoDataFrame | None:
    """Lê, de cada estado publicado, só os imóveis do CAR que tocam a área com fogo.

    Estados publicados em blocos (~28 km): só os blocos que a área com fogo toca são
    baixados. Estados antigos, com um arquivo só (<UF>.gpkg), continuam funcionando."""
    from common import car_blocos

    from concurrent.futures import ThreadPoolExecutor

    estados = arm.ler_json("territorios/car/estados.json") or {}
    perto = car_blocos.blocos_que_tocam(mascara)
    chaves = []
    for uf in sorted(estados):
        info = estados[uf] or {}
        if "blocos" in info:
            chaves += [car_blocos.chave_bloco(uf, n) for n in sorted(perto & set(info["blocos"]))]
        else:
            chaves.append(f"territorios/car/{uf}.gpkg")
    # vários blocos ao mesmo tempo: o tempo é quase todo de espera pela rede
    with ThreadPoolExecutor(max_workers=8) as ex:
        partes = [g for g in ex.map(lambda c: _ler_gpkg(arm, c, mascara), chaves) if g is not None]
    log.info("car: %d arquivo(s) lido(s) perto do fogo", len(chaves))
    return car_blocos.juntar(partes)


def _ler_camada(arm, chave):
    gj = arm.ler_json(chave)
    if not gj or not gj.get("features"):
        return None
    return gpd.GeoDataFrame.from_features(gj["features"], crs="EPSG:4326")


def municipio_de(inc: gpd.GeoDataFrame, mun: gpd.GeoDataFrame | None) -> pd.Series:
    """Município de cada incêndio ("Nome (UF)"), pelo ponto central do desenho."""
    vazio = pd.Series("", index=inc.index)
    if mun is None or mun.empty or inc.empty:
        return vazio
    pts = gpd.GeoDataFrame(geometry=inc.geometry.representative_point(), index=inc.index, crs=inc.crs)
    j = gpd.sjoin(pts, mun[["nome", "uf", "geometry"]].to_crs(inc.crs), predicate="within", how="left")
    j = j[~j.index.duplicated()]
    nome = (j["nome"].fillna("") + " (" + j["uf"].fillna("") + ")").where(j["nome"].notna(), "")
    return nome.reindex(inc.index, fill_value="")


def calcular(focos_gj: dict, agora: datetime, camadas: dict | None = None) -> tuple[gpd.GeoDataFrame, dict]:
    camadas = camadas or {}
    df = focos_para_tabela(focos_gj)
    if df.empty:
        return gpd.GeoDataFrame(columns=["geometry"], geometry="geometry", crs="EPSG:4326"), {}
    df["incendio"] = agrupar(df)
    agora_ms = int(agora.timestamp() * 1000)
    med = medir(df, agora_ms)
    med = passou_depois(med, passagens_viirs(df), agora_ms).drop(columns=["_cx", "_cy"])
    inc = _desenhar(med)
    inc = contexto(inc, camadas.get("ti"), camadas.get("uc"), camadas.get("fp"), camadas.get("car"), camadas.get("emb"),
                   camadas.get("car_cobertura"))
    por_imovel = inc.attrs.get("por_imovel", {})
    inc["municipio"] = municipio_de(inc, camadas.get("mun"))
    inc["estado"] = inc["horas_desde_ultima"].map(_situacao)
    inc["fase"] = inc["horas_desde_ultima"].map(_fase)
    inc["primeira_deteccao"] = inc["primeira_t"].map(_iso)
    inc["ultima_deteccao"] = inc["ultima_t"].map(_iso)
    inc["tipo"] = "Incêndio"
    inc = inc.sort_values("gravidade", ascending=False).reset_index(drop=True)
    inc["id"] = [f"I{i + 1}" for i in range(len(inc))]
    ids = dict(zip(inc["incendio"], inc["id"]))
    por_imovel = {cod: [grav, ids.get(n, "")] for cod, (grav, n) in por_imovel.items()}
    colunas = ["tipo", "id", "gravidade", "novo", "prioridade_maxima", "fase", "estado", "municipio", "onde", "area_ha", "area_estimada", "celulas",
               "celulas_novas_6h", "focos", "satelites", "primeira_deteccao", "ultima_deteccao", "horas_desde_ultima", "duracao_h",
               "passagens_viirs", "ultima_passagem_viirs_h",
               "terra_indigena", "uc_dominio_publico", "floresta_nao_destinada",
               "floresta_propriedade_nao_identificada", "assentamento_ambiental", "floresta_destinada", "uc_outras", "area_embargada", "car_carregado", "imoveis_car",
               "imoveis_car_terra_publica", "geometry"]
    inc = inc[colunas].to_crs("EPSG:4326")
    return inc, por_imovel


def categorias(inc: gpd.GeoDataFrame) -> pd.DataFrame:
    """Onde está cada incêndio, numa categoria só (a primeira que se aplica):
      prot    terra pública protegida: terra indígena, UC de domínio público ou floresta
              pública não destinada (as áreas onde o PL 4450/2021 proibiria o CAR)
      car     imóvel privado do CAR, fora dessas áreas
      outras  outra terra identificada: floresta pública destinada ou sem dono identificado,
              assentamento ambiental, UC que permite imóvel privado (APA etc.), área embargada
      sem     nada identificado (ou o CAR da região não foi carregado)
    As colunas ti, uc e fp detalham as protegidas (um incêndio pode estar em mais de uma)."""
    vazio = lambda c: (inc[c].astype(str) != "") if c in inc else pd.Series(False, index=inc.index)  # noqa: E731
    d = pd.DataFrame({"ti": vazio("terra_indigena"), "uc": vazio("uc_dominio_publico"), "fp": vazio("floresta_nao_destinada")},
                     index=inc.index)
    prot = d["ti"] | d["uc"] | d["fp"]
    car = (inc["imoveis_car"] > 0) if "imoveis_car" in inc else pd.Series(False, index=inc.index)
    outras = (vazio("floresta_destinada") | vazio("uc_outras") | vazio("assentamento_ambiental")
              | vazio("floresta_propriedade_nao_identificada") | vazio("area_embargada"))
    d["cat"] = np.select([prot, car, outras], ["prot", "car", "outras"], default="sem")
    return d


def _resumo(d: pd.DataFrame, completo: bool) -> dict:
    cat = d["cat"].value_counts() if len(d) else pd.Series(dtype=int)
    r = {"todos": int(len(d)), **{k: int(cat.get(k, 0)) for k in ("prot", "car", "outras", "sem")},
         **{k: int(d[k].sum()) if len(d) else 0 for k in ("ti", "uc", "fp")}, "completo": completo}
    r["total"] = r["prot"]  # nome antigo: incêndios em terras protegidas
    return r


def contar_onde(historico: dict, agora: datetime, camadas: dict | None = None, inc_48h=None) -> dict:
    """Onde estão os incêndios das últimas 48 h, 3 dias e 7 dias (veja `categorias`).

    48 h: os mesmos incêndios de incendios.geojson, quando `inc_48h` vem junto. 3 e 7 dias:
    os focos da semana são agrupados uma vez, com as mesmas regras; para cada janela, cada
    incêndio é desenhado só com os focos daquele período e cruzado com as camadas.
    "completo" diz se o histórico já cobre a janela inteira."""
    camadas = camadas or {}
    agora_ms = int(agora.timestamp() * 1000)
    try:
        desde = datetime.strptime(historico.get("desde", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        desde = agora
    horas_cobertas = (agora - desde).total_seconds() / 3600
    saida = {"atualizado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"), "historico_desde": historico.get("desde"), "janelas": {}}
    df = focos_para_tabela({"features": [{"geometry": {"type": "Point", "coordinates": [r[0], r[1]]},
                                          "properties": {"t": r[2], "satelite": r[3]}}
                                         for r in historico.get("focos", []) if agora_ms - r[2] <= 168 * HORA]})
    if len(df):
        df["incendio"] = agrupar(df)
    for nome, horas in JANELAS_PROTEGIDAS.items():
        completo = horas_cobertas >= horas - 1
        if nome == "48h" and inc_48h is not None:
            saida["janelas"][nome] = _resumo(categorias(inc_48h), True)
            continue
        d = df[df["t"] >= agora_ms - horas * HORA] if len(df) else df
        if d.empty:
            saida["janelas"][nome] = _resumo(pd.DataFrame(columns=["ti", "uc", "fp", "cat"]), completo)
            continue
        inc = _desenhar(medir(d, agora_ms).drop(columns=["_cx", "_cy"]))
        inc = contexto(inc, camadas.get("ti"), camadas.get("uc"), camadas.get("fp"), camadas.get("car"),
                       camadas.get("emb"), camadas.get("car_cobertura"))
        saida["janelas"][nome] = _resumo(categorias(inc), completo)
    return saida


def focos_do_historico(historico: dict) -> dict:
    return {"features": [{"geometry": {"type": "Point", "coordinates": [r[0], r[1]]}, "properties": {"t": r[2]}}
                         for r in historico.get("focos", [])]}


def executar(arm=None, agora: datetime | None = None) -> dict:
    import json

    from common.armazenamento import Armazenamento
    from common.blocos import gerar_pmtiles
    from common.config import ler_config

    arm = arm or Armazenamento(ler_config())
    agora = agora or datetime.now(timezone.utc)
    focos = arm.ler_json(CHAVE_FOCOS) or {"features": []}
    hist = arm.ler_json(CHAVE_HISTORICO)
    if hist is None:  # antes do primeiro histórico: só as 48 h que já existem
        hist = {"desde": (agora - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"), "focos": [
            [f["geometry"]["coordinates"][0], f["geometry"]["coordinates"][1], f["properties"]["t"], f["properties"].get("satelite", "")]
            for f in focos.get("features", []) if f.get("geometry") and f.get("properties", {}).get("t")]}
    camadas = {k: _ler_camada(arm, f"territorios/{arq}.geojson")
               for k, arq in (("ti", "ti"), ("uc", "uc"), ("fp", "florestas_publicas"), ("emb", "embargos"))}
    # o CAR perto dos focos da semana (inclui os das 48 h): lido uma vez, para tudo
    mascara = mascara_dos_focos(focos_do_historico(hist))
    if mascara is None:
        mascara = mascara_dos_focos(focos)
    camadas["car"] = ler_car_dos_estados(arm, mascara) if mascara is not None else None
    camadas["car_cobertura"] = _ler_camada(arm, "territorios/car/cobertura.geojson")
    camadas["mun"] = _ler_camada(arm, "territorios/municipios.geojson")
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
    try:
        prot = contar_onde(hist, agora, camadas, inc_48h=inc)
        arm.gravar_json(SAIDA_PROTEGIDAS, prot, cache_segundos=300)
        status["terras_protegidas"] = {k: v["total"] for k, v in prot["janelas"].items()}
    except Exception as e:
        log.warning("contagem em terras protegidas: %s", e)
        falhas["terras_protegidas"] = str(e)[:300]
    arm.gravar_json("incendios/status.json", status, cache_segundos=60)
    log.info("Incêndios: %s", status)
    return status


if __name__ == "__main__":
    from common.rede import usar_certificados_do_sistema

    usar_certificados_do_sistema()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    executar()
