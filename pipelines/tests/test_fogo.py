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


def test_historico_guarda_7_dias_sem_repetir():
    from fogo.main import atualizar_historico, para_feature
    agora = AGORA
    f_novo = para_feature({"lat": -6.6, "lon": -52.0, "satelite": "NPP-375", "data": agora - timedelta(hours=1)})
    h = atualizar_historico(None, [f_novo], agora)
    assert len(h["focos"]) == 1 and h["desde"] == (agora - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # o mesmo foco de novo não duplica; um de 8 dias atrás sai
    velho = [-60.0, -7.0, int((agora - timedelta(days=8)).timestamp() * 1000), "GOES-19"]
    h["focos"].append(velho)
    h2 = atualizar_historico(h, [f_novo], agora)
    assert len(h2["focos"]) == 1 and h2["desde"] == h["desde"]
    # um foco de 5 dias, que já saiu das 48 h, continua no histórico
    cinco = [-55.0, -5.0, int((agora - timedelta(days=5)).timestamp() * 1000), "NOAA-20"]
    h2["focos"].append(cinco)
    h3 = atualizar_historico(h2, [f_novo], agora)
    assert len(h3["focos"]) == 2


def test_completa_a_semana_com_os_arquivos_diarios():
    from fogo.main import atualizar_historico, completar_historico, para_feature
    agora = AGORA
    f = para_feature({"lat": -6.6, "lon": -52.0, "satelite": "NPP-375", "data": agora - timedelta(hours=1)})
    h = atualizar_historico(None, [f], agora)  # primeira vez: só 48 h
    pedidos = []
    def baixar(url):
        pedidos.append(url)
        dia = (agora - timedelta(days=4)).strftime("%Y%m%d")
        if dia in url:  # o arquivo diário tem outras colunas
            return ("id,lat,lon,data_hora_gmt,satelite,municipio\n"
                    f"1,-5.0,-55.0,{(agora - timedelta(days=4)).strftime('%Y-%m-%d %H:%M:%S')},NOAA-20,X\n"
                    f"2,-5.0,-55.0,{(agora - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')},NOAA-20,X\n")
        return "id,lat,lon,data_hora_gmt,satelite\n"
    h2 = completar_historico(h, agora, baixar)
    assert len(pedidos) == 6  # do dia de 7 dias atrás até o dia de "desde"
    assert len(h2["focos"]) == 2  # o de 4 dias entrou; o de 1 h já estava nas 48 h e fica fora do preenchimento
    assert h2["desde"] == (agora - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert completar_historico(h2, agora, baixar) is h2 and len(pedidos) == 6  # não baixa de novo


def test_completar_historico_nao_marca_completo_se_um_dia_falhar():
    from fogo.main import atualizar_historico, completar_historico
    h = atualizar_historico(None, [], AGORA)
    def baixar(url):
        raise OSError("fora do ar")
    assert completar_historico(h, AGORA, baixar)["desde"] == h["desde"]
