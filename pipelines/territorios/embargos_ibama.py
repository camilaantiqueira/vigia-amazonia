"""Download das áreas embargadas pelo Ibama, pela plataforma Pamgia (ArcGIS REST).

Serviço: 01_Publicacoes_Bases/adm_embargos_ibama_a (FeatureServer, camada 0).
Atualização no Ibama: diária. O serviço devolve até 2.000 polígonos por pedido,
então o download é feito por páginas (resultOffset), só dentro do recorte do mapa.

DADOS PESSOAIS: o serviço traz nome e CPF/CNPJ do autuado, nome do imóvel e textos
livres que podem citar pessoas. Nada disso é pedido ao servidor: a consulta lista
só as colunas permitidas (COLUNAS), então esses dados nem chegam ao computador.

Cada página vira um arquivo em dados_brutos/emb/pamgia/p_000000.geojson. Se o
download cair no meio, rodar de novo continua de onde parou. O arquivo _completo.json
marca o fim; depois de EMBARGOS_MAX_DIAS dias (padrão 7) tudo é baixado de novo.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger("territorios.embargos")

URL = ("https://pamgia.ibama.gov.br/server/rest/services/01_Publicacoes_Bases/"
       "adm_embargos_ibama_a/FeatureServer/0/query")
POR_PAGINA = 2000
PAUSA = 1.0

# Só estas colunas são pedidas. Ficam de fora, de propósito: nome_embargado,
# cpf_cnpj_embargado, nome_imovel, des_localizacao, des_tad (texto livre que cita
# pessoas e fazendas) e num_processo.
COLUNAS = [
    "objectid", "num_tad", "serie_tad", "dat_embargo", "uf", "municipio", "cod_municipio",
    "des_infracao", "qtd_area_embargada", "qtd_area_desmatada", "des_tipo_bioma", "tipo_area",
    "operacao",
]
PROIBIDAS = {"nome_embargado", "cpf_cnpj_embargado", "nome_imovel", "des_localizacao", "des_tad", "num_processo"}


def parametros(caixa: tuple[float, float, float, float], inicio: int = 0,
               quantidade: int = POR_PAGINA, so_contar: bool = False) -> dict:
    oeste, sul, leste, norte = caixa
    p = {
        "where": "1=1",
        "geometry": f"{oeste},{sul},{leste},{norte}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "f": "json" if so_contar else "geojson",
    }
    if so_contar:
        p["returnCountOnly"] = "true"
    else:
        p.update({
            "outFields": ",".join(COLUNAS),
            "outSR": "4326",
            "orderByFields": "objectid ASC",  # ordem fixa: as páginas não se repetem
            "resultOffset": str(inicio),
            "resultRecordCount": str(quantidade),
        })
    return p


def _sessao():
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    s = requests.Session()
    retry = Retry(total=5, backoff_factor=3, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=("GET",))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers["User-Agent"] = "VigiaAmazonia/0.1 (mapa publico de queimadas; atualizacao semanal)"
    return s


def _sem_dados_pessoais(dados: dict) -> dict:
    """Segunda barreira: se o servidor mandar alguma coluna proibida, ela é apagada."""
    for f in dados.get("features", []):
        props = f.get("properties") or {}
        for k in list(props):
            if k.lower() in PROIBIDAS:
                del props[k]
    return dados


def baixar(base: Path, caixa, sessao=None, max_dias: float | None = None, pausa: float = PAUSA) -> list[Path]:
    """Baixa os embargos dentro da caixa (oeste, sul, leste, norte). Devolve os arquivos de página."""
    if max_dias is None:
        max_dias = float(os.environ.get("EMBARGOS_MAX_DIAS", "7"))
    pasta = base / "pamgia"
    marca = pasta / "_completo.json"
    if marca.is_file():
        idade = time.time() - marca.stat().st_mtime
        if idade < max_dias * 86400:
            log.info("embargos: download de %.1f dia(s) atrás, ainda válido", idade / 86400)
            return sorted(pasta.glob("p_*.geojson"))
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    sessao = sessao or _sessao()

    r = sessao.get(URL, params=parametros(caixa, so_contar=True), timeout=120)
    r.raise_for_status()
    total = r.json().get("count")
    log.info("embargos: %s áreas embargadas no recorte", total)
    inicio, recebidos = 0, 0
    while True:
        arq = pasta / f"p_{inicio:07d}.geojson"
        if arq.is_file():
            n = len(json.loads(arq.read_text(encoding="utf-8"))["features"])
        else:
            r = sessao.get(URL, params=parametros(caixa, inicio), timeout=300)
            r.raise_for_status()
            dados = r.json()
            if "error" in dados:  # o ArcGIS responde erro com código 200
                raise RuntimeError(f"Pamgia: {dados['error']}")
            dados = _sem_dados_pessoais(dados)
            n = len(dados.get("features", []))
            tmp = arq.with_suffix(".parcial")
            tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
            tmp.replace(arq)
            if pausa:
                time.sleep(pausa)
        recebidos += n
        if total:
            log.info("embargos: %d de %d (%.0f%%)", recebidos, total, 100 * recebidos / total)
        if n < POR_PAGINA:
            break
        inicio += POR_PAGINA
    marca.write_text(json.dumps({"embargos": recebidos, "total_informado": total}), encoding="utf-8")
    return sorted(pasta.glob("p_*.geojson"))
