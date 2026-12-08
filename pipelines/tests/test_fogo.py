from datetime import datetime, timedelta, timezone

from fogo.main import hora_do_arquivo, juntar, ler_csv, listar_arquivos

AGORA = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

LISTAGEM = """
<a href="focos_10min_20261207_0510.csv">focos_10min_20261207_0510.csv</a> 2026-12-07 02:10 22
<a href="focos_10min_20261207_0520.csv">focos_10min_20261207_0520.csv</a> 2026-12-07 02:20 22
"""

CSV = """lat,lon,satelite,data
-6.64,-51.99,NOAA-20,2026-12-07 05:12:00
-9.40,-59.20,AQUA_M-T,2026-12-07 05:14:00
abc,-50,X,2026-12-07 05:14:00
-6.64,-51.99,NOAA-20,data-invalida
"""


def test_listar_arquivos_sem_repeticao():
    assert listar_arquivos(LISTAGEM) == ["focos_10min_20261207_0510.csv", "focos_10min_20261207_0520.csv"]


def test_hora_do_arquivo_em_utc():
    assert hora_do_arquivo("focos_10min_20261207_0510.csv") == datetime(2026, 12, 7, 5, 10, tzinfo=timezone.utc)
    assert hora_do_arquivo("outro.csv") is None


def test_ler_csv_ignora_linhas_invalidas():
    regs = ler_csv(CSV)
    assert len(regs) == 2
    assert regs[0]["satelite"] == "NOAA-20"
    assert regs[0]["data"] == datetime(2026, 12, 7, 5, 12, tzinfo=timezone.utc)


def test_ler_csv_vazio():
    assert ler_csv("lat,lon,satelite,data\n") == []


def test_juntar_remove_duplicados_e_antigos():
    regs = ler_csv(CSV)
    antigo = {"lat": -7.0, "lon": -60.0, "satelite": "GOES-19", "data": AGORA - timedelta(hours=49)}
    feats = juntar([], regs + [antigo], AGORA)
    assert len(feats) == 2  # o de 49 h foi descartado
    feats2 = juntar(feats, regs, AGORA)  # mesmos focos de novo
    assert len(feats2) == 2
    assert feats2[0]["properties"]["t"] >= feats2[1]["properties"]["t"]  # mais recente primeiro
