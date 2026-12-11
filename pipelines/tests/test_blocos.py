"""PMTiles com acentos corretos, mesmo num sistema que não usa UTF-8 (como o Windows)."""
import gzip
import os
import subprocess
import sys
import textwrap


def test_acentos_em_utf8_com_sistema_nao_utf8(tmp_path):
    script = textwrap.dedent(f"""
        import geopandas as gpd
        from shapely.geometry import box
        from common.blocos import gerar_pmtiles
        g = gpd.GeoDataFrame({{"tipo": ["Unidade de Conserva\\u00e7\\u00e3o"]}}, geometry=[box(-52, -6, -51, -5)], crs="EPSG:4326")
        open(r"{tmp_path / 'uc.pmtiles'}", "wb").write(gerar_pmtiles(g, "uc", 3, 6))
    """)
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0"}
    subprocess.run([sys.executable, "-X", "utf8=0", "-c", script], check=True, env=env, cwd=os.getcwd())
    bruto = (tmp_path / "uc.pmtiles").read_bytes()
    blocos = b"".join(gzip.decompress(bruto[i:]) for i in [bruto.find(b"\x1f\x8b")] if i >= 0)
    assert "Conservação".encode("utf-8") in blocos
