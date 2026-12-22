"""
Gelişmiş görüntü işleme, üst üste nesne ayrıştırma, belirsizlik engelleme, zamansal kararlılık,
ağırlık sensörü çapraz doğrulaması ve hibrit YOLO altyapısı testleri (25 senaryo — SENTETİK).

Not: Bu testler kontrollü sentetik sahneler üzerinde çalışır; gerçek kamera performansı
gerçek donanım üzerinde ayrıca doğrulanmalıdır.
"""
from __future__ import annotations

import importlib
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import agirlik
import kaynak
import sentetik
import takip
import tanima
import yolo_hibrit

MIN = 0.5


def _depo_standart() -> tanima.ProfilDeposu:
    d = tanima.ProfilDeposu(None)
    for uid, ad, tip in ((1, "Civata", "civata"), (2, "Somun", "somun"), (3, "Rondela", "rondela"), (4, "Vida", "vida")):
        for t in range(4):
            kare = sentetik.tek_parca_ogretme_karesi(tip, 100 + t)
            d.ekle(uid, ad, tanima.ogretme_ornekleri(kare))
    return d


def _depo_gri() -> tanima.ProfilDeposu:
    """Tüm parçaların metalik gri olduğu gerçekçi profil deposu."""
    d = tanima.ProfilDeposu(None)
    for uid, ad, tip in ((1, "Civata", "civata"), (2, "Somun", "gri_somun"), (3, "Rondela", "rondela"), (4, "Vida", "vida")):
        for t in range(5):
            kare = sentetik.tek_parca_ogretme_karesi(tip, 200 + t)
            d.ekle(uid, ad, tanima.ogretme_ornekleri(kare))
    return d


@pytest.fixture(scope="module")
def depo():
    return _depo_standart()


@pytest.fixture(scope="module")
def depo_gri():
    return _depo_gri()


def _sayac(tespitler: list[tanima.Tespit]) -> dict[int | None, int]:
    s: dict[int | None, int] = {}
    for t in tespitler:
        s[t.urun_id] = s.get(t.urun_id, 0) + 1
    return s


# ── Senaryo 1–4: Tekli parçalar ──────────────────────────────────────────

@pytest.mark.parametrize("tip,beklenen_id", [
    ("civata", 1),   # 1. Tek civata
    ("somun", 2),    # 2. Tek somun
    ("vida", 4),     # 3. Tek vida
    ("rondela", 3),  # 4. Tek rondela
])
def test_01_04_tek_parcalar_dogru_taninir(depo, tip, beklenen_id):
    sahne = sentetik.sahne_olustur([sentetik.Parca(tip, 320, 240, 25)], tohum=10 + beklenen_id)
    ts = tanima.tani(sahne.kare, depo, MIN)
    assert len(ts) == 1
    assert ts[0].urun_id == beklenen_id
    assert ts[0].durum == "tanindi"
    assert ts[0].uyarilar == []


# ── Senaryo 5: Ayrı duran civata ve somun ────────────────────────────────

def test_05_ayri_duran_civata_ve_somun(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 200, 240, 15),
        sentetik.Parca("somun", 430, 240, 40),
    ], tohum=50)
    assert _sayac(tanima.tani(sahne.kare, depo, MIN)) == {1: 1, 2: 1}


# ── Senaryo 6: Üst üste duran civata ve somun ────────────────────────────

def test_06_ust_uste_civata_ve_somun_yanlis_urun_uretmez(depo, depo_gri):
    # 6a) Civata üstünde sarı somun: somun tanınır, kısmen gizlenen civata alakasız ürün sayılmaz + uyarı üretir.
    s1 = sentetik.sahne_olustur([
        sentetik.Parca("civata", 260, 240, 0),
        sentetik.Parca("somun", 300, 240, 0),
    ], tohum=61)
    t1 = tanima.tani(s1.kare, depo, MIN)
    assert any(t.urun_id == 2 for t in t1), "üstteki somun tanınmalı"
    assert all(t.urun_id in (1, 2, None) for t in t1), "alakasız ürün adı (vida/rondela) üretilmemeli"
    if any(t.urun_id is None for t in t1):
        assert tanima.sahne_uyarilari(t1), "kısmi gizlenen parça için kullanıcı uyarısı üretilmeli"

    # 6b) Somun üstünde civata: civata tanınır, alttaki gizlenen somun alakasız ürün sayılmaz.
    s2 = sentetik.sahne_olustur([
        sentetik.Parca("somun", 300, 240, 0),
        sentetik.Parca("civata", 260, 240, 0),
    ], tohum=62)
    t2 = tanima.tani(s2.kare, depo, MIN)
    assert any(t.urun_id == 1 for t in t2), "üstteki civata tanınmalı"
    assert all(t.urun_id in (1, 2, None) for t in t2)

    # 6c) Aynı metal rengi (delik civata gövdesiyle kapalı): sistem sahte tek ürün üretmez, üst üste uyarır.
    s3 = sentetik.sahne_olustur([
        sentetik.Parca("civata", 260, 240, 0),
        sentetik.Parca("gri_somun", 300, 240, 0),
    ], tohum=63)
    t3 = tanima.tani(s3.kare, depo_gri, MIN)
    assert any(t.durum == "ust_uste" for t in t3), f"üst üste uyarısı beklenirdi: {[t.sozluk() for t in t3]}"
    assert tanima.UYARI_UST_USTE in tanima.sahne_uyarilari(t3)

    # 6d) Aynı metal rengi (somun deliği görünür, civata ucuna temas/kısmi üst üste): gri somun delik-halka ayrımıyla tanınır.
    s4 = sentetik.sahne_olustur([
        sentetik.Parca("civata", 240, 240, 0),
        sentetik.Parca("gri_somun", 315, 240, 0),
    ], tohum=64)
    t4 = tanima.tani(s4.kare, depo_gri, MIN)
    assert any(t.urun_id == 2 for t in t4), f"deliği görünür gri somun tanınmalı: {[t.sozluk() for t in t4]}"
    assert all(t.urun_id in (1, 2, None) for t in t4)


# ── Senaryo 7: Çapraz duran iki civata ───────────────────────────────────

def test_07_capraz_duran_iki_civata(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 280, 220, 45),
        sentetik.Parca("civata", 280, 280, -45),
    ], tohum=70)
    ts = tanima.tani(sahne.kare, depo, MIN)
    assert _sayac(ts) == {1: 2}


# ── Senaryo 8: Üst üste duran iki somun ──────────────────────────────────

def test_08_ust_uste_duran_iki_somun(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("somun", 300, 240, 0),
        sentetik.Parca("somun", 330, 240, 15),
    ], tohum=80)
    assert _sayac(tanima.tani(sahne.kare, depo, MIN)) == {2: 2}


# ── Senaryo 9: Birbirine temas eden üç somun ─────────────────────────────

def test_09_birbirine_temas_eden_uc_somun(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("somun", 280, 240, 0),
        sentetik.Parca("somun", 318, 240, 0),
        sentetik.Parca("somun", 299, 273, 0),
    ], tohum=90)
    assert _sayac(tanima.tani(sahne.kare, depo, MIN)) == {2: 3}


# ── Senaryo 10: Üst üste duran vida ve rondela ───────────────────────────

def test_10_ust_uste_vida_ve_rondela_yanlis_urun_uretmez(depo):
    # 10a) Rondela üstünde vida: eskiden yanlışlıkla "Civata %53" üretiyordu — artık üretmemeli!
    s1 = sentetik.sahne_olustur([
        sentetik.Parca("rondela", 300, 240, 0),
        sentetik.Parca("vida", 285, 240, 0),
    ], tohum=101)
    t1 = tanima.tani(s1.kare, depo, MIN)
    assert all(t.urun_id not in (1, 2) for t in t1), f"alakasız civata/somun üretilmemeli: {[t.sozluk() for t in t1]}"

    # 10b) Vida üstünde rondela: alakasız civata/somun üretmemeli.
    s2 = sentetik.sahne_olustur([
        sentetik.Parca("vida", 280, 240, 0),
        sentetik.Parca("rondela", 300, 240, 0),
    ], tohum=102)
    t2 = tanima.tani(s2.kare, depo, MIN)
    assert all(t.urun_id not in (1, 2) for t in t2), f"alakasız civata/somun üretilmemeli: {[t.sozluk() for t in t2]}"


# ── Senaryo 11: Karışık metal parçalar ───────────────────────────────────

def test_11_karisik_metal_parcalar(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 120, 140, 20),
        sentetik.Parca("civata", 500, 140, 110),
        sentetik.Parca("somun", 260, 140, 0),
        sentetik.Parca("somun", 380, 140, 30),
        sentetik.Parca("rondela", 160, 330, 0),
        sentetik.Parca("rondela", 320, 330, 0),
        sentetik.Parca("vida", 470, 330, 45),
        sentetik.Parca("vida", 540, 330, 135),
    ], tohum=110)
    assert _sayac(tanima.tani(sahne.kare, depo, MIN)) == {1: 2, 2: 2, 3: 2, 4: 2}


# ── Senaryo 12–14: Yoğun yansıma, düşük ışık, gölge ─────────────────────

def test_12_yogun_isik_yansimasi(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 200, 240, 10),
        sentetik.Parca("somun", 340, 240, 20),
        sentetik.Parca("rondela", 470, 240, 0),
    ], tohum=120, metal=True)
    kare = sentetik.yogun_yansima(sahne.kare, tohum=121, adet=6)
    ts = tanima.tani(kare, depo, MIN)
    assert _sayac(ts).get(2, 0) == 1
    assert _sayac(ts).get(1, 0) == 1


def test_13_dusuk_isik(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 200, 240, 15),
        sentetik.Parca("somun", 420, 240, 30),
    ], tohum=130)
    kare = sentetik.dusuk_isik(sahne.kare, katsayi=0.45, tohum=131)
    assert _sayac(tanima.tani(kare, depo, MIN)) == {1: 1, 2: 1}


def test_14_golge_olusumu(depo):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 200, 240, 0),
        sentetik.Parca("somun", 400, 240, 0),
    ], tohum=140, golge=True)
    kare = sentetik.golge_bandi(sahne.kare, oran=0.35)
    assert _sayac(tanima.tani(kare, depo, MIN)) == {1: 1, 2: 1}


# ── Senaryo 15: Boş kamera görüntüsü ─────────────────────────────────────

def test_15_bos_kamera_goruntusu(depo):
    sahne = sentetik.sahne_olustur([], tohum=150)
    assert tanima.tani(sahne.kare, depo, MIN) == []


# ── Senaryo 16: Tanımlanamayan yabancı nesne ─────────────────────────────

def test_16_tanimlanamayan_yabanci_nesne(depo):
    sahne = sentetik.sahne_olustur([sentetik.Parca("yabanci", 320, 240, 20)], tohum=160)
    ts = tanima.tani(sahne.kare, depo, MIN)
    assert len(ts) == 1
    assert ts[0].urun_id is None
    assert tanima.UYARI_TANINAMADI in ts[0].uyarilar


# ── Senaryo 17: Kamera bağlantısının kesilmesi ───────────────────────────

def test_17_kamera_baglantisinin_kesilmesi(monkeypatch):
    sahte_zaman = [100.0]
    monkeypatch.setattr(kaynak.time, "time", lambda: sahte_zaman[0])
    push = kaynak.PushKaynak()
    _, jpg = cv2.imencode(".jpg", sentetik.sahne_olustur([], tohum=170).kare)
    assert push.kare_ver(jpg.tobytes()) is True
    assert push.son_kare() is not None
    # Kamera akışı kesildiğinde bayat kare döndürülmez ve sorun bildirilir.
    sahte_zaman[0] += push.BAYAT_SN + 1.0
    assert push.son_kare() is None
    assert push.sorun == "bekliyor"


# ── Senaryo 18: Kamera ve ağırlık sensörü uyuşmazlığı ───────────────────

def test_18_kamera_ve_agirlik_sensoru_uyusmazligi():
    birim = {1: 10.0, 2: 20.0}
    tek_civata = [tanima.Tespit(1, "Civata", 0.95, (100, 100, 60, 25), 1200.0)]

    # 18a) Uyumlu: 1 civata (~10 g), tartı 10.6 g -> uyumlu
    ok = agirlik.dogrula(tek_civata, olculen_gram=10.6, olcum_gecerli=True, birim_agirliklar=birim)
    assert ok.durum == "uyumlu" and ok.uyumlu is True

    # 18b) Fazla ağırlık: kamera 1 civata (10 g) görüyor ama tartı 30 g -> gizli/ek nesne uyarısı!
    fazla = agirlik.dogrula(tek_civata, olculen_gram=30.0, olcum_gecerli=True, birim_agirliklar=birim)
    assert fazla.durum == "fazla_agirlik" and fazla.uyumlu is False
    assert any("fazla" in u.lower() for u in fazla.uyarilar)

    # 18c) Eksik ağırlık: kamera 2 somun (40 g) görüyor ama tartı 18 g -> eksik ağırlık uyarısı!
    iki_somun = [tanima.Tespit(2, "Somun", 0.96, (10, 10, 40, 40), 1300.0) for _ in range(2)]
    eksik = agirlik.dogrula(iki_somun, olculen_gram=18.0, olcum_gecerli=True, birim_agirliklar=birim)
    assert eksik.durum == "eksik_agirlik" and eksik.uyumlu is False

    # 18d) Donanım bağlı değilken görüntü işleme engellenmez.
    yok = agirlik.dogrula(tek_civata, olculen_gram=None, olcum_gecerli=False, donanim_bagli=False, birim_agirliklar=birim)
    assert yok.durum == "donanim_yok" and yok.uyumlu is False

    # 18e) Bilinmeyen kamera nesnesi varken ağırlık tutsa bile kesin onay verilmez.
    belirsiz = tek_civata + [tanima.Tespit(None, None, 0.1, (200, 200, 40, 40), 800.0, durum="ust_uste")]
    b = agirlik.dogrula(belirsiz, olculen_gram=10.0, olcum_gecerli=True, birim_agirliklar=birim)
    assert b.durum == "bilinmeyen_var" and b.uyumlu is False


# ── Senaryo 19–20: Kısmen ve tamamen gizlenen nesneler ───────────────────

def test_19_kismen_gizlenen_nesneler(depo):
    # Kısmen gizlenen somun (~%60 görünür) + üstteki civata: alakasız ürün üretilmez.
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("somun", 300, 240, 0),
        sentetik.Parca("civata", 268, 240, 0),
    ], tohum=190)
    assert 0.25 < sahne.gorunurluk(0) < 0.85
    ts = tanima.tani(sahne.kare, depo, MIN)
    assert all(t.urun_id in (1, 2, None) for t in ts)


def test_20_tamamen_gizlenen_nesne_sahte_tespit_edilmez(depo):
    # Küçük vida büyük parçaların altında tamamen görünmez kaldığında sistem sahte tespit uydurmaz.
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("vida", 295, 240, 0),
        sentetik.Parca("yabanci", 310, 240, 0),
    ], tohum=200)
    assert sahne.gorunurluk(0) < 0.05
    ts = tanima.tani(sahne.kare, depo, MIN)
    # Tamamen gizlenen vida (id=4) tespit edilmiş gibi uydurulmamalı!
    assert all(t.urun_id != 4 for t in ts)


# ── Senaryo 21–22: Çift sayım engelleme ve nesnelerin kaldırılması ───────

def test_21_ayni_nesnenin_birden_fazla_sayilmasi_engellenir():
    cift = [
        tanima.Tespit(1, "Civata", 0.92, (100, 100, 60, 24), 1200.0),
        tanima.Tespit(1, "Civata", 0.81, (102, 101, 58, 23), 1180.0),   # aynı nesne (IoU > 0.85)
    ]
    temiz = tanima._tekrar_tespitleri_ele(cift)
    assert len(temiz) == 1 and temiz[0].guven == pytest.approx(0.92)


def test_22_nesnelerin_kaldirilmasi_ve_zamansal_kararlilik():
    t = takip.NesneTakipci(min_gorulme=2, max_kayip=1, pencere=5)
    somun = tanima.Tespit(2, "Somun", 0.94, (200, 200, 42, 42), 1300.0)
    sahte_tek_kare = tanima.Tespit(4, "Vida", 0.60, (400, 300, 30, 10), 350.0)

    # 1. kare: tek karelik sahte tespit hemen onaylanmaz (min_gorulme=2)
    assert t.guncelle([somun, sahte_tek_kare], min_guven=MIN, zaman=1.0) == []
    # 2. kare: gerçek somun 2. kez görüldü -> onaylandı; tek karelik sahte düştü!
    out = t.guncelle([somun], min_guven=MIN, zaman=1.2)
    assert len(out) == 1 and out[0].urun_id == 2
    # 3–4. kare: somun kaldırıldı -> en geç 2 boş karede ekrandan tamamen temizlenir!
    t.guncelle([], min_guven=MIN, zaman=1.4)
    assert t.guncelle([], min_guven=MIN, zaman=1.6) == []


# ── Senaryo 23–24: Farklı boyutlar ve farklı açılar ─────────────────────

def test_23_farkli_boyutlardaki_parcalar(depo):
    # Farklı boyuttaki aynı şekil parça tek civata profili varken yanlış türe (somun/rondela) atanmaz;
    # ayrı ürün (id=5) olarak öğretildiğinde ise küçük ve büyük civata birbirinden ayrılır.
    buyuk = sentetik.sahne_olustur([sentetik.Parca("buyuk_civata", 300, 240, 15)], tohum=230)
    ts_once = tanima.tani(buyuk.kare, depo, MIN)
    assert len(ts_once) == 1 and ts_once[0].urun_id in (1, None)

    depo2 = _depo_standart()
    for t in range(4):
        depo2.ekle(5, "BuyukCivata", tanima.ogretme_ornekleri(
            sentetik.tek_parca_ogretme_karesi("buyuk_civata", 235 + t),
        ))
    karisik_boyut = sentetik.sahne_olustur([
        sentetik.Parca("civata", 180, 240, 15),
        sentetik.Parca("buyuk_civata", 410, 240, 15),
    ], tohum=239)
    assert _sayac(tanima.tani(karisik_boyut.kare, depo2, MIN)) == {1: 1, 5: 1}


@pytest.mark.parametrize("aci", [0, 30, 60, 90, 120, 150, 215, 310])
def test_24_nesnelerin_farkli_acilarda_bulunmasi(depo, aci):
    sahne = sentetik.sahne_olustur([
        sentetik.Parca("civata", 200, 240, aci),
        sentetik.Parca("somun", 430, 240, aci),
    ], tohum=240 + aci)
    assert _sayac(tanima.tani(sahne.kare, depo, MIN)) == {1: 1, 2: 1}


# ── Senaryo 25: Arka arkaya yapılan sipariş doğrulamaları ───────────────

def test_25_arka_arkaya_siparis_dogrulamalari(depo):
    # 1. sipariş: civata bekleniyor, civata gösteriliyor -> dogru
    c_kare = sentetik.sahne_olustur([sentetik.Parca("civata", 300, 240, 10)], tohum=251).kare
    a1 = [tanima.tani(c_kare, depo, MIN) for _ in range(3)]
    k1 = tanima.dogrulama_karari(a1, 1, depo, MIN)
    assert k1["durum"] == "dogru" and k1["algilanan"]["urunId"] == 1

    # 2. sipariş: somun bekleniyor, önceki civata değil somun gösteriliyor -> dogru
    s_kare = sentetik.sahne_olustur([sentetik.Parca("somun", 320, 240, 20)], tohum=252).kare
    a2 = [tanima.tani(s_kare, depo, MIN) for _ in range(3)]
    k2 = tanima.dogrulama_karari(a2, 2, depo, MIN)
    assert k2["durum"] == "dogru" and k2["algilanan"]["urunId"] == 2

    # 3. sipariş: somun bekleniyor ama yabancı cisim var -> taninmadi (asla beklenen ürün uydurulmaz!)
    y_kare = sentetik.sahne_olustur([sentetik.Parca("yabanci", 320, 240, 0)], tohum=253).kare
    a3 = [tanima.tani(y_kare, depo, MIN) for _ in range(3)]
    k3 = tanima.dogrulama_karari(a3, 2, depo, MIN)
    assert k3["durum"] == "taninmadi"


# ── Hibrit YOLO geri dönüşü & API entegrasyonu ───────────────────────────

def test_hibrit_yolo_model_yokken_opencv_ile_calisir(depo, tmp_path):
    h = yolo_hibrit.HibritTanima(tmp_path / "olmayan_model.onnx")
    assert h.yolo_aktif is False
    assert h.durum()["mod"] == "opencv"
    assert h.durum()["egitimDurumu"] == "model_yok"
    kare = sentetik.sahne_olustur([sentetik.Parca("somun", 320, 240, 0)], tohum=300).kare
    assert [t.urun_id for t in h.tani(kare, depo, MIN)] == [2]


def test_yolo_sentetik_veri_uretici_ve_dogrulama_metrikleri(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent / "yolo"))
    import dogrula
    import veri_uret

    ds = tmp_path / "ds_sentetik"
    sayac = veri_uret.uret(ds, train=4, val=2, test=6, tohum=99)
    assert sayac == {"train": 4, "val": 2, "test": 6}
    assert (ds / "dataset.yaml").is_file()
    assert (ds / "SENTETIK_UYARI.txt").is_file()

    metrik = dogrula.degerlendir(ds, "test", kaynak_tipi="SENTETIK")
    assert metrik["kaynakTipi"] == "SENTETIK"
    assert metrik["goruntuSayisi"] == 6
    for k in ("accuracy", "precision", "recall", "f1", "adetDogrulugu", "fps", "ortIslemMs"):
        assert k in metrik


def test_api_agirlik_dogrulama_ve_hibrit_durum(monkeypatch, tmp_path):
    monkeypatch.setenv("VISION_KAYNAK", "sim")
    monkeypatch.setenv("VISION_PROFIL", str(tmp_path / "profil.json"))
    monkeypatch.setenv("VISION_KAYIT_DIZINI", str(tmp_path / "kayitlar"))
    import app as uygulama
    importlib.reload(uygulama)
    with TestClient(uygulama.app) as istemci:
        saglik = istemci.get("/saglik").json()
        assert saglik["hibrit"]["mod"] == "opencv"

        # Donanım bağlı değilken /dogrulama/agirlik 200 döner ve servisi engellemez.
        r1 = istemci.get("/dogrulama/agirlik")
        assert r1.status_code == 200 and r1.json()["durum"] == "donanim_yok"

        # Örnek tespit enjekte ederek kamera-ağırlık uyuşmazlığını API üzerinden doğrula.
        with uygulama.durum_kilidi:
            uygulama.durum["analizler"].clear()
            uygulama.durum["analizler"].append({
                "zaman": time.time(),
                "tespitler": [tanima.Tespit(1, "Civata", 0.95, (100, 100, 60, 25), 1200.0)],
            })
        r2 = istemci.post("/dogrulama/agirlik", json={
            "birimAgirliklar": {"1": 10.0}, "olculenGram": 32.0, "olcumGecerli": True,
        })
        assert r2.status_code == 200
        veri = r2.json()
        assert veri["durum"] == "fazla_agirlik" and veri["uyumlu"] is False

        # YOLO gerçek veri toplama uç noktası çalışır ve görüntü + etiket dosyası oluşturur.
        monkeypatch.setattr(uygulama, "VERI_SETI_DIZINI", tmp_path / "yolo_gercek")
        rv = istemci.post("/veri/kaydet", json={"bolum": "train"})
        assert rv.status_code == 200
        assert rv.json()["ozet"]["toplam"] == 1
        assert (tmp_path / "yolo_gercek" / "dataset.yaml").is_file()


def test_gercek_siyah_zemin_celik_somunlar_profiller_json_ile_taninir():
    """Siyah zemin üzerindeki gerçekçi çelik gri 2 somun, sarı profiller.json varken bile bilinmiyor olmamalı."""
    dosya = Path(__file__).with_name("profiller.json")
    depo_gercek = tanima.ProfilDeposu(dosya)
    if [p["urunId"] for p in depo_gercek.liste()] != [6, 7, 8]:
        pytest.skip("profiller.json özel profillerle değiştirilmiş")

    kare = np.full((480, 640, 3), (4, 4, 4), np.uint8)
    for cx, cy in ((385, 282), (470, 263)):
        kaynak._altigen(kare, (cx, cy), 27, 15, (165, 165, 170))
        cv2.circle(kare, (cx, cy), 11, (4, 4, 4), cv2.FILLED)
    ts = tanima.tani(kare, depo_gercek, MIN)
    assert len(ts) == 2
    assert all(t.urun_id == 7 for t in ts), f"somunlar tanınmalıydı: {[t.sozluk() for t in ts]}"


def test_beyaz_zemin_golge_koprulu_coklu_parcalar_tek_kutu_olmaz(depo):
    """Beyaz zeminde yumuşak gölge köprüleriyle birleşen 3 civata + 3 somun tek dev kutu olarak birleşmemeli."""
    kare = np.full((480, 640, 3), (238, 238, 238), np.uint8)
    # Parçaları birbirine bağlayan yumuşak gri gölge şeridi (fark8 ~ 35)
    cv2.rectangle(kare, (130, 180), (500, 310), (208, 208, 208), cv2.FILLED)
    kare = cv2.GaussianBlur(kare, (15, 15), 4.0)
    # Üstüne 3 civata ve 3 somun
    for x in (170, 290, 410):
        kaynak.civata(kare, x, 210, 0)
        kaynak.somun(kare, x + 20, 280, 0)
    ts = tanima.tani(kare, depo, MIN)
    assert len(ts) >= 4, f"gölge köprüleri kırılmalıydı, tek dev kutu döndü: {[t.sozluk() for t in ts]}"
    assert sum(1 for t in ts if t.urun_id == 1) >= 2
    assert sum(1 for t in ts if t.urun_id == 2) >= 2


def test_gercek_usb_kamera_3civata_3somun_ve_sabit_kalibrasyon():
    """Gerçek USB kamera görüntüsü regresyon testi: 3 civata + 3 somun = 6 ayrı nesne, gereksiz uyarı yok."""
    veri_dizin = Path(__file__).with_name("test_verisi")
    kare_6 = cv2.imread(str(veri_dizin / "gercek_3civata_3somun_siyah.jpg"))
    kare_2 = cv2.imread(str(veri_dizin / "gercek_2somun_siyah.jpg"))
    if kare_6 is None or kare_2 is None:
        pytest.skip("gerçek kamera test görüntüleri bulunamadı")

    depo_gercek = tanima.ProfilDeposu(Path(__file__).with_name("profiller.json"))
    # Siyah düz zeminde boş referans: kamera sabitken parçalar eklense de kalibrasyon geçerli kalmalı!
    bos_siyah = np.zeros_like(kare_6)
    ref, uyumlu = tanima.zemin_uyarla(kare_6, bos_siyah)
    assert uyumlu is True and ref is not None

    ts2 = tanima.tani(kare_2, depo_gercek, MIN)
    assert len(ts2) == 2 and all(t.urun_id == 7 for t in ts2)

    ts6 = tanima.tani(kare_6, depo_gercek, MIN, zemin_bgr=ref)
    assert len(ts6) == 6, f"6 ayrı nesne beklenirdi: {[t.sozluk() for t in ts6]}"
    assert sum(1 for t in ts6 if t.urun_id == 7) == 3
    if any(p["urunId"] == 1 for p in depo_gercek.liste()):
        assert sum(1 for t in ts6 if t.urun_id == 1) == 3
        assert tanima.sahne_uyarilari(ts6) == []

    # Siyah zeminde iyi aydınlatılmış metal parçalar varken hatalı "karanlik" uyarısı verilmemeli!
    assert "karanlik" not in tanima.goruntu_kalitesi(kare_2, ts2)


def test_hibrit_birlestirme_cift_sayim_yapmaz_ve_ust_uste_kume_ayirir():
    # OpenCV: 1 temiz somun + 1 üst üste civata kümesi (belirsiz)
    cv_t = [
        tanima.Tespit(7, "Somun M6", 0.95, (100, 100, 50, 50), 1900.0, durum="tanindi"),
        tanima.Tespit(None, None, 0.12, (250, 150, 90, 130), 4200.0, durum="ust_uste"),
    ]
    # YOLO: aynı somunu + üst üste 3 ayrı civatayı buluyor
    yolo_t = [
        tanima.Tespit(7, "Somun M6", 0.91, (102, 101, 48, 49), 1850.0, durum="tanindi"),
        tanima.Tespit(1, "Civata M6", 0.88, (255, 155, 28, 120), 1500.0, durum="tanindi"),
        tanima.Tespit(1, "Civata M6", 0.86, (280, 160, 28, 120), 1480.0, durum="tanindi"),
        tanima.Tespit(1, "Civata M6", 0.84, (305, 155, 28, 120), 1460.0, durum="tanindi"),
    ]
    birlesik = yolo_hibrit._hibrit_birlestir(cv_t, yolo_t)
    # Somun iki kez sayılmamalı (1 somun + 3 civata = 4 nesne)
    assert len(birlesik) == 4
    assert sum(1 for t in birlesik if t.urun_id == 7) == 1
    assert sum(1 for t in birlesik if t.urun_id == 1) == 3


def test_sizintisiz_bolumleme_benzer_kareleri_ayni_kumede_tutar(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent / "yolo"))
    import bolumle

    kaynak_d = tmp_path / "ham"
    (kaynak_d / "images" / "train").mkdir(parents=True)
    (kaynak_d / "labels" / "train").mkdir(parents=True)
    # 3 farklı sahne, her birinin 2 neredeyse özdeş karesi
    for sahne_i in range(3):
        kare = sentetik.sahne_olustur([
            sentetik.Parca("civata", 150 + sahne_i * 120, 200, sahne_i * 45),
            sentetik.Parca("somun", 450 - sahne_i * 80, 300, 0),
        ], tohum=500 + sahne_i).kare
        for kopya in range(2):
            ad = f"s{sahne_i}_k{kopya}"
            cv2.imwrite(str(kaynak_d / "images" / "train" / f"{ad}.jpg"), kare)
            (kaynak_d / "labels" / "train" / f"{ad}.txt").write_text(
                "0 0.2 0.2 0.4 0.2 0.4 0.5 0.2 0.5\n", encoding="utf-8",
            )
    cikti = tmp_path / "bolunmus"
    r = bolumle.bolumle(kaynak_d, cikti)
    assert r["grupSayisi"] == 3
    # Aynı sahnenin kopyaları (s0_k0, s0_k1) asla farklı bölümlere bölünmemeli
    for sahne_i in range(3):
        bulundugu = [
            b for b in ("train", "val", "test")
            if (cikti / "images" / b / f"s{sahne_i}_k0.jpg").exists()
            or (cikti / "images" / b / f"s{sahne_i}_k1.jpg").exists()
        ]
        assert len(bulundugu) == 1


def test_gercek_camo_iphone_3civata_3somun_temas_ve_filigran_eleme():
    """Gerçek 1280×720 iPhone/Camo görüntüsü: temas eden 2 civata + 1 tekil civata + 3 temas eden somun = 6/6, Camo filigranı elenir."""
    kare = cv2.imread(str(Path(__file__).with_name("test_verisi") / "gercek_camo_3civata_3somun_temas.jpg"))
    if kare is None:
        pytest.skip("gerçek Camo test görüntüsü bulunamadı")

    # 4:3 (640×480) kalibrasyon, 16:9 (1280×720) Camo karesiyle uyumsuz bildirilmeli.
    eski_4_3 = np.zeros((480, 640, 3), np.uint8)
    _, uyumlu_4_3 = tanima.zemin_uyarla(kare, eski_4_3)
    assert uyumlu_4_3 is False

    depo_gercek = tanima.ProfilDeposu(Path(__file__).with_name("profiller.json"))
    ts = tanima.tani(kare, depo_gercek, MIN)
    assert len(ts) == 6, f"6 ayrı nesne beklenirdi (filigran hariç): {[t.sozluk() for t in ts]}"
    assert sum(1 for t in ts if t.urun_id == 7) == 3
    if any(p["urunId"] == 1 for p in depo_gercek.liste()):
        assert sum(1 for t in ts if t.urun_id == 1) == 3
        assert tanima.sahne_uyarilari(ts) == []


def test_sam_otomatik_etiketleme_ve_onaysiz_verinin_egitime_girmemesi(tmp_path):
    import json
    import sys
    import sam_etiketleyici
    sys.path.insert(0, str(Path(__file__).resolve().parent / "yolo"))
    import bolumle

    # 1) Onaylanmamış (taslak) yapay zekâ etiketleri asla eğitim/bölümleme kümesine dahil edilmez!
    ds = tmp_path / "ds_onay"
    (ds / "images" / "train").mkdir(parents=True)
    (ds / "labels" / "train").mkdir(parents=True)
    kare = sentetik.sahne_olustur([sentetik.Parca("civata", 300, 240, 0)], tohum=700).kare
    for ad in ("onayli.jpg", "taslak.jpg"):
        cv2.imwrite(str(ds / "images" / "train" / ad), kare)
        (ds / "labels" / "train" / f"{Path(ad).stem}.txt").write_text("0 0.2 0.2 0.5 0.2 0.5 0.5 0.2 0.5\n", encoding="utf-8")
    (ds / "onaylar.json").write_text(json.dumps({"train/onayli.jpg": True, "train/taslak.jpg": False}), encoding="utf-8")

    cikti = tmp_path / "ds_cikti"
    r = bolumle.bolumle(ds, cikti)
    assert r["train"] + r["val"] + r["test"] == 1
    assert not any((cikti / "images" / b / "taslak.jpg").exists() for b in ("train", "val", "test"))

    # 2) Gerçek Camo iPhone görüntüsünde FastSAM-s otomatik etiketleme filigranı eler ve nesneleri bulur.
    camo_yol = Path(__file__).with_name("test_verisi") / "gercek_camo_3civata_3somun_temas.jpg"
    if camo_yol.is_file() and sam_etiketleyici.FASTSAM_YOL.is_file():
        camo = cv2.imread(str(camo_yol))
        depo_g = tanima.ProfilDeposu(Path(__file__).with_name("profiller.json"))
        ps = sam_etiketleyici.etiketleyici.otomatik_etiketle(camo, depo_g)
        assert 4 <= len(ps) <= 8
        # Hiçbir poligon sağ alt köşedeki Camo filigranı içinde olmamalı
        assert all(not all(pt[0] >= 0.85 and pt[1] >= 0.75 for pt in p["noktalar"]) for p in ps)


def test_gecersiz_siyah_kare_ve_gercek_siyah_zemin_ayrimi():
    import kaynak as kaynak_modulu

    # 1) Tamamen siyah / ölü sinyal / köşe filigranlı siyah kare -> geçersiz (True)
    assert kaynak_modulu.kare_gecersiz_siyah_mi(np.zeros((480, 640, 3), dtype=np.uint8)) is True
    assert kaynak_modulu.kare_gecersiz_siyah_mi(np.full((480, 640, 3), 4, dtype=np.uint8)) is True
    filigranli_siyah = np.zeros((480, 640, 3), dtype=np.uint8)
    filigranli_siyah[450:478, 595:638] = 220   # sağ alt köşede küçük Camo filigranı
    assert kaynak_modulu.kare_gecersiz_siyah_mi(filigranli_siyah) is True

    # 2) Gerçek siyah zemin üzerinde metal parçalar bulunan kamera görüntüleri -> geçerli (False)
    for ad in (
        "gercek_2somun_siyah.jpg",
        "gercek_3civata_3somun_siyah.jpg",
        "gercek_camo_3civata_3somun_temas.jpg",
    ):
        yol = Path(__file__).with_name("test_verisi") / ad
        if yol.is_file():
            kare = cv2.imread(str(yol))
            assert kaynak_modulu.kare_gecersiz_siyah_mi(kare) is False, f"{ad} geçerli siyah zemin olarak tanınmalı"


def test_veri_kaydet_siyah_donuk_ve_kopuk_kareleri_reddeder(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app as app_modulu

    monkeypatch.setattr(app_modulu, "VERI_SETI_DIZINI", tmp_path / "ds_test")

    class SahteKaynak:
        def __init__(self, kare, sorun):
            self.ad = "kamera:1"
            self._kare = kare
            self.sorun = sorun

        def son_kare(self):
            return None if self._kare is None else self._kare.copy()

        def kapat(self):
            pass

    siyah = np.zeros((480, 640, 3), dtype=np.uint8)
    normal = sentetik.sahne_olustur([sentetik.Parca("somun", 320, 240, 0)], tohum=701).kare

    with TestClient(app_modulu.app) as istemci:
        # 1) Tamamen siyah kare reddedilir ve diske hiç dosya yazılmaz
        with app_modulu.durum_kilidi:
            app_modulu.durum["kaynak"] = SahteKaynak(siyah, None)
        assert istemci.get("/saglik").json()["kameraHazir"] is False
        assert istemci.get("/saglik").json()["kameraSorunu"] == "siyah_kare"
        r1 = istemci.post("/veri/kaydet", json={"bolum": "train", "samKullan": False})
        assert r1.status_code == 422

        # 2) Donuk görüntü reddedilir
        with app_modulu.durum_kilidi:
            app_modulu.durum["kaynak"] = SahteKaynak(normal, "donuk")
        assert istemci.get("/saglik").json()["kameraHazir"] is False
        r2 = istemci.post("/veri/kaydet", json={"bolum": "train", "samKullan": False})
        assert r2.status_code == 422

        # 3) Bağlantısı kopmuş kamera reddedilir
        with app_modulu.durum_kilidi:
            app_modulu.durum["kaynak"] = SahteKaynak(None, "kopuk")
        assert istemci.get("/saglik").json()["kameraHazir"] is False
        r3 = istemci.post("/veri/kaydet", json={"bolum": "train", "samKullan": False})
        assert r3.status_code == 503

        assert not list((tmp_path / "ds_test").rglob("*.jpg")), "Geçersiz kareler asla diske kaydedilmemeli"


def test_camo_siyah_veya_donuk_karede_otomatik_yeniden_baglanir(monkeypatch):
    import time
    import kaynak as kaynak_modulu

    olaylar = {"acilis": 0, "release": 0}
    siyah = np.zeros((480, 640, 3), dtype=np.uint8)
    canli = np.full((480, 640, 3), 180, dtype=np.uint8)

    class CamoYakalama:
        def __init__(self, nesil: int):
            self.nesil = nesil
            self.acik = True
            self.sayac = 0

        def isOpened(self):
            return self.acik

        def set(self, *_args):
            return True

        def read(self):
            self.sayac += 1
            time.sleep(0.01)
            if self.nesil == 1:
                return True, siyah   # Camo kopunca sürekli siyah kare döndürür
            kare = canli.copy()
            kare[0, 0, 0] = (self.sayac % 200) + 20   # sensör gürültüsü -> canlı akış
            return True, kare

        def release(self):
            if self.acik:
                self.acik = False
                olaylar["release"] += 1

    def sahte_vc(_indeks, _arka_uc=0):
        olaylar["acilis"] += 1
        return CamoYakalama(olaylar["acilis"])

    monkeypatch.setattr(kaynak_modulu.cv2, "VideoCapture", sahte_vc)
    cam = kaynak_modulu.KameraKaynak(
        1,
        yeniden_baglanma_sn=0.02,
        siyah_yeniden_baglan_sn=0.06,
        donuk_yeniden_baglan_sn=0.2,
    )
    try:
        bitis = time.time() + 2.0
        while time.time() < bitis:
            k = cam.son_kare()
            if olaylar["acilis"] >= 2 and k is not None and not kaynak_modulu.kare_gecersiz_siyah_mi(k):
                break
            time.sleep(0.02)

        assert olaylar["acilis"] >= 2, "Siyah kare sürdüğünde Camo otomatik yeniden bağlanmalı"
        assert olaylar["release"] >= 1
        assert cam.sorun is None
    finally:
        cam.kapat()


def test_directshow_cihaz_esleme_ve_dahili_kameraya_dusmeme(monkeypatch):
    import kaynak as kaynak_modulu

    # 1) DirectShow sırası: 0 = USB HD Webcam (Dahili), 1 = Camo (Sanal / Telefon)
    sahte_kameralar = [
        {"indeks": 0, "tip": "kamera:0", "ad": "USB HD Webcam (Dahili)", "hamAd": "USB HD Webcam", "harici": False, "sanalTelefon": False, "arkaUc": "dshow"},
        {"indeks": 1, "tip": "kamera:1", "ad": "Camo (Sanal / Telefon)", "hamAd": "Camo", "harici": True, "sanalTelefon": True, "arkaUc": "dshow"},
    ]
    assert kaynak_modulu.varsayilan_kamera_indeksi(sahte_kameralar) == 1
    assert kaynak_modulu.cihaz_adina_gore_indeks("Camo", sahte_kameralar) == 1

    # 2) Yalnızca dahili ön kamera varsa varsayılan olarak seçilmez (None döner)
    sadece_dahili = [sahte_kameralar[0]]
    assert kaynak_modulu.varsayilan_kamera_indeksi(sadece_dahili) is None

    # 3) Camo geçici olarak kapalıyken kaynak_sec("kamera:1", cihaz_adi="Camo") asla kamera:0'a düşmez
    class KapaliVC:
        def isOpened(self):
            return False
        def release(self):
            pass

    monkeypatch.setattr(kaynak_modulu, "kameralari_listele", lambda **_kw: sadece_dahili)
    monkeypatch.setattr(kaynak_modulu, "_windows_dshow_kameralari", lambda: ["USB HD Webcam"])
    monkeypatch.setattr(kaynak_modulu.cv2, "VideoCapture", lambda *_a, **_kw: KapaliVC())
    k = kaynak_modulu.kaynak_sec("kamera:1", cihaz_adi="Camo")
    try:
        assert isinstance(k, kaynak_modulu.KameraKaynak)
        assert k.ad == "kamera:1"
        assert k.cihaz_adi == "Camo"
    finally:
        k.kapat()


def test_yolo_bos_kap_golge_filigran_eleme_ve_gercek_pozitif_koruma():
    import yolo_hibrit

    # 1) Boş kalibre kap/tabak üzerinde %68 güvenli hayalet tespitler -> 0 ürün
    bos_kap = np.full((720, 1280, 3), 215, dtype=np.uint8)
    cv2.circle(bos_kap, (640, 360), 260, (185, 185, 185), 8)   # tabak kenarı
    sahte_tespitler = [
        tanima.Tespit(1, "Civata M6", 0.68, (370, 310, 60, 120), 4200.0, durum="tanindi"),   # boş tabak kenarı
        tanima.Tespit(2, "Somun M6", 0.70, (1120, 590, 90, 80), 5000.0, durum="tanindi"),    # Camo filigran köşesi
        tanima.Tespit(1, "Civata M6", 0.69, (200, 120, 900, 500), 300000.0, durum="tanindi"),  # dev kap alanı
    ]
    assert yolo_hibrit._yolo_tespit_dogrula(sahte_tespitler, bos_kap, zemin_bgr=bos_kap) == []

    # 2) Yumuşak gölge / düz zemin (kalibrasyon olmadan dahi) elenir
    golge_kare = np.full((480, 640, 3), 210, dtype=np.uint8)
    cv2.ellipse(golge_kare, (320, 240), (70, 35), 0, 0, 360, (198, 198, 198), -1)
    golge_kare = cv2.GaussianBlur(golge_kare, (21, 21), 0)
    golge_t = [tanima.Tespit(1, "Civata M6", 0.67, (250, 205, 140, 70), 7200.0, durum="tanindi")]
    assert yolo_hibrit._yolo_tespit_dogrula(golge_t, golge_kare, zemin_bgr=None) == []

    # 3) Gerçek eğitilmiş best.onnx ile gerçek Camo pozitif görüntüsünde civata ve somunlar korunur
    model_yol = Path(__file__).parent / "yolo/modeller/best.onnx"
    if not model_yol.is_file():
        model_yol = Path(__file__).parent / "runs/segment/yolo/runs/pick_to_light-2/weights/best.onnx"
    camo_yol = Path(__file__).with_name("test_verisi") / "gercek_camo_3civata_3somun_temas.jpg"
    if model_yol.is_file() and camo_yol.is_file():
        hib = yolo_hibrit.HibritTanima(model_yol, guven_esik=0.50)
        depo_g = tanima.ProfilDeposu(Path(__file__).with_name("profiller.json"))
        camo_img = cv2.imread(str(camo_yol))
        ts_poz = hib.tani(camo_img, depo_g, min_guven=0.50, zemin_bgr=None)
        assert len(ts_poz) >= 3, f"Gerçek pozitif Camo görüntüsünde civata/somun korunmalı: {[t.sozluk() for t in ts_poz]}"
        # Aynı boş kalibre kapta best.onnx çalıştırıldığında 0 ürün dönmeli
        ts_neg = hib.tani(bos_kap, depo_g, min_guven=0.50, zemin_bgr=bos_kap)
        assert ts_neg == [], f"Kalibre boş kapta 0 ürün dönmeli, dönen: {[t.sozluk() for t in ts_neg]}"


def test_bolumle_sifir_poligonlu_onayli_negatifleri_dahil_eder(tmp_path):
    import json
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent / "yolo"))
    import bolumle

    ds = tmp_path / "ds_neg"
    (ds / "images" / "train").mkdir(parents=True)
    (ds / "labels" / "train").mkdir(parents=True)

    # 4 farklı pozitif + 3 farklı 0-poligonlu onaylı negatif (boş kap/tabak)
    onaylar = {}
    for i in range(4):
        kare = sentetik.sahne_olustur([sentetik.Parca("civata", 120 + i * 90, 200, i * 35)], tohum=800 + i).kare
        ad = f"poz_{i}.jpg"
        cv2.imwrite(str(ds / "images" / "train" / ad), kare)
        (ds / "labels" / "train" / f"poz_{i}.txt").write_text("0 0.2 0.2 0.4 0.2 0.4 0.4 0.2 0.4\n", encoding="utf-8")
        onaylar[f"train/{ad}"] = True

    for i in range(3):
        bos = np.full((480, 640, 3), 180 + i * 20, dtype=np.uint8)
        cv2.circle(bos, (180 + i * 110, 240), 90, (120, 120, 120), 6)
        ad = f"neg_{i}.jpg"
        cv2.imwrite(str(ds / "images" / "train" / ad), bos)
        if i < 2:
            (ds / "labels" / "train" / f"neg_{i}.txt").write_text("", encoding="utf-8")
        # i == 2 için .txt hiç yok ama onaylı -> yine de boş .txt ile dahil edilmeli
        onaylar[f"train/{ad}"] = True

    (ds / "onaylar.json").write_text(json.dumps(onaylar), encoding="utf-8")
    cikti = tmp_path / "ds_bol"
    r = bolumle.bolumle(ds, cikti)
    assert r["negatifSayisi"] == 3
    assert r["train"] + r["val"] + r["test"] == 7
    # Negatiflerin en az biri train kümesinde ve boş .txt ile yer almalı
    train_neg = [p for p in (cikti / "images" / "train").glob("neg_*.jpg")]
    assert len(train_neg) >= 1
    for p in train_neg:
        lbl = cikti / "labels" / "train" / f"{p.stem}.txt"
        assert lbl.is_file() and lbl.read_text(encoding="utf-8").strip() == ""


# ── Düşük güvenli somun kabulü (delik doğrulaması) ─────────────────────────────

def _somun_karesi(delikli: bool) -> np.ndarray:
    """Siyah zeminde (40,40)-(100,100) arasında gri altıgen gövde; istenirse ortada siyah delik."""
    kare = np.zeros((200, 200, 3), dtype=np.uint8)
    cv2.circle(kare, (70, 70), 30, (190, 190, 190), -1)
    if delikli:
        cv2.circle(kare, (70, 70), 10, (15, 15, 15), -1)
    return kare


def test_dusuk_guvenli_somun_deligi_varsa_kabul_edilir():
    kare = _somun_karesi(delikli=True)
    t = [tanima.Tespit(7, "Somun M6", 0.35, (40, 40, 60, 60), 2800.0, durum="tanindi")]

    kalan = yolo_hibrit._guvene_gore_suz(t, kare, esik=0.65)

    assert len(kalan) == 1


def test_dusuk_guvenli_somun_deliksizse_ve_dusuk_guvenli_civata_elenir():
    kare = _somun_karesi(delikli=False)
    t = [
        tanima.Tespit(7, "Somun M6", 0.35, (40, 40, 60, 60), 2800.0, durum="tanindi"),
        tanima.Tespit(6, "Civata M6", 0.30, (120, 20, 30, 150), 3000.0, durum="tanindi"),   # civata alt sınırının altında
        tanima.Tespit(6, "Civata M6", 0.50, (120, 20, 40, 50), 1500.0, durum="tanindi"),    # kısa: civata şekli değil
    ]

    assert yolo_hibrit._guvene_gore_suz(t, kare, esik=0.65) == []


def test_dusuk_guvenli_uzun_civata_kabul_edilir():
    kare = _somun_karesi(delikli=False)
    civata = tanima.Tespit(6, "Civata M6", 0.44, (120, 20, 40, 150), 3000.0, durum="tanindi")

    assert yolo_hibrit._guvene_gore_suz([civata], kare, esik=0.65) == [civata]


def test_dusuk_guvenli_somun_uzun_kutuda_ya_da_baska_tespitin_icindeyse_elenir():
    kare = _somun_karesi(delikli=True)
    uzun = tanima.Tespit(7, "Somun M6", 0.32, (40, 40, 127, 60), 5000.0, durum="tanindi")   # iki somunu tek kutuya alan
    kanca = tanima.Tespit(6, "Civata M6", 0.72, (20, 20, 120, 100), 3500.0, durum="tanindi")
    halka = tanima.Tespit(7, "Somun M6", 0.39, (40, 40, 60, 60), 2800.0, durum="tanindi")   # kancalı vidanın halkası

    kalan = yolo_hibrit._guvene_gore_suz([uzun, kanca, halka], kare, esik=0.65)

    assert kalan == [kanca]


def test_esigi_gecen_tespitler_delik_kontrolu_olmadan_kalir():
    kare = _somun_karesi(delikli=False)
    t = [tanima.Tespit(7, "Somun M6", 0.90, (40, 40, 60, 60), 2800.0, durum="tanindi")]

    assert yolo_hibrit._guvene_gore_suz(t, kare, esik=0.65) == t


def test_deligi_kap_renginde_somun_emin_olunan_somunla_ayni_boydaysa_kabul_edilir():
    kare = _somun_karesi(delikli=False)
    emin = tanima.Tespit(7, "Somun M6", 0.80, (120, 120, 58, 60), 2700.0, durum="tanindi")
    es_boy = tanima.Tespit(7, "Somun M6", 0.45, (40, 40, 60, 60), 2800.0, durum="tanindi")
    kucuk = tanima.Tespit(7, "Somun M6", 0.45, (150, 20, 25, 25), 500.0, durum="tanindi")   # ör. civata başı

    assert yolo_hibrit._guvene_gore_suz([emin, es_boy, kucuk], kare, esik=0.65) == [emin, es_boy]


def test_ayni_civatanin_ikinci_tespiti_ayri_civata_sayilmaz_komsusu_sayilir():
    kare = np.zeros((400, 400, 3), dtype=np.uint8)
    birinci = tanima.Tespit(6, "Civata M6", 0.58, (100, 40, 60, 300), 15000.0, durum="tanindi")
    kopya = tanima.Tespit(6, "Civata M6", 0.44, (95, 45, 45, 240), 9000.0, durum="tanindi")
    komsu = tanima.Tespit(6, "Civata M6", 0.42, (170, 40, 60, 300), 15000.0, durum="tanindi")

    assert yolo_hibrit._guvene_gore_suz([birinci, kopya, komsu], kare, esik=0.65) == [birinci, komsu]


def test_tek_basina_deligi_kap_renginde_somun_delik_kenarindan_taninir():
    kare = np.full((200, 200, 3), 190, dtype=np.uint8)
    cv2.circle(kare, (70, 70), 30, (175, 175, 175), -1)
    cv2.circle(kare, (70, 70), 15, (190, 190, 190), -1)   # delikten kap görünüyor
    cv2.circle(kare, (70, 70), 15, (90, 90, 90), 2)       # deliğin gölgeli kenarı
    somun = tanima.Tespit(7, "Somun M6", 0.52, (40, 40, 60, 60), 2800.0, durum="tanindi")

    assert yolo_hibrit._guvene_gore_suz([somun], kare, esik=0.65) == [somun]
