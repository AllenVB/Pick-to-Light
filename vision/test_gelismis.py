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
