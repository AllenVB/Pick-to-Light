"""Üst üste binen ürünlerin kamera + tartı ile sayılması (birlesik.py)."""
import pytest

from birlesik import Birim, BirlesikSayim

CIV, SOM, PIL, KANCA = 6, 7, 10, 11
BIRIM = {CIV: Birim("Civata M6", 41), SOM: Birim("Somun M6", 30), PIL: Birim("Pil", 11), KANCA: Birim("Kancalı Vida", 10)}
KAYMA = -2.7   # gerçek kartta ölçülen sıfır kayması


def agirlik(**adet):
    return sum({"civ": 41, "som": 30, "pil": 11, "kanca": 10}[k] * n for k, n in adet.items()) + KAYMA


def test_gorunenler_tartiyla_uyusuyorsa_sayim_gorunenlerdir():
    s = BirlesikSayim().say({CIV: 4, SOM: 4}, 281.3, BIRIM)
    assert (s.durum, s.adetler, s.gizli) == ("uyumlu", {CIV: 4, SOM: 4}, {})


def test_urunler_ust_uste_konunca_agirlik_degismedigi_icin_sayim_korunur():
    b = BirlesikSayim()
    b.say({CIV: 4, SOM: 4, PIL: 2, KANCA: 2}, agirlik(civ=4, som=4, pil=2, kanca=2), BIRIM)
    s = b.say({CIV: 3, SOM: 2, PIL: 1, KANCA: 1}, agirlik(civ=4, som=4, pil=2, kanca=2), BIRIM)
    assert s.durum == "tamamlandi"
    assert s.adetler == {CIV: 4, SOM: 4, PIL: 2, KANCA: 2}
    assert s.gizli == {CIV: 1, SOM: 2, PIL: 1, KANCA: 1}


def test_yigindan_urun_alininca_dogru_urun_eksilir_alttaki_ortaya_cikinca_sayim_bozulmaz():
    b = BirlesikSayim()
    b.say({SOM: 6, CIV: 2}, agirlik(som=6, civ=2), BIRIM)
    b.say({SOM: 4, CIV: 2}, agirlik(som=6, civ=2), BIRIM)
    # Üstten 2 somun alındı, alttakiler göründü: kamera hâlâ 4 görüyor.
    s = b.say({SOM: 4, CIV: 2}, agirlik(som=4, civ=2), BIRIM)
    assert s.adetler == {SOM: 4, CIV: 2}
    s = b.say({SOM: 2, CIV: 1}, agirlik(som=4, civ=1), BIRIM)
    assert s.adetler == {SOM: 4, CIV: 1}


@pytest.mark.parametrize("gorunen, gercek", [
    ({SOM: 3}, dict(som=5)),
    ({CIV: 3, SOM: 4}, dict(civ=4, som=4)),
    ({CIV: 2}, dict(civ=5)),
])
def test_onceki_sayim_yokken_gizli_parca_gorunen_urunlerden_tamamlanir(gorunen, gercek):
    s = BirlesikSayim().say(gorunen, agirlik(**gercek), BIRIM)
    assert s.durum == "tamamlandi"
    assert s.adetler == {{"civ": CIV, "som": SOM}[k]: n for k, n in gercek.items()}


def test_pil_mi_kanca_mi_ayirt_edilemiyorsa_sayi_uydurulmaz():
    s = BirlesikSayim().say({PIL: 2, KANCA: 2}, agirlik(pil=3, kanca=2), BIRIM)
    assert (s.durum, s.adetler) == ("belirsiz", {PIL: 2, KANCA: 2})


def test_kamera_tartidan_fazla_goruyorsa_ya_da_tarti_yoksa_kamera_sayimi_degismez():
    b = BirlesikSayim()
    assert b.say({SOM: 5}, agirlik(som=3), BIRIM).durum == "tutarsiz"
    assert b.say({SOM: 5}, None, BIRIM).adetler == {SOM: 5}
    assert b.say({SOM: 5, 99: 1}, 500.0, BIRIM).durum == "tartisiz"


def test_bilinmeyen_agirlik_hicbir_bilesime_uymuyorsa_belirsizdir():
    assert BirlesikSayim().say({CIV: 1}, 41 + 6, BIRIM).durum == "belirsiz"


def test_kaplar_bosaltilip_baska_urun_konunca_eski_sayima_takilmaz():
    b = BirlesikSayim()
    b.say({SOM: 4}, agirlik(som=4), BIRIM)
    s = b.say({CIV: 3}, agirlik(civ=5), BIRIM)
    assert s.adetler == {CIV: 5}


class _SahteTarti:
    def __init__(self, gram, kararli=True):
        self.gram, self.kararli = gram, kararli

    def ozet(self):
        return {"gram": self.gram, "kart": {"taze": True, "kararli": self.kararli, "stok": [
            {"id": "nut", "ad": "M6 Somun", "adet": 4, "birimG": 30.0},
            {"id": "bolt", "ad": "M8 Civata", "adet": 4, "birimG": 41.0},
            {"id": "battery", "ad": "İnce Pil", "adet": 5, "birimG": 11.0},
            {"id": "hook_screw", "ad": "J Kancali Vida", "adet": 9, "birimG": 10.0}]}}


@pytest.fixture
def servis(monkeypatch):
    import app
    monkeypatch.setattr(app, "birlesik_sayim", BirlesikSayim())
    monkeypatch.setattr(type(app.donanim.baglanti), "bagli", property(lambda _: True))
    kimlikler = {b.ad.split()[0].lower(): u for u, b in app._tarti_birimleri(_SahteTarti(0).ozet()["kart"]).items()}

    def say(gorunen, gram, kamera_kararli=True, tarti_kararli=True, sanal=False):
        monkeypatch.setattr(app.donanim, "tarti", _SahteTarti(gram, tarti_kararli))
        return app._tartiyla_tamamla({kimlikler[k]: n for k, n in gorunen.items()}, kamera_kararli, sanal)
    return say, kimlikler


def test_kart_adlari_dort_urune_de_baglanir(servis):
    assert set(servis[1]) == {"civata", "somun", "pil", "kancalı"}


def test_kamera_oynasa_da_agirlik_aciklayinca_sayim_kararlidir(servis):
    say, k = servis
    s, kararli = say({"somun": 3}, 5 * 30 - 2.7, kamera_kararli=False)
    assert kararli and s.adetler == {k["somun"]: 5}


def test_tarti_oturmadan_sayim_kararli_sayilmaz_sanal_sahnede_tarti_karismaz(servis):
    say, k = servis
    assert say({"somun": 3}, 150.0, tarti_kararli=False)[1] is False
    s, kararli = say({"somun": 3}, 150.0, sanal=True)
    assert kararli and s.adetler == {k["somun"]: 3}


@pytest.mark.parametrize("gorunen, gram", [
    ({CIV: 4, SOM: 4}, 281.2), ({CIV: 1, KANCA: 1}, 47.3), ({SOM: 1, PIL: 5, KANCA: 1}, 92.0),
    ({CIV: 1, SOM: 1, PIL: 2, KANCA: 2}, 110.6), ({CIV: 2, SOM: 4}, 199.8), ({CIV: 1, SOM: 4}, 159.0),
])
def test_gercek_karttan_okunan_agirliklar_uyumlu_sayilir(gorunen, gram):
    assert BirlesikSayim().say(gorunen, gram, BIRIM).durum == "uyumlu"


def test_tek_hafif_parca_gizliyse_de_fark_edilir():
    s = BirlesikSayim().say({CIV: 1, KANCA: 1}, 47.3 + 11, BIRIM)
    assert s.durum == "tamamlandi" and s.gizli == {KANCA: 1}
