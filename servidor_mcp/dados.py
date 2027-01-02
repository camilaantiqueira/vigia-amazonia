"""Lê e filtra os dados que o Vigia Amazônia já publica.

Este arquivo não sabe nada de MCP: são funções comuns, fáceis de testar, que depois
também podem servir ao chat do site. Quem fala com os assistentes é o servidor.py.
"""
from __future__ import annotations

import difflib
import json
import threading
import time
import unicodedata
from datetime import datetime, timezone

import requests
from shapely import STRtree
from shapely.geometry import Point, shape

URL_DADOS = "https://dados.vigia-amazonia.org/"
URL_MAPA = "https://vigia-amazonia.org/"
INCENDIOS = "incendios/incendios.geojson"
STATUS = "incendios/status.json"
MUNICIPIOS = "territorios/municipios_rotulos.geojson"
PROTEGIDAS = "incendios/terras_protegidas.json"
TERRAS_INDIGENAS = "territorios/ti.geojson"
UNIDADES = "territorios/uc.geojson"
FLORESTAS = "territorios/florestas_publicas.geojson"
EMBARGOS = "territorios/embargos.geojson" 
STATUS_TERRAS = "territorios/status.json"

VALIDADE_S = {INCENDIOS: 300, STATUS: 300, MUNICIPIOS: 86400, PROTEGIDAS: 300, TERRAS_INDIGENAS: 86400, UNIDADES: 86400, STATUS_TERRAS: 86400, FLORESTAS: 86400, EMBARGOS: 86400}  # por quanto tempo reaproveitar o arquivo
CAMADAS = {TERRAS_INDIGENAS, UNIDADES, FLORESTAS, EMBARGOS}  # arquivos com desenhos de terras, que ganham um índice
ATRASO_MAX_MIN = 180  # o robô roda a cada 30 min; mais de 3 h sem atualizar é sinal de problema


class MunicipioDesconhecido(ValueError):
    """O nome não é de um município do Norte ou do Nordeste."""


# ---------- leitura, com cache na memória ----------

_cache: dict[str, tuple[float, dict]] = {}
_trava = threading.Lock()


def _baixar(chave: str) -> dict:
    r = requests.get(URL_DADOS + chave, timeout=30, headers={"User-Agent": "vigia-amazonia-mcp"})
    r.raise_for_status()
    return json.loads(r.content)


def ler(chave: str) -> dict:
    """Baixa o arquivo uma vez e o reaproveita por alguns minutos.

    Se o download falhar e houver uma cópia antiga, usa a cópia: a resposta sempre diz
    de quando são os dados, então quem lê sabe que estão atrasados."""
    with _trava:
        guardado = _cache.get(chave)
        if guardado and time.monotonic() - guardado[0] < VALIDADE_S[chave]:
            return guardado[1]
        try:
            conteudo = _baixar(chave)
            if chave in CAMADAS:
                conteudo = preparar(conteudo)
        except (requests.RequestException, ValueError):
            if guardado:
                return guardado[1]
            raise
        _cache[chave] = (time.monotonic(), conteudo)
        return conteudo


# ---------- funções puras (testadas em tests/) ----------

def simplificar(texto: str) -> str:
    """"São Félix do Xingu " -> "sao felix do xingu", para comparar sem acento nem maiúscula."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().replace("-", " ").split())


def separar_uf(municipio: str, uf: str | None) -> tuple[str, str | None]:
    """Aceita "Altamira", "Altamira (PA)", "Altamira/PA", "Altamira, PA" e "Altamira - PA"."""
    texto = municipio.strip().rstrip(")").strip()
    for separador in ("(", "/", ",", " - "):
        if separador in texto:
            nome, fim = texto.rsplit(separador, 1)
            if len(fim.strip()) == 2 and fim.strip().isalpha():
                return nome.strip(), fim.strip().upper()
    return texto, uf.strip().upper() if uf else None


def achar_municipios(rotulos: dict, municipio: str, uf: str | None = None) -> list[str]:
    """Nomes completos ("Altamira (PA)") que correspondem ao pedido. Um nome pode existir em
    vários estados. Se não existir, o erro traz os nomes parecidos: sem isso, um nome digitado
    errado viraria "nenhum incêndio", que é uma resposta falsa."""
    nome, uf = separar_uf(municipio, uf)
    todos = [(p["nome"], p["uf"]) for p in (f["properties"] for f in rotulos["features"])]
    iguais = [f"{n} ({u})" for n, u in todos if simplificar(n) == simplificar(nome) and uf in (None, u)]
    if iguais:
        return sorted(iguais)
    por_nome = {simplificar(n): [] for n, _ in todos}
    for n, u in todos:
        por_nome[simplificar(n)].append(f"{n} ({u})")
    parecidos = [c for k in difflib.get_close_matches(simplificar(nome), por_nome, n=4, cutoff=0.7) for c in por_nome[k]]
    dica = f" Nomes parecidos: {', '.join(parecidos[:6])}." if parecidos else ""
    raise MunicipioDesconhecido(
        f"Não encontrei o município '{municipio}' no Norte ou no Nordeste, a região que o Vigia cobre.{dica}")


def centro(geometria: dict) -> tuple[float, float]:
    """Latitude e longitude do meio do desenho (o centro do retângulo que o contém)."""
    pontos = []

    def juntar(c):
        if isinstance(c[0], (int, float)):
            pontos.append(c)
        else:
            for parte in c:
                juntar(parte)

    juntar(geometria["coordinates"])
    lons, lats = [p[0] for p in pontos], [p[1] for p in pontos]
    return round((min(lats) + max(lats)) / 2, 4), round((min(lons) + max(lons)) / 2, 4)


def resumir(feature: dict) -> dict:
    """Só o que ajuda a responder uma pergunta, com nomes claros."""
    p = feature["properties"]
    lat, lon = centro(feature["geometry"])
    return {
        "municipio": p.get("municipio") or "não identificado (fora dos municípios carregados)",
        "situacao": p["estado"],
        "gravidade": int(p["gravidade"]),
        "prioridade_maxima": bool(p["prioridade_maxima"]),
        "novo": bool(p["novo"]),
        "onde": p["onde"],
        "area_ha": float(p["area_ha"]),
        "area_estimada": bool(p["area_estimada"]),
        "primeira_deteccao": p["primeira_deteccao"],
        "ultima_deteccao": p["ultima_deteccao"],
        "latitude": lat,
        "longitude": lon,
        "ver_no_mapa": f"{URL_MAPA}#11.0/{lat}/{lon}",
    }


def buscar(colecao: dict, municipios: list[str] | None = None, uf: str | None = None, incluir_recentes: bool = False,
           gravidade_minima: int = 0, limite: int = 10) -> dict:
    """Filtra os incêndios, do mais grave para o menos grave.

    `contagem` considera todas as fases do lugar pedido. É ela que evita responder "não há
    fogo" quando há fogo visto há 8 horas que só não está na fase "ativo"."""
    def no_lugar(p):
        m = p.get("municipio") or ""
        return (municipios is None or m in municipios) and (uf is None or m.endswith(f"({uf})"))

    do_lugar = [f for f in colecao["features"] if no_lugar(f["properties"])]
    fases = [f["properties"]["fase"] for f in do_lugar]
    aceitas = {"ativo", "recente"} if incluir_recentes else {"ativo"}
    achados = [f for f in do_lugar if f["properties"]["fase"] in aceitas and f["properties"]["gravidade"] >= gravidade_minima]
    achados.sort(key=lambda f: -f["properties"]["gravidade"])
    return {
        "encontrados": len(achados),
        "contagem": {"ativos_ultimas_6h": fases.count("ativo"), "vistos_entre_6h_e_24h": fases.count("recente"),
                     "sem_deteccao_ha_mais_de_24h": fases.count("apagado")},
        "incendios": [resumir(f) for f in achados[:limite]],
    }


def idade_minutos(atualizado_em: str, agora: datetime | None = None) -> int:
    agora = agora or datetime.now(timezone.utc)
    quando = datetime.strptime(atualizado_em, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return max(0, round((agora - quando).total_seconds() / 60))


def preparar(colecao: dict) -> tuple[STRtree, list[dict]]:
    """Monta o índice espacial da camada e guarda as propriedades na mesma ordem."""
    terras = colecao["features"]
    return STRtree([shape(f["geometry"]) for f in terras]), [f["properties"] for f in terras]


def terras_no_ponto(camada: tuple[STRtree, list[dict]], latitude: float, longitude: float) -> list[dict]:
    """Propriedades de cada terra da camada que contém o ponto."""
    indice, propriedades = camada
    posicoes = indice.query(Point(longitude, latitude), predicate="intersects")
    return [propriedades[i] for i in sorted(posicoes)]
