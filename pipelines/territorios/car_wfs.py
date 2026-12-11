"""Download do CAR direto do GeoServer público do SICAR (WFS), sem captcha.

Camadas: sicar:sicar_imoveis_<uf> (uma por estado). O serviço devolve GeoJSON
e aceita paginação (count/startIndex) e filtro por município (CQL_FILTER).

Cada página vira um arquivo em dados_brutos/car/wfs/<uf>[_<municipios>]/p_000000.geojson.
Se o download cair no meio, rodar de novo continua de onde parou. Um arquivo
_completo.json marca o fim; depois de CAR_MAX_DIAS dias tudo é baixado de novo.

Configuração (.env ou variáveis de ambiente):
  CAR_MUNICIPIOS  códigos IBGE de municípios, separados por vírgula. O estado de cada um
                  sai do próprio código. Quando preenchido, CAR_UFS é ignorado.
  CAR_UFS         estados inteiros (só quando CAR_MUNICIPIOS está vazio), ex.: PA ou PA,MT
                  Ex.: 1507300 = São Félix do Xingu (PA). Para achar os municípios com mais
                  fogo agora: python -m territorios.municipios_com_fogo
  (os dois vazios = não baixa o CAR)
  CAR_MAX_DIAS    idade máxima do download antes de baixar de novo (padrão 7)
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

log = logging.getLogger("territorios.car_wfs")

URL_WFS = "https://geoserver.car.gov.br/geoserver/sicar/ows"
POR_PAGINA = 2000
PAUSA_ENTRE_PAGINAS = 1.0  # segundos: para não sobrecarregar o servidor público
UFS_VALIDAS = set(
    "AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split()
)


def ler_ufs() -> list[str]:
    ufs = [u.strip().upper() for u in os.environ.get("CAR_UFS", "").split(",") if u.strip()]
    invalidas = [u for u in ufs if u not in UFS_VALIDAS]
    if invalidas:
        raise SystemExit(f"CAR_UFS com estado inválido: {', '.join(invalidas)}")
    return ufs


def ler_municipios() -> list[str]:
    cods = [c.strip() for c in os.environ.get("CAR_MUNICIPIOS", "").split(",") if c.strip()]
    for c in cods:
        if not re.fullmatch(r"\d{7}", c):
            raise SystemExit(f"CAR_MUNICIPIOS: '{c}' não é um código IBGE de 7 dígitos")
    return cods


def parametros(uf: str, inicio: int = 0, quantidade: int = POR_PAGINA,
               municipios: list[str] | None = None, so_contar: bool = False) -> dict:
    p = {
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": f"sicar:sicar_imoveis_{uf.lower()}",
    }
    if so_contar:
        p["resultType"] = "hits"
    else:
        p.update({
            "outputFormat": "application/json",
            "count": str(quantidade),
            "startIndex": str(inicio),
            # sem sortBy: o GeoServer já pagina pela chave primária, e ordenar
            # por outra coluna pode deixar o servidor lento. Repetidos são removidos depois.
        })
    if municipios:
        doc = ",".join(municipios)
        # só códigos de 7 dígitos chegam aqui (validados em ler_municipios)
        p["CQL_FILTER"] = f"cod_municipio_ibge IN ({doc})"
    return p


def pasta_destino(base: Path, uf: str, municipios: list[str] | None) -> Path:
    sufixo = "_" + "-".join(municipios) if municipios else ""
    return base / "wfs" / f"{uf.lower()}{sufixo}"


def contexto_tls():
    """Conexão segura que o servidor do SICAR aceita.

    O Python 3.10+ só oferece cifras com troca de chaves ECDHE/DHE. O GeoServer do
    SICAR parece aceitar apenas cifras mais antigas (troca de chaves RSA), ainda seguras
    em TLS 1.2, e recusa a conexão com SSLV3_ALERT_HANDSHAKE_FAILURE. Aqui liberamos
    a lista padrão do OpenSSL. Continua exigindo TLS 1.2 ou mais novo e certificado
    válido para o nome do site.
    """
    import ssl

    ctx = ssl.create_default_context()  # no Windows, já é o do truststore (certificados do sistema)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("DEFAULT")
    # servidores antigos sem "renegociação segura" (comum em sites do governo)
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    return ctx


def _sessao():
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    class AdaptadorTLS(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            kwargs["ssl_context"] = contexto_tls()
            return super().init_poolmanager(*args, **kwargs)

        def proxy_manager_for(self, *args, **kwargs):
            kwargs["ssl_context"] = contexto_tls()
            return super().proxy_manager_for(*args, **kwargs)

    s = requests.Session()
    retry = Retry(total=5, backoff_factor=3, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",))
    s.mount("https://", AdaptadorTLS(max_retries=retry))
    s.headers["User-Agent"] = "VigiaAmazonia/0.1 (mapa publico de queimadas; atualizacao semanal)"
    return s


def contar(sessao, uf: str, municipios: list[str] | None = None) -> int | None:
    r = sessao.get(URL_WFS, params=parametros(uf, municipios=municipios, so_contar=True), timeout=120)
    r.raise_for_status()
    m = re.search(r'numberMatched="(\d+)"', r.text)
    return int(m.group(1)) if m else None


def baixar_uf(base: Path, uf: str, municipios: list[str] | None = None, sessao=None,
              max_dias: float | None = None, pausa: float = PAUSA_ENTRE_PAGINAS) -> Path:
    """Baixa todas as páginas de um estado (ou de alguns municípios). Devolve a pasta."""
    if max_dias is None:
        max_dias = float(os.environ.get("CAR_MAX_DIAS", "7"))
    pasta = pasta_destino(base, uf, municipios)
    marca = pasta / "_completo.json"
    if marca.is_file():
        idade = time.time() - marca.stat().st_mtime
        if idade < max_dias * 86400:
            log.info("car %s: download de %.1f dia(s) atrás, ainda válido", pasta.name, idade / 86400)
            return pasta
        log.info("car %s: download antigo, baixando de novo", pasta.name)
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    sessao = sessao or _sessao()

    total = contar(sessao, uf, municipios)
    log.info("car %s: %s imóveis no SICAR", pasta.name, total if total is not None else "?")
    inicio, recebidos = 0, 0
    while True:
        arq = pasta / f"p_{inicio:07d}.geojson"
        if arq.is_file():  # já baixada numa execução anterior
            n = len(json.loads(arq.read_text(encoding="utf-8"))["features"])
        else:
            r = sessao.get(URL_WFS, params=parametros(uf, inicio, POR_PAGINA, municipios), timeout=300)
            r.raise_for_status()
            dados = r.json()
            n = len(dados.get("features", []))
            tmp = arq.with_suffix(".parcial")
            tmp.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
            tmp.replace(arq)
            if pausa:
                time.sleep(pausa)
        recebidos += n
        if total:
            log.info("car %s: %d de %d (%.0f%%)", pasta.name, recebidos, total, 100 * recebidos / total)
        if n < POR_PAGINA:
            break
        inicio += POR_PAGINA

    marca.write_text(json.dumps({"uf": uf, "municipios": municipios or [], "imoveis": recebidos,
                                 "total_informado": total}), encoding="utf-8")
    return pasta


# código IBGE do estado = 2 primeiros dígitos do código do município
UF_POR_CODIGO = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA",
    "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS",
    "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}


def plano_de_download(ufs: list[str], municipios: list[str]) -> list[tuple[str, list[str] | None]]:
    """Que estados baixar, e com quais municípios.

    - CAR_MUNICIPIOS preenchido: só esses municípios; o estado sai do código de cada um
      (15... = PA, 21... = MA). CAR_UFS é ignorado, para nunca baixar um estado inteiro
      sem querer (o Pará inteiro tem quase 400 mil imóveis);
    - só CAR_UFS: os estados inteiros.
    """
    if not municipios:
        return [(uf, None) for uf in ufs]
    por_uf: dict[str, list[str]] = {}
    for m in municipios:
        uf = UF_POR_CODIGO.get(m[:2])
        if uf is None:
            raise SystemExit(f"CAR_MUNICIPIOS: '{m}' não começa com um código de estado válido")
        por_uf.setdefault(uf, []).append(m)
    if ufs:
        log.info("CAR_MUNICIPIOS preenchido: CAR_UFS (%s) ignorado", ",".join(ufs))
    return list(por_uf.items())


def baixar_configurado(base: Path) -> list[Path]:
    """Baixa o que CAR_UFS/CAR_MUNICIPIOS pedem. Devolve os arquivos de página."""
    plano = plano_de_download(ler_ufs(), ler_municipios())
    if not plano:
        return []
    sessao = _sessao()
    arquivos: list[Path] = []
    for uf, municipios in plano:
        pasta = baixar_uf(base, uf, municipios, sessao=sessao)
        arquivos += sorted(pasta.glob("p_*.geojson"))
    return arquivos
