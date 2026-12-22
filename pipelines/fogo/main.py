"""Focos de calor do INPE no Norte, Nordeste e arredores, das últimas 48 horas.

Fonte: arquivos CSV que o Programa Queimadas do INPE publica a cada 10 minutos em
https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/
(colunas: lat, lon, satelite, data).

A cada execução (agendada a cada 30 minutos):
  1. lê o estado anterior (quais arquivos já foram processados) e o GeoJSON atual;
  2. baixa só os arquivos novos das últimas 48 horas;
  3. mantém os focos dentro da área de recorte (variável RECORTE; veja common/limites.py);
  4. junta, remove duplicados e descarta o que tiver mais de 48 horas;
  5. publica fogo/focos_48h.geojson, fogo/situacao.json e fogo/estado.json;
  6. guarda uma semana de focos, compacta, em fogo/historico_7d.json (só para as
     contagens de 3 e 7 dias; o site não baixa este arquivo);
  7. agrupa os focos em incêndios com nota de gravidade (veja incendios/main.py).

Rodar: na pasta pipelines/, `python -m fogo.main`
"""
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime, timedelta, timezone

from common.armazenamento import Armazenamento
from common.config import ler_config
from common.limites import descricao_recorte, no_recorte

URL_BASE = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/10min/"
# um arquivo por dia, publicado na manhã seguinte: usado uma vez, para preencher a semana
URL_DIARIO = "https://dataserver-coids.inpe.br/queimadas/queimadas/focos/csv/diario/Brasil/focos_diario_br_{:%Y%m%d}.csv"
JANELA = timedelta(hours=48)
MAX_ARQUIVOS_POR_EXECUCAO = 300  # 48 h = 288 arquivos de 10 min
CHAVE_GEOJSON = "fogo/focos_48h.geojson"
# fogo/status.json ficou travado no R2 em 22/12/2026 (qualquer gravação ou exclusão dava
# InternalError do lado da Cloudflare). O resumo passou para um arquivo novo; o site lê
# situacao.json e, se não achar, o status.json antigo.
CHAVE_STATUS = "fogo/situacao.json"
CHAVE_ESTADO = "fogo/estado.json"
CHAVE_HISTORICO = "fogo/historico_7d.json"
JANELA_HISTORICO = timedelta(days=7)
PADRAO_NOME = re.compile(r"focos_10min_(\d{8})_(\d{4})\.csv")

log = logging.getLogger("fogo")


# ---------- funções puras (testadas em tests/test_fogo.py) ----------

def listar_arquivos(html: str) -> list[str]:
    """Nomes dos CSV na listagem de diretório do INPE, sem repetição, em ordem."""
    return sorted(set(m.group(0) for m in PADRAO_NOME.finditer(html)))


def hora_do_arquivo(nome: str) -> datetime | None:
    """Horário no nome do arquivo, tratado como UTC (confirmar com o INPE)."""
    m = PADRAO_NOME.fullmatch(nome)
    if not m:
        return None
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").replace(tzinfo=timezone.utc)


def ler_data(texto: str) -> datetime | None:
    texto = texto.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.strptime(texto.rstrip("Z"), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _campo(linha: dict, *nomes: str) -> str:
    for n in nomes:
        if linha.get(n) not in (None, ""):
            return linha[n]
    return ""


def ler_csv(texto: str) -> list[dict]:
    """Converte o CSV do INPE em registros (o de 10 minutos e o diário, que tem outros
    nomes de coluna). Linhas inválidas são ignoradas."""
    registros = []
    for linha in csv.DictReader(io.StringIO(texto)):
        try:
            lat, lon = float(_campo(linha, "lat", "latitude")), float(_campo(linha, "lon", "longitude"))
        except (TypeError, ValueError):
            continue
        data = ler_data(_campo(linha, "data", "data_hora_gmt", "datahora", "data_hora"))
        if data is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        registros.append({"lat": lat, "lon": lon, "satelite": (linha.get("satelite") or "").strip(), "data": data})
    return registros


def para_feature(r: dict) -> dict:
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [round(r["lon"], 5), round(r["lat"], 5)]},
        "properties": {
            "satelite": r["satelite"],
            "data": r["data"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "t": int(r["data"].timestamp() * 1000),
            "fonte": "INPE Queimadas",
        },
    }


def juntar(existentes: list[dict], novos: list[dict], agora: datetime) -> list[dict]:
    """Junta as features, remove duplicadas e mantém só as das últimas 48 horas."""
    limite_ms = int((agora - JANELA).timestamp() * 1000)
    vistos: dict[tuple, dict] = {}
    for f in [*existentes, *(para_feature(r) for r in novos)]:
        p, (lon, lat) = f["properties"], f["geometry"]["coordinates"]
        if p.get("t", 0) < limite_ms:
            continue
        vistos[(round(lon, 5), round(lat, 5), p.get("satelite"), p.get("data"))] = f
    return sorted(vistos.values(), key=lambda f: f["properties"]["t"], reverse=True)


def atualizar_historico(hist: dict | None, features: list[dict], agora: datetime) -> dict:
    """Semana de focos, compacta: [lon, lat, t (ms), satélite]. Junta os focos das últimas
    48 h com o histórico, tira repetidos e o que passou de 7 dias. "desde" diz a partir de
    quando o histórico está completo (na primeira vez, 48 h antes de agora)."""
    limite = int((agora - JANELA_HISTORICO).timestamp() * 1000)
    linhas = {}
    for r in (hist or {}).get("focos", []):
        if len(r) >= 4 and r[2] >= limite:
            linhas[(r[0], r[1], r[2], r[3])] = r
    for f in features:
        (lon, lat), p = f["geometry"]["coordinates"][:2], f["properties"]
        r = [round(lon, 5), round(lat, 5), int(p["t"]), p.get("satelite", "")]
        if r[2] >= limite:
            linhas[tuple(r)] = r
    desde = (hist or {}).get("desde") or (agora - JANELA).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"desde": desde, "focos": sorted(linhas.values(), key=lambda r: r[2])}


def completar_historico(hist: dict, agora: datetime, baixar) -> dict:
    """Na primeira semana, o histórico só tem as 48 h que o robô guardava. Preenche o que
    falta para 7 dias com os arquivos diários do INPE (uma vez só: depois, "desde" fica
    7 dias para trás e o histórico se mantém sozinho). `baixar(url)` devolve o texto ou
    lança erro; se um dia falhar, tenta de novo na próxima execução."""
    inicio = agora - JANELA_HISTORICO
    try:
        desde = datetime.strptime(hist.get("desde", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        desde = agora - JANELA
    if desde <= inicio + timedelta(hours=1):
        return hist
    ini_ms, fim_ms = int(inicio.timestamp() * 1000), int(desde.timestamp() * 1000)
    linhas = {tuple(r): r for r in hist.get("focos", [])}
    dia = inicio.date()
    while dia <= desde.date():
        try:
            texto = baixar(URL_DIARIO.format(dia))
        except Exception as e:
            log.warning("histórico: não consegui o arquivo diário de %s (%s)", dia, e)
            return hist  # sem buracos: só marca como completo quando todos os dias vierem
        for reg in ler_csv(texto):
            t = int(reg["data"].timestamp() * 1000)
            if ini_ms <= t < fim_ms and no_recorte(reg["lon"], reg["lat"]):
                r = [round(reg["lon"], 5), round(reg["lat"], 5), t, reg["satelite"]]
                linhas[tuple(r)] = r
        dia += timedelta(days=1)
    log.info("histórico: semana preenchida com os arquivos diários do INPE")
    return {"desde": inicio.strftime("%Y-%m-%dT%H:%M:%SZ"), "focos": sorted(linhas.values(), key=lambda r: r[2])}


# ---------- execução ----------

def _sessao():
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    s = requests.Session()
    s.headers["User-Agent"] = "VigiaAmazonia/0.1 (projeto aberto de monitoramento ambiental)"
    s.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504])))
    return s


def executar(agora: datetime | None = None) -> dict:
    agora = agora or datetime.now(timezone.utc)
    cfg = ler_config()
    arm = Armazenamento(cfg)
    http = _sessao()

    log.info("Recorte: %s", descricao_recorte())

    estado = arm.ler_json(CHAVE_ESTADO) or {"processados": []}
    ja_processados = set(estado["processados"])
    atual = arm.ler_json(CHAVE_GEOJSON) or {"type": "FeatureCollection", "features": []}

    resp = http.get(URL_BASE, timeout=30)
    resp.raise_for_status()
    candidatos = [n for n in listar_arquivos(resp.text) if (h := hora_do_arquivo(n)) and h >= agora - JANELA and n not in ja_processados]
    candidatos = candidatos[-MAX_ARQUIVOS_POR_EXECUCAO:]
    log.info("%d arquivos novos para processar", len(candidatos))

    novos, ok, falhas = [], [], []
    for nome in candidatos:
        try:
            r = http.get(URL_BASE + nome, timeout=30)
            r.raise_for_status()
        except Exception as e:  # um arquivo com erro não derruba a execução; tenta de novo na próxima
            log.warning("Falha ao baixar %s: %s", nome, e)
            falhas.append(nome)
            continue
        novos += [reg for reg in ler_csv(r.text) if no_recorte(reg["lon"], reg["lat"])]
        ok.append(nome)

    features = juntar(atual["features"], novos, agora)
    arm.gravar_json(CHAVE_GEOJSON, {"type": "FeatureCollection", "features": features}, "application/geo+json", cache_segundos=300)

    try:  # o histórico é um extra: um erro aqui não derruba os focos
        hist = atualizar_historico(arm.ler_json(CHAVE_HISTORICO), features, agora)

        def baixar(url):
            r = http.get(url, timeout=60)
            r.raise_for_status()
            return r.text

        hist = completar_historico(hist, agora, baixar)
        arm.gravar_json(CHAVE_HISTORICO, hist, cache_segundos=0)
    except Exception as e:
        log.warning("histórico de 7 dias: %s", e)

    janela_nomes = [n for n in sorted(ja_processados | set(ok)) if (h := hora_do_arquivo(n)) and h >= agora - JANELA]
    arm.gravar_json(CHAVE_ESTADO, {"processados": janela_nomes}, cache_segundos=0)

    status = {
        "camada": "fogo",
        "fonte": "INPE Programa Queimadas",
        "atualizado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "focos_48h": len(features),
        "arquivos_processados": len(ok),
        "arquivos_com_falha": len(falhas),
        "recorte": descricao_recorte(),
    }
    try:  # o resumo é só informativo: se não gravar, os incêndios ainda são calculados
        arm.gravar_json(CHAVE_STATUS, status, cache_segundos=60)
    except Exception as e:
        log.error("não consegui gravar %s (%s); seguindo para os incêndios", CHAVE_STATUS, e)
    log.info("Publicado: %s", status)
    # agrupa os focos em incêndios; um erro aqui não invalida os focos já publicados
    try:
        from incendios.main import executar as executar_incendios

        status["incendios"] = executar_incendios(arm, agora)
    except Exception as e:
        log.exception("Falha ao calcular os incêndios: %s", e)
    return status


if __name__ == "__main__":
    from common.rede import usar_certificados_do_sistema

    usar_certificados_do_sistema()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    executar()
