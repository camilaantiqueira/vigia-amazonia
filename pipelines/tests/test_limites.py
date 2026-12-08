from common import limites
from common.limites import _no_poligono, na_amazonia_legal


def test_poligono_com_buraco():
    quadrado = [[[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]], [[4, 4], [6, 4], [6, 6], [4, 6], [4, 4]]]
    assert _no_poligono(2, 2, quadrado)
    assert not _no_poligono(5, 5, quadrado)  # dentro do buraco
    assert not _no_poligono(11, 5, quadrado)


def test_retangulo_quando_sem_arquivo(monkeypatch, tmp_path):
    monkeypatch.setattr(limites, "ARQUIVO", tmp_path / "nao-existe.geojson")
    limites._poligonos.cache_clear()
    assert na_amazonia_legal(-60.0, -3.1)  # Manaus
    assert not na_amazonia_legal(-46.6, -23.5)  # São Paulo
    limites._poligonos.cache_clear()
