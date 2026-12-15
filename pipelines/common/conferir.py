"""Confere os números do mapa com o INPE (BDQueimadas), estado por estado.

Uso, na pasta pipelines (com o ambiente ativado):
    python -m common.conferir                       # ontem (UTC), MA, PI e CE, dados do R2
    python -m common.conferir --ufs PA,MA --dia 2026-12-14
    python -m common.conferir --local               # usa a pasta saida em vez do R2

Como comparar: no BDQueimadas, filtre o mesmo estado, DATA INÍCIO = DATA FIM = o dia
mostrado aqui, e Satélites = TODOS. O total do rodapé da tabela ("de N registros") deve
ficar perto do total daqui. Para uma comparação ainda mais justa, filtre só o satélite de
referência (Aqua Tarde) e compare com a linha AQUA_M-T.

Por que um dia inteiro (UTC): o mapa guarda as últimas 48 h corridas e o BDQueimadas filtra
por dias inteiros em UTC. Ontem (UTC) cabe inteiro nas 48 h, então os dois olham a mesma coisa.
"""
from __future__ import annotations

import argparse
import io
import json
from datetime import date, datetime, timedelta, timezone

R2_PUBLICO = "https://pub-a6adc772a1034712aadb652cebd23ab8.r2.dev/"
GEO = ("GOES", "MSG", "METEOSAT")


def _ler(caminho: str, local: bool):
    if local:
        with open(f"saida/{caminho}", encoding="utf-8") as f:
            return json.load(f)
    import requests

    r = requests.get(R2_PUBLICO + caminho, timeout=120)
    r.raise_for_status()
    return r.json()


def focos_por_uf(focos_gj: dict, estados_gj: dict, ufs: list[str], dia: date):
    import geopandas as gpd

    ini = datetime(dia.year, dia.month, dia.day, tzinfo=timezone.utc)
    t0, t1 = int(ini.timestamp() * 1000), int((ini + timedelta(days=1)).timestamp() * 1000)
    fs = [f for f in focos_gj["features"] if t0 <= f["properties"]["t"] < t1]
    if not fs:
        return {}
    f = gpd.GeoDataFrame.from_features(fs, crs="EPSG:4326")
    uf = gpd.GeoDataFrame.from_features(estados_gj["features"], crs="EPSG:4326")
    j = gpd.sjoin(f, uf[uf["uf"].isin(ufs)][["uf", "geometry"]], predicate="within")
    return {u: g["satelite"].value_counts().to_dict() for u, g in j.groupby("uf")}


def incendios_por_uf(inc_gj: dict, ufs: list[str]):
    """Resumo dos incêndios ativos, pelo município gravado em cada incêndio ("Nome (UF)")."""
    saida = {u: {"ativos": 0, "novos": 0, "so_geo": 0, "uma_deteccao": 0, "com_viirs": 0} for u in ufs}
    for f in inc_gj["features"]:
        p = f["properties"]
        u = (p.get("municipio") or "")[-3:-1]
        if u not in saida or p.get("fase") != "ativo":
            continue
        s = saida[u]
        sats = [x.strip() for x in str(p.get("satelites", "")).split(",") if x.strip()]
        s["ativos"] += 1
        s["novos"] += bool(p.get("novo"))
        s["so_geo"] += bool(sats) and all(any(k in x for k in GEO) for x in sats)
        s["uma_deteccao"] += int(p.get("focos") or 0) == 1
        s["com_viirs"] += any(x.startswith(("NOAA", "NPP")) for x in sats)
    return saida


def main():
    ap = argparse.ArgumentParser(description="Compara os focos do mapa com o BDQueimadas do INPE.")
    ap.add_argument("--ufs", default="MA,PI,CE", help="estados, separados por vírgula (padrão: MA,PI,CE)")
    ap.add_argument("--dia", help="dia em UTC, AAAA-MM-DD (padrão: ontem)")
    ap.add_argument("--local", action="store_true", help="ler da pasta saida em vez do R2")
    a = ap.parse_args()
    ufs = [u.strip().upper() for u in a.ufs.split(",") if u.strip()]
    dia = date.fromisoformat(a.dia) if a.dia else datetime.now(timezone.utc).date() - timedelta(days=1)

    focos = _ler("fogo/focos_48h.geojson", a.local)
    estados = _ler("territorios/estados.geojson", a.local)
    inc = _ler("incendios/incendios.geojson", a.local)

    print(f"\nFOCOS em {dia.isoformat()} (UTC, dia inteiro). Compare com o BDQueimadas:")
    print(f"  DATA INÍCIO = DATA FIM = {dia.strftime('%Y/%m/%d')}, Satélites = TODOS\n")
    por_uf = focos_por_uf(focos, estados, ufs, dia)
    for u in ufs:
        c = por_uf.get(u, {})
        print(f"  {u}: {sum(c.values())} focos")
        for sat, n in sorted(c.items(), key=lambda x: -x[1]):
            print(f"      {sat:<10} {n}")

    print("\nINCÊNDIOS ATIVOS AGORA (últimas 6 h), por estado:")
    print("  ativos | novos (< 6 h) | com VIIRS | só geoestacionário | uma única detecção")
    for u, s in incendios_por_uf(inc, ufs).items():
        print(f"  {u}: {s['ativos']:>6} | {s['novos']:>13} | {s['com_viirs']:>9} | {s['so_geo']:>18} | {s['uma_deteccao']:>18}")
    print("\nLeitura: 'com VIIRS' alto = fogos confirmados pelo satélite mais preciso. 'Só geoestacionário' e")
    print("'uma única detecção' altos = muitos fogos pequenos ou curtos, que merecem mais cautela.\n")


if __name__ == "__main__":
    main()
