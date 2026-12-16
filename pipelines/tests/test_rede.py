import sys

from common import rede


def test_linux_usa_lista_do_sistema(monkeypatch, tmp_path):
    lista = tmp_path / "ca.crt"
    lista.write_text("x")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(rede, "LISTAS_LINUX", (str(tmp_path / "nao_existe"), str(lista)))
    for v in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        monkeypatch.setenv(v, "x")   # garante que o valor original volta no fim do teste
        monkeypatch.delenv(v)
    rede.usar_certificados_do_sistema()
    import os
    assert os.environ["REQUESTS_CA_BUNDLE"] == str(lista)


def test_linux_respeita_escolha_manual(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/minha/lista.pem")
    rede.usar_certificados_do_sistema()
    import os
    assert os.environ["REQUESTS_CA_BUNDLE"] == "/minha/lista.pem"
