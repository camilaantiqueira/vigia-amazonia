"""Ajustes de rede comuns a todos os pipelines."""
from __future__ import annotations

import logging
import sys

log = logging.getLogger("rede")


def usar_certificados_do_sistema() -> None:
    """Confere os certificados HTTPS com o repositório do sistema operacional.

    Alguns sites do governo (ex.: GeoServer da Funai) não enviam o certificado
    intermediário completo. O navegador e o Windows completam a cadeia sozinhos,
    mas o Python, por padrão, usa só a lista própria (certifi) e recusa a conexão
    com CERTIFICATE_VERIFY_FAILED. O pacote truststore faz o Python usar a
    verificação do sistema. A verificação continua ligada: nada é aceito sem
    certificado válido.

    No Linux não há busca automática do intermediário: ele é instalado uma vez no
    sistema (/usr/local/share/ca-certificates + update-ca-certificates) e aqui o
    Python passa a usar a lista do sistema, que o inclui.
    """
    if sys.platform.startswith("linux"):
        _linux_usa_certificados_do_sistema()
        return
    if sys.platform not in ("win32", "darwin"):
        return
    try:
        import truststore
    except ImportError:
        log.debug("truststore não instalado; usando certifi")
        return
    truststore.inject_into_ssl()


LISTAS_LINUX = ("/etc/ssl/certs/ca-certificates.crt",  # Debian e Ubuntu (e a imagem da nuvem)
                "/etc/pki/tls/certs/ca-bundle.crt")     # Fedora e parecidos


def _linux_usa_certificados_do_sistema() -> None:
    """Faz o requests usar a lista de certificados do Linux (sem mexer se já foi escolhida)."""
    import os

    if os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE"):
        return
    for lista in LISTAS_LINUX:
        if os.path.isfile(lista):
            os.environ["REQUESTS_CA_BUNDLE"] = lista
            log.debug("usando os certificados do sistema: %s", lista)
            return
