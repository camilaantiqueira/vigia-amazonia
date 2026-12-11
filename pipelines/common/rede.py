"""Ajustes de rede comuns a todos os pipelines."""
from __future__ import annotations

import logging
import sys

log = logging.getLogger("rede")


def usar_certificados_do_sistema() -> None:
    """No Windows e no macOS, confere os certificados HTTPS com o repositório do sistema.

    Alguns sites do governo (ex.: GeoServer da Funai) não enviam o certificado
    intermediário completo. O navegador e o Windows completam a cadeia sozinhos,
    mas o Python, por padrão, usa só a lista própria (certifi) e recusa a conexão
    com CERTIFICATE_VERIFY_FAILED. O pacote truststore faz o Python usar a
    verificação do sistema. A verificação continua ligada: nada é aceito sem
    certificado válido.
    """
    if sys.platform not in ("win32", "darwin"):
        return
    try:
        import truststore
    except ImportError:
        log.debug("truststore não instalado; usando certifi")
        return
    truststore.inject_into_ssl()
