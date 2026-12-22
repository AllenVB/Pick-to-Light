"""
Sarı renkli ürünlerin (Pil, Kancalı Vida) renk ve şekille tanınması.

YOLO modeli yalnızca gri metal civata/somunla eğitildi; pil ve kancalı vidayı bilmez. Bu iki ürün zeminden
ve diğer parçalardan belirgin biçimde sarıdır, birbirinden de şekliyle ayrılır:
- Pil: dolu dikdörtgen. Sarı gövdenin boyu eninin yaklaşık 3,5 katıdır (üç ayrı kamera düzeninde ölçüldü).
- Kancalı vida: içi boş, kıvrık çubuk; dışbükey zarfının yarısından azını doldurur.

Sarılık mutlak renge değil çevredeki zemine göre ölçülür (Lab b*), böylece sarı ya da mor ortam ışığı
civatayı "sarı" göstermez.
"""
from __future__ import annotations

import logging
import os

import cv2
import numpy as np

import tanima

log = logging.getLogger(__name__)

CALISMA_GENISLIGI = 640
# Bölgenin sınırı düşük eşikle çizilir ama içinde yeterince güçlü sarı olmalıdır.
SARI_ALT_ESIK = 10.0
SARI_UST_ESIK = 16.0
# Bölgenin güçlü sarı oranı. Ölçülen: pil ≥0,87; kanca ≥0,13 (metali soluktur, ayrımı şekli yapar);
# sarı/turuncu desenli kâse ve yansımalar ≤0,59.
PIL_ASGARI_GUCLU_ORAN = 0.72
KANCA_ASGARI_GUCLU_ORAN = 0.08
ASGARI_ALAN = 350
AZAMI_ALAN_ORANI = 0.25

PIL_ASGARI_DOLULUK = 0.88
PIL_EN_BOY = 3.5
PIL_EN_BOY_ARALIGI = (2.6, 4.8)
KANCA_DOLULUK_ARALIGI = (0.12, 0.62)
KANCA_ASGARI_KISA_KENAR_ORANI = 3.0


def _urunleri_oku() -> dict[str, tuple[int, str]]:
    """Ürün kimlikleri: VISION_PIL_URUN_ID / VISION_KANCA_URUN_ID ile değiştirilebilir, 0 ürünü kapatır."""
    varsayilan = {"pil": ("VISION_PIL_URUN_ID", 10, "Pil"), "kanca": ("VISION_KANCA_URUN_ID", 11, "Kancalı Vida")}
    sonuc: dict[str, tuple[int, str]] = {}
    for anahtar, (degisken, kimlik, ad) in varsayilan.items():
        try:
            deger = int(os.environ.get(degisken, "") or kimlik)
        except ValueError:
            log.warning("%s sayı değil; varsayılan ürün kimliği %d kullanılıyor.", degisken, kimlik)
            deger = kimlik
        if deger > 0:
            sonuc[anahtar] = (deger, ad)
    return sonuc


URUNLER = _urunleri_oku()


def urunleri_coz(depo: tanima.ProfilDeposu | None) -> dict[str, tuple[int, str]]:
    """Aynı adla öğretilmiş profil varsa kimlik ondan alınır (her veritabanında ürün numarası aynı değildir)."""
    urunler = dict(URUNLER)
    if depo is None:
        return urunler
    profiller = sorted(depo.liste(), key=lambda p: int(p.get("ornekSayisi", 0) or 0), reverse=True)
    for anahtar in urunler:
        for p in profiller:
            if str(p.get("ad", "")).lower().startswith(anahtar):
                urunler[anahtar] = (int(p["urunId"]), str(p["ad"]))
                break
    return urunler


def _sari_maske(kare: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Zemine göre sarı bölgelerin maskesi ve sarılık farkı haritası."""
    yum = cv2.GaussianBlur(kare, (5, 5), 0)
    b = cv2.cvtColor(yum, cv2.COLOR_BGR2LAB)[..., 2]
    kucuk = cv2.resize(b, (160, max(1, round(160 * kare.shape[0] / kare.shape[1]))), interpolation=cv2.INTER_AREA)
    zemin = cv2.resize(cv2.medianBlur(kucuk, 61), (kare.shape[1], kare.shape[0])).astype(np.float32)
    fark = b.astype(np.float32) - zemin
    # Aşırı pozlanmış beyaz renksizdir: mor ışıkta zemine göre "sarı" görünür, ürün değildir.
    fark[yum.min(axis=2) >= 225] = 0
    maske = (fark > SARI_ALT_ESIK).astype(np.uint8)
    maske = cv2.morphologyEx(maske, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    return cv2.morphologyEx(maske, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), fark


def _pil_sayisi(uzun: float, kisa: float) -> int:
    """Dolu dikdörtgen kaç pil: tek pil ya da yan yana değen 2–3 pil; uymuyorsa 0."""
    if PIL_EN_BOY_ARALIGI[0] <= uzun / kisa <= PIL_EN_BOY_ARALIGI[1]:
        return 1
    for adet in (2, 3):
        if abs(uzun / kisa * adet / PIL_EN_BOY - 1) <= 0.15:
            return adet
    return 0


def _dilimle(dikdortgen, adet: int) -> list[np.ndarray]:
    """Yan yana değen pillerin dikdörtgenini kısa kenar boyunca eşit parçalara böler."""
    (cx, cy), (w, h), aci = dikdortgen
    yatay = w <= h
    boy = w if yatay else h
    r = np.deg2rad(aci if yatay else aci + 90)
    eksen = np.array([np.cos(r), np.sin(r)])
    parcalar = []
    for i in range(adet):
        m = np.array([cx, cy]) + eksen * boy * ((i + 0.5) / adet - 0.5)
        olcu = (w / adet, h) if yatay else (w, h / adet)
        parcalar.append(cv2.boxPoints(((float(m[0]), float(m[1])), olcu, aci)))
    return parcalar


def tani(kare_bgr: np.ndarray, urunler: dict[str, tuple[int, str]] | None = None) -> list[tanima.Tespit]:
    """Karedeki pil ve kancalı vidaları döndürür. Kare kenarına değen (yarım görünen) nesne sayılmaz."""
    urunler = URUNLER if urunler is None else urunler
    if not urunler or kare_bgr is None or kare_bgr.size == 0:
        return []
    olcek = CALISMA_GENISLIGI / kare_bgr.shape[1]
    kare = cv2.resize(kare_bgr, None, fx=olcek, fy=olcek, interpolation=cv2.INTER_AREA)
    yuk, gen = kare.shape[:2]
    maske, fark = _sari_maske(kare)

    tespitler: list[tanima.Tespit] = []

    def ekle(anahtar: str, noktalar: np.ndarray, alan: float, guven: float) -> None:
        if anahtar not in urunler:
            return
        kimlik, ad = urunler[anahtar]
        gercek = np.round(np.asarray(noktalar, dtype=np.float32).reshape(-1, 2) / olcek).astype(np.int32)
        gercek[:, 0] = gercek[:, 0].clip(0, kare_bgr.shape[1] - 1)
        gercek[:, 1] = gercek[:, 1].clip(0, kare_bgr.shape[0] - 1)
        tespitler.append(tanima.Tespit(
            kimlik, ad, round(guven, 3), tuple(int(v) for v in cv2.boundingRect(gercek)), alan / olcek ** 2,
            durum="tanindi", poligon=[[int(x), int(y)] for x, y in gercek],
        ))

    konturlar, _ = cv2.findContours(maske, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    for kontur in konturlar:
        x, y, w, h = cv2.boundingRect(kontur)
        if x <= 1 or y <= 1 or x + w >= gen - 1 or y + h >= yuk - 1:
            continue
        ic = np.zeros((yuk, gen), np.uint8)
        cv2.drawContours(ic, [kontur], -1, 1, -1)
        bolge = (ic & maske) > 0
        alan = float(bolge.sum())
        if alan < ASGARI_ALAN or alan > AZAMI_ALAN_ORANI * yuk * gen:
            continue
        guclu = float((fark[bolge] > SARI_UST_ESIK).mean())
        dikdortgen = cv2.minAreaRect(kontur)
        kisa, uzun = sorted(max(v, 1.0) for v in dikdortgen[1])
        doluluk = alan / max(float(cv2.contourArea(cv2.convexHull(kontur))), 1.0)
        guven = min(0.99, 0.70 + 0.29 * guclu)

        if doluluk >= PIL_ASGARI_DOLULUK:
            if guclu < PIL_ASGARI_GUCLU_ORAN:
                continue
            adet = _pil_sayisi(uzun, kisa)
            if adet == 1:
                ekle("pil", cv2.approxPolyDP(kontur, 2.0, True), alan, guven)
            elif adet > 1:
                for parca in _dilimle(dikdortgen, adet):
                    ekle("pil", parca, alan / adet, guven)
            continue
        # Kanca: kısa kenarı çubuk kalınlığından belirgin büyüktür; düz bir sarı şerit kanca sayılmaz.
        kalinlik = 2.0 * float(cv2.distanceTransform(bolge.astype(np.uint8), cv2.DIST_L2, 5).max())
        if (guclu >= KANCA_ASGARI_GUCLU_ORAN
                and KANCA_DOLULUK_ARALIGI[0] <= doluluk <= KANCA_DOLULUK_ARALIGI[1]
                and kisa >= KANCA_ASGARI_KISA_KENAR_ORANI * kalinlik):
            ekle("kanca", cv2.approxPolyDP(kontur, 2.0, True), alan, guven)
    return tespitler


def birlestir(diger: list[tanima.Tespit], renkli: list[tanima.Tespit]) -> list[tanima.Tespit]:
    """
    Renkli ürünler önceliklidir: aynı yerdeki YOLO/OpenCV tespiti (ör. kancanın halkasını "somun",
    gövdesini "civata" sanan) atılır. Yalnızca kutu köşesi çakışan komşu parçaya dokunulmaz.
    """
    def ayni_yer(t: tanima.Tespit) -> bool:
        x, y, w, h = t.kutu
        govde = np.zeros((max(h, 1), max(w, 1)), np.uint8)
        nokta = np.array(t.poligon if t.poligon and len(t.poligon) >= 3 else [[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
        cv2.fillPoly(govde, [(nokta - [x, y]).astype(np.int32)], 1)
        toplam = max(int(govde.sum()), 1)
        for r in renkli:
            renk = np.zeros_like(govde)
            cv2.fillPoly(renk, [(np.array(r.poligon) - [x, y]).astype(np.int32)], 1)
            if int((govde & renk).sum()) >= 0.30 * toplam:
                return True
        return False

    return [t for t in diger if not ayni_yer(t)] + renkli
