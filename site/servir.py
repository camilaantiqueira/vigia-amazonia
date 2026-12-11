"""Servidor local para testar o mapa com PMTiles.

O `python -m http.server` não entende pedidos de "pedaço de arquivo" (HTTP Range),
e o PMTiles depende disso para baixar só os blocos da área visível. Este servidor
é o mesmo, com suporte a Range. Só para uso local: na nuvem, quem serve é o R2.

Rodar na raiz do repositório:  python site/servir.py
e abrir  http://localhost:8000/site/prototipo/
"""
from __future__ import annotations

import os
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


class ComRange(SimpleHTTPRequestHandler):
    def send_head(self):
        faixa = self.headers.get("Range")
        if not faixa:
            return super().send_head()
        caminho = self.translate_path(self.path)
        if not os.path.isfile(caminho):
            return super().send_head()
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", faixa.strip())
        tamanho = os.path.getsize(caminho)
        if not m or (m.group(1) == "" and m.group(2) == ""):
            self.send_error(416, "Range inválido")
            return None
        if m.group(1) == "":  # últimos N bytes
            inicio, fim = max(0, tamanho - int(m.group(2))), tamanho - 1
        else:
            inicio = int(m.group(1))
            fim = min(int(m.group(2)) if m.group(2) else tamanho - 1, tamanho - 1)
        if inicio >= tamanho or inicio > fim:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{tamanho}")
            self.end_headers()
            return None
        f = open(caminho, "rb")
        f.seek(inicio)
        self._resto = fim - inicio + 1
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(caminho))
        self.send_header("Content-Range", f"bytes {inicio}-{fim}/{tamanho}")
        self.send_header("Content-Length", str(self._resto))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        return f

    def copyfile(self, origem, destino):
        resto = getattr(self, "_resto", None)
        if resto is None:
            return super().copyfile(origem, destino)
        while resto > 0:
            bloco = origem.read(min(1 << 16, resto))
            if not bloco:
                break
            destino.write(bloco)
            resto -= len(bloco)
        self._resto = None

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")  # sempre a versão mais nova dos arquivos
        super().end_headers()


if __name__ == "__main__":
    porta = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    servidor = ThreadingHTTPServer(("127.0.0.1", porta), partial(ComRange, directory=str(RAIZ)))
    print(f"Mapa em http://localhost:{porta}/site/prototipo/  (Ctrl+C para parar)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
