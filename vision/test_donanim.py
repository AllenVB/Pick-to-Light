"""USB tartı köprüsü testleri: satır ayrıştırma, geçerlilik durumu ve HTTP uçları (kart gerekmez)."""
import importlib
import json

import pytest
from fastapi.testclient import TestClient

import donanim

STOK = "STOK | SOMUN=3 | CIVATA=2 | NET=172.00 g | LED=MAVI\r\n"
GECERLI = "HAM=84213 | NET_YAKLASIK=172.10 g | SALINIM=0.40 g\r\n"
GECERSIZ = "HAM=84213 | NET_YAKLASIK=160.00 g | SALINIM=9.00 g | STOK HENUZ DOGRULANMADI\r\n"


class Saat:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_stok_satiri_adetleri_ve_grami_verir():
    assert donanim.satir_coz(STOK) == {"tip": "stok", "somun": 3, "civata": 2, "gram": 172.0}


@pytest.mark.parametrize("satir,gecerli", [(GECERLI, True), (GECERSIZ, False),
                                           ("HAM=5 | STOK HENUZ DOGRULANMADI", False), ("HAM=5", False)])
def test_olcum_raporunun_gecerliligi(satir, gecerli):
    assert donanim.satir_coz(satir)["gecerli"] is gecerli


def test_bos_satir_yok_sayilir():
    assert donanim.satir_coz("  \r\n") is None


def test_gecici_kararsizliktan_sonra_gecerli_rapor_son_adetleri_onaylar():
    d = donanim.TartiDurumu(Saat())
    d.isle(STOK)
    d.isle(GECERSIZ)
    assert d.ozet()["gecerli"] is False
    d.isle(GECERLI)
    o = d.ozet()
    assert o["gecerli"] is True and (o["somun"], o["civata"]) == (3, 2)


def test_adet_gormeden_gecerli_rapor_dogrulanmis_sayilmaz():
    d = donanim.TartiDurumu(Saat())
    d.isle(GECERLI)
    assert d.ozet()["gecerli"] is False


def test_veri_kesilirse_bayat_olur():
    saat = Saat()
    d = donanim.TartiDurumu(saat)
    d.isle(STOK)
    saat.t += donanim.BAYAT_SN + 1
    assert d.ozet()["gecerli"] is False


@pytest.mark.parametrize("satir", ["DARA: iki kutu BOS olmali. Dokunmayin.", "S: kutularda YALNIZ 7 SOMUN olmali"])
def test_dara_ve_tanitim_eski_adetleri_siler(satir):
    d = donanim.TartiDurumu(Saat())
    d.isle(STOK)
    d.isle(satir)
    o = d.ozet()
    assert o["somun"] is None and o["gecerli"] is False


def test_donanim_hatasi_gecersiz_kilar():
    d = donanim.TartiDurumu(Saat())
    d.isle(STOK)
    d.isle("HX711 VERI YOK: 3V3/GND/DT32/SCK33 kontrol.")
    o = d.ozet()
    assert o["gecerli"] is False and "HX711" in o["mesaj"]


@pytest.fixture()
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("VISION_KAYNAK", "sim")
    monkeypatch.setenv("VISION_PROFIL", str(tmp_path / "profil.json"))
    monkeypatch.setenv("VISION_KAYIT_DIZINI", str(tmp_path / "kayitlar"))
    import app as uygulama
    importlib.reload(uygulama)
    donanim.tarti.sifirla()
    with TestClient(uygulama.app) as istemci:
        yield istemci
    donanim.tarti.sifirla()


def test_api_simulasyon_kapaliyken_satir_beslenemez(api, monkeypatch):
    monkeypatch.delenv("VISION_DONANIM_SIM", raising=False)
    assert api.post("/donanim/satir", json={"satirlar": [STOK]}).status_code == 404
    assert api.get("/donanim").json()["somun"] is None


def test_api_simulasyon_acikken_durum_guncellenir(api, monkeypatch):
    monkeypatch.setenv("VISION_DONANIM_SIM", "1")
    assert api.post("/donanim/satir", json={"satirlar": [STOK]}).status_code == 200
    o = api.get("/donanim").json()
    assert (o["somun"], o["civata"], o["gecerli"], o["bagli"]) == (3, 2, True, False)


def test_api_olmayan_port_ve_baglantisiz_dara_reddedilir(api):
    assert api.post("/donanim/baglan", json={"port": "COM999"}).status_code == 404
    assert api.post("/donanim/dara").status_code == 409


# ───────────── v3 kartı (JSON satırları) ─────────────

def _durum(**alanlar) -> str:
    satir = {
        "schema": 1, "type": "status", "seq": 7, "state": "ready", "selected": "civata", "stable": True,
        "weight_g": 397.0, "delta_g": 0.0, "pending_units": None, "control_mode": "manual",
        "stock": [
            {"id": "somun", "name": "M6 Somun", "bin": 1, "unit_g": 30.0, "count": 6, "capacity": 20},
            {"id": "civata", "name": "M8 Civata", "bin": 2, "unit_g": 41.0, "count": 5, "capacity": 20},
            {"id": "pil", "name": "Ince Pil", "bin": 1, "unit_g": 11.0, "count": 4, "capacity": 20},
            {"id": "jvida", "name": "J Kancali Vida", "bin": 2, "unit_g": 10.0, "count": 3, "capacity": 20},
        ],
        "message": "Hazir; uzun basarak malzemeyi secin",
    }
    satir.update(alanlar)
    return json.dumps(satir) + "\n"


ISLEM = json.dumps({"schema": 1, "type": "transaction", "seq": 9, "material_id": "civata", "units": -2,
                    "before_g": 397.0, "after_g": 315.0, "delta_g": -82.0, "old_count": 5, "new_count": 3})


def test_json_durum_satiri_kart_bilgisine_cevrilir():
    d = donanim.TartiDurumu(Saat())
    d.isle(_durum(state="pending", pending_units=-2, delta_g=-82.0))
    o = d.ozet()
    assert o["protokol"] == "json" and o["gecerli"] is True
    assert (o["somun"], o["civata"], o["gram"]) == (6, 5, 397.0)
    k = o["kart"]
    assert (k["durum"], k["secili"], k["bekleyenAdet"], k["kararli"], k["taze"]) == ("pending", "civata", -2, True, True)
    assert [u["ad"] for u in k["stok"]] == ["M6 Somun", "M8 Civata", "Ince Pil", "J Kancali Vida"]


@pytest.mark.parametrize("alanlar", [{"stable": False}, {"state": "blocked"}, {"state": "sensor_fault"}])
def test_json_kararsiz_ya_da_kilitli_olcum_gecersizdir(alanlar):
    d = donanim.TartiDurumu(Saat())
    d.isle(_durum(**alanlar))
    assert d.ozet()["gecerli"] is False


def test_json_islem_satiri_numaralanir_ve_kart_yeniden_baslasa_da_numara_artar():
    saat = Saat()
    d = donanim.TartiDurumu(saat)
    d.isle(_durum())
    d.isle(ISLEM)
    d.sifirla()                      # yeniden bağlanma
    d.isle(_durum())
    d.isle(ISLEM)
    o = d.ozet()
    assert o["sonIslemNo"] == 2
    assert [(i["no"], i["malzeme"], i["ad"], i["adet"], i["yeniAdet"]) for i in o["islemler"]] == [
        (2, "civata", "M8 Civata", -2, 3)]


def test_json_eski_veri_bayatlar():
    saat = Saat()
    d = donanim.TartiDurumu(saat)
    d.isle(_durum())
    saat.t += donanim.BAYAT_SN + 1
    o = d.ozet()
    assert o["gecerli"] is False and o["kart"]["taze"] is False


@pytest.mark.parametrize("satir", ['{"schema":1,"type":"status"', '{"schema":2,"type":"status"}', "{\"a\":1}"])
def test_bozuk_ya_da_bilinmeyen_json_durumu_bozmaz(satir):
    d = donanim.TartiDurumu(Saat())
    d.isle(_durum())
    d.isle(satir)
    assert d.ozet()["kart"]["secili"] == "civata"


def test_api_json_kartta_dara_gonderilmez(api, monkeypatch):
    monkeypatch.setenv("VISION_DONANIM_SIM", "1")
    api.post("/donanim/satir", json={"satirlar": [_durum()]})
    r = api.post("/donanim/dara")
    assert r.status_code == 409 and "T EMPTY" in r.json()["detail"]
