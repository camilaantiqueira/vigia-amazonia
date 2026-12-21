"""Gera PMTiles (blocos de mapa vetoriais) a partir de um GeoDataFrame.

Um PMTiles é um arquivo único com o mapa já cortado em quadradinhos por nível de zoom.
O navegador baixa só os quadradinhos da área que aparece na tela, em vez do arquivo
inteiro: é o que deixa o mapa leve mesmo com centenas de milhares de imóveis.
Usa o GDAL que já vem com o pyogrio (driver PMTiles), sem instalar nada a mais.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def gerar_pmtiles(gdf, camada: str, zoom_min: int, zoom_max: int, opcoes: dict | None = None) -> bytes:
    """`opcoes`: opções extras do GDAL, por exemplo MAX_SIZE (tamanho máximo de cada
    quadradinho, em bytes) e SIMPLIFICATION (quanto simplificar os desenhos)."""
    import pyogrio

    g = gdf.to_crs("EPSG:4326")
    # o GDAL monta o PMTiles num banco temporário que, num estado grande, passa de vários GB.
    # PMTILES_TMP aponta para uma pasta num disco com espaço (o padrão é a pasta temporária do sistema)
    with tempfile.TemporaryDirectory(dir=os.environ.get("PMTILES_TMP") or None) as pasta:
        caminho = Path(pasta) / f"{camada}.pmtiles"
        pyogrio.write_dataframe(
            g, caminho, driver="PMTiles", layer=camada,
            # sem isto, o pyogrio grava o texto na codificação do sistema (cp1252 no Windows)
            # e o navegador, que lê UTF-8, mostra "Conserva��o"
            encoding="UTF-8",
            dataset_options={"MINZOOM": str(zoom_min), "MAXZOOM": str(zoom_max), "NAME": camada, **(opcoes or {})},
        )
        return caminho.read_bytes()
