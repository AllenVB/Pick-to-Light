"""Pil ve kancalı vidanın renk/şekille tanınması (renkli.py)."""
import cv2
import numpy as np

import renkli
import tanima

SARI = (30, 190, 215)      # BGR
GRI = (120, 122, 125)


def _zemin(renk=(205, 208, 210)) -> np.ndarray:
    return np.full((480, 640, 3), renk, np.uint8)


def _pil(kare, x, y, en=30):
    cv2.rectangle(kare, (x, y), (x + en, y + int(en * 3.5)), SARI, -1)


def _kanca(kare, x, y):
    cv2.ellipse(kare, (x, y), (35, 35), 0, -180, 90, SARI, 10)
    cv2.line(kare, (x, y + 35), (x, y + 140), SARI, 10)


def _adlar(kare):
    return sorted(t.urun_adi for t in renkli.tani(kare))


def test_pil_ve_kanca_ayni_karede_ayirt_edilir():
    kare = _zemin()
    _pil(kare, 100, 100)
    _kanca(kare, 400, 150)
    assert _adlar(kare) == ["Kancalı Vida", "Pil"]


def test_yan_yana_degen_piller_tek_tek_sayilir():
    for adet in (2, 3):
        kare = _zemin()
        for i in range(adet):
            _pil(kare, 200 + i * 31, 150)
        assert _adlar(kare) == ["Pil"] * adet


def test_gri_parca_ve_bos_zemin_sari_isikta_bile_sayilmaz():
    for zemin in ((205, 208, 210), (150, 185, 200), (225, 200, 205)):
        kare = _zemin(zemin)
        assert renkli.tani(kare) == []
        cv2.rectangle(kare, (200, 150), (225, 260), GRI, -1)
        assert renkli.tani(kare) == []


def test_kare_kenarinda_yarim_gorunen_pil_sayilmaz():
    kare = _zemin()
    _pil(kare, -10, 100, en=40)
    assert renkli.tani(kare) == []


def test_kutu_ve_poligon_ozgun_kare_olceginde_doner():
    kare = _zemin()
    _pil(kare, 100, 100)
    buyuk = cv2.resize(kare, (1280, 960), interpolation=cv2.INTER_NEAREST)
    (tespit,) = renkli.tani(buyuk)
    x, y, w, h = tespit.kutu
    assert abs(x - 200) <= 6 and abs(y - 200) <= 6 and abs(w - 60) <= 10 and abs(h - 210) <= 12


def _tespit(ad, kutu):
    x, y, w, h = kutu
    return tanima.Tespit(1, ad, 0.9, kutu, w * h, poligon=[[x, y], [x + w, y], [x + w, y + h], [x, y + h]])


def test_ayni_yerdeki_yolo_tespiti_atilir_komsu_parca_kalir():
    pil = _tespit("Pil", (100, 100, 30, 105))
    sonuc = renkli.birlestir([_tespit("Civata", (98, 98, 34, 108)), _tespit("Somun", (200, 100, 30, 30))], [pil])
    assert [t.urun_adi for t in sonuc] == ["Somun", "Pil"]


def test_kancanin_kutusuna_giren_ama_degmeyen_somun_korunur():
    kare = _zemin()
    _kanca(kare, 300, 150)
    kancalar = renkli.tani(kare)
    assert len(kancalar) == 1
    somun = _tespit("Somun", (kancalar[0].kutu[0] + 2, 230, 24, 24))
    assert somun in renkli.birlestir([somun], kancalar)


class _Depo:
    def __init__(self, profiller):
        self._p = profiller

    def liste(self):
        return self._p


def test_urun_kimligi_ayni_adli_profilden_alinir():
    urunler = renkli.urunleri_coz(_Depo([{"urunId": 3, "ad": "Pil", "ornekSayisi": 5}]))
    assert urunler["pil"] == (3, "Pil")
    assert urunler["kanca"] == renkli.URUNLER["kanca"]
