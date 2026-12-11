from common import limites
from common.limites import _no_poligono, no_recorte

MANAUS = (-60.0, -3.1)
FORTALEZA = (-38.5, -3.7)
SALVADOR = (-38.5, -12.97)
SAO_PAULO = (-46.6, -23.5)
PORTO_ALEGRE = (-51.2, -30.0)


def test_poligono_com_buraco():
    quadrado = [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]
    assert _no_poligono(2, 2, quadrado)
    assert not _no_poligono(5, 5, quadrado)  # dentro do buraco
    assert not _no_poligono(11, 5, quadrado)


def test_padrao_norte_nordeste(monkeypatch):
    monkeypatch.delenv("RECORTE", raising=False)
    assert no_recorte(*MANAUS)
    assert no_recorte(*FORTALEZA)
    assert no_recorte(*SALVADOR)
    assert not no_recorte(*SAO_PAULO)


def test_amazonia_legal_sem_arquivo(monkeypatch, tmp_path):
    monkeypatch.setenv("RECORTE", "amazonia_legal")
    monkeypatch.setattr(limites, "ARQUIVO", tmp_path / "nao-existe.geojson")
    limites._poligonos_amazonia.cache_clear()
    assert no_recorte(*MANAUS)
    assert not no_recorte(*FORTALEZA)
    limites._poligonos_amazonia.cache_clear()


def test_brasil(monkeypatch):
    monkeypatch.setenv("RECORTE", "brasil")
    assert no_recorte(*PORTO_ALEGRE)
