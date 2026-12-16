from common import enviar_r2 as e


class FalsoS3:
    """Faz de conta que é o R2: guarda chave -> metadados."""

    def __init__(self):
        self.objs, self.envios = {}, []

    def head_object(self, Bucket, Key):
        if Key not in self.objs:
            raise KeyError(Key)
        return {"Metadata": self.objs[Key]["Metadata"]}

    def upload_file(self, caminho, bucket, chave, ExtraArgs):
        self.objs[chave] = ExtraArgs
        self.envios.append(chave)


def test_envia_so_o_que_mudou(tmp_path):
    (tmp_path / "fogo").mkdir()
    (tmp_path / "territorios" / "car").mkdir(parents=True)
    (tmp_path / "fogo" / "focos_48h.geojson").write_text("{}")
    (tmp_path / "territorios" / "car" / "PA.pmtiles").write_bytes(b"PMTiles")
    s3 = FalsoS3()

    r = e.enviar(tmp_path, s3, "vigia-mapas", pular=())
    assert r["enviados"] == 2
    assert s3.objs["fogo/focos_48h.geojson"]["CacheControl"] == "public, max-age=300"
    assert s3.objs["territorios/car/PA.pmtiles"]["ContentType"] == "application/vnd.pmtiles"
    assert s3.objs["territorios/car/PA.pmtiles"]["CacheControl"] == "public, max-age=3600"

    r = e.enviar(tmp_path, s3, "vigia-mapas", pular=())          # nada mudou
    assert r == {"enviados": 0, "sem_mudanca": 2, "pulados_da_nuvem": 0, "mb_enviados": 0.0}

    (tmp_path / "fogo" / "focos_48h.geojson").write_text('{"novo":1}')
    r = e.enviar(tmp_path, s3, "vigia-mapas", pular=())
    assert r["enviados"] == 1 and s3.envios[-1] == "fogo/focos_48h.geojson"


def test_simular_nao_envia(tmp_path):
    (tmp_path / "a.json").write_text("{}")
    s3 = FalsoS3()
    assert e.enviar(tmp_path, s3, "b", simular=True)["enviados"] == 1
    assert s3.envios == []


def test_por_padrao_nao_envia_o_que_vem_da_nuvem(tmp_path):
    for c in ("fogo/focos_48h.geojson", "incendios/incendios.geojson", "territorios/car/estados.json"):
        (tmp_path / c).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / c).write_text("{}")
    s3 = FalsoS3()
    r = e.enviar(tmp_path, s3, "vigia-mapas")
    assert s3.envios == ["territorios/car/estados.json"]
    assert r["pulados_da_nuvem"] == 2
