"""
Kontrollü sentetik sahne üretimi: üst üste / temas eden metal parçalar ve örnek başına maskeler.

Bu modül YALNIZCA test, ölçüm ve YOLO için sentetik veri üretimi içindir; canlı servis kullanmaz.
`kaynak.py` içindeki sanal sahne çizicileri değiştirilmeden yeniden kullanılır. Her parça ayrı bir
katmana çizilir; çizim sırası fiziksel üst üste binmeyi belirler (sonra çizilen üsttedir). Böylece
her örnek için hem TAM (amodal) hem GÖRÜNÜR maske kesin olarak bilinir: metrikler ve YOLO-seg
etiketleri buradan üretilir.

Önemli: sentetik sahneler gerçek kamera görüntüsünün yerini tutmaz. Sentetik sonuçlar gerçek
kamera sonuçlarından AYRI raporlanmalıdır.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

import kaynak

ZEMIN = kaynak.ZEMIN
MASKE_ESIGI = 14   # zeminden bu kadar (kanal toplamı) farklı piksel parçaya aittir


def gri_somun(kare, x, y, aci):
    """Gerçekçi çelik gri altıgen somun (sanal sahnedeki sarı somunun gri hâli)."""
    kaynak._altigen(kare, (x, y), 22, aci, (165, 165, 170))
    cv2.circle(kare, (int(x), int(y)), 9, ZEMIN, cv2.FILLED)


def buyuk_civata(kare, x, y, aci):
    """Daha uzun ve kalın civata (farklı boyut senaryosu)."""
    renk = (150, 150, 150)
    r = math.radians(aci)
    ux, uy = math.cos(r), math.sin(r)
    gov_uzun, gov_kal = 84, 15
    p1 = (x - uy * gov_kal / 2, y + ux * gov_kal / 2)
    p2 = (x + uy * gov_kal / 2, y - ux * gov_kal / 2)
    p3 = (p2[0] + ux * gov_uzun, p2[1] + uy * gov_uzun)
    p4 = (p1[0] + ux * gov_uzun, p1[1] + uy * gov_uzun)
    cv2.fillPoly(kare, [np.array([p1, p2, p3, p4], np.int32)], renk)
    kaynak._altigen(kare, (x, y), 23, aci, (130, 130, 135))


def yabanci_kirmizi(kare, x, y, aci):
    """Öğretilmemiş yabancı cisim (kırmızı plastik parça)."""
    kutu = cv2.boxPoints(((float(x), float(y)), (60.0, 28.0), float(aci))).astype(np.int32)
    cv2.fillPoly(kare, [kutu], (40, 40, 190))


CIZICILER = dict(kaynak.NESNE_CIZICILER)
CIZICILER.update({"gri_somun": gri_somun, "buyuk_civata": buyuk_civata, "yabanci": yabanci_kirmizi})


@dataclass
class Parca:
    tip: str
    x: float
    y: float
    aci: float = 0.0


@dataclass
class SentetikSahne:
    kare: np.ndarray
    parcalar: list[Parca]
    tam_maskeler: list[np.ndarray] = field(repr=False)        # amodal (gizlenen kısım dahil)
    gorunur_maskeler: list[np.ndarray] = field(repr=False)    # kamerada gerçekten görünen kısım

    def gorunurluk(self, i: int) -> float:
        tam = int(np.count_nonzero(self.tam_maskeler[i]))
        return 0.0 if tam == 0 else int(np.count_nonzero(self.gorunur_maskeler[i])) / tam


def _metal_efekti(katman: np.ndarray, maske: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Parça üzerinde yönlü ışık gradyanı ve ince speküler parlama çizgisi."""
    yuk, gen = maske.shape
    ys, xs = np.nonzero(maske)
    if len(xs) == 0:
        return katman
    aci = rng.uniform(0, 2 * math.pi)
    proj = (xs - xs.mean()) * math.cos(aci) + (ys - ys.mean()) * math.sin(aci)
    olcek = max(float(np.abs(proj).max()), 1.0)
    kazanc = 1.0 + 0.12 * proj / olcek
    sonuc = katman.astype(np.float32)
    sonuc[ys, xs] *= kazanc[:, None]
    # Speküler çizgi: parçanın ortasından geçen ince parlak şerit.
    serit = np.abs((xs - xs.mean()) * -math.sin(aci) + (ys - ys.mean()) * math.cos(aci)) < 1.6
    sonuc[ys[serit], xs[serit]] = np.minimum(sonuc[ys[serit], xs[serit]] + 70.0, 250.0)
    return np.clip(sonuc, 0, 255).astype(np.uint8)


def sahne_olustur(
    parcalar: list[Parca], *, boyut: tuple[int, int] = (640, 480), tohum: int = 0,
    gurultu: float = 3.0, metal: bool = False, golge: bool = False,
) -> SentetikSahne:
    """Parçaları sırayla (sonraki üstte) çizer; görünür ve tam maskeleri döndürür."""
    gen, yuk = boyut
    rng = np.random.default_rng(tohum)
    kare = np.full((yuk, gen, 3), ZEMIN, np.uint8)
    tam: list[np.ndarray] = []
    gorunur: list[np.ndarray] = []
    for p in parcalar:
        katman = np.full_like(kare, ZEMIN)
        CIZICILER[p.tip](katman, p.x, p.y, p.aci)
        maske = (np.abs(katman.astype(np.int16) - np.array(ZEMIN, np.int16)).sum(axis=2) > MASKE_ESIGI)
        if metal:
            katman = _metal_efekti(katman, maske, rng)
        if golge:
            # Üstteki parçanın alttakine ve zemine düşen yumuşak gölgesi (gerçek yığınlarda sınır ipucu).
            kaydir = np.roll(maske.astype(np.float32), (4, 4), (0, 1))
            kaydir = cv2.GaussianBlur(kaydir, (0, 0), 1.6) * (~maske)
            kare = np.clip(kare.astype(np.float32) * (1.0 - 0.35 * kaydir[..., None]), 0, 255).astype(np.uint8)
        kare[maske] = katman[maske]
        for g in gorunur:
            g[maske] = False
        tam.append(maske)
        gorunur.append(maske.copy())
    if gurultu > 0:
        kare = np.clip(kare.astype(np.float32) + rng.normal(0, gurultu, kare.shape), 0, 255).astype(np.uint8)
    return SentetikSahne(kare, list(parcalar), tam, gorunur)


# ───────────────────────────── Görüntü bozulmaları ─────────────────────────────

def yogun_yansima(kare: np.ndarray, tohum: int = 0, adet: int = 6) -> np.ndarray:
    """Metal yüzeylerde yoğun speküler yansıma (parlak, doygunluğu düşük lekeler)."""
    rng = np.random.default_rng(tohum)
    onplan = (np.abs(kare.astype(np.int16) - np.array(ZEMIN, np.int16)).sum(axis=2) > 40)
    ys, xs = np.nonzero(onplan)
    sonuc = kare.copy()
    if len(xs) == 0:
        return sonuc
    for _ in range(adet):
        i = int(rng.integers(len(xs)))
        cv2.ellipse(sonuc, (int(xs[i]), int(ys[i])), (int(rng.integers(3, 7)), int(rng.integers(2, 4))),
                    float(rng.uniform(0, 180)), 0, 360, (250, 250, 250), cv2.FILLED)
    sonuc[~onplan] = kare[~onplan]
    return sonuc


def dusuk_isik(kare: np.ndarray, katsayi: float = 0.45, tohum: int = 0) -> np.ndarray:
    rng = np.random.default_rng(tohum)
    k = kare.astype(np.float32) * katsayi + rng.normal(0, 4.0, kare.shape)
    return np.clip(k, 0, 255).astype(np.uint8)


def golge_bandi(kare: np.ndarray, oran: float = 0.38) -> np.ndarray:
    """Karenin bir yanına düşen yumuşak gölge (ör. kol / kutu gölgesi)."""
    yuk, gen = kare.shape[:2]
    x = np.linspace(0, 1, gen, dtype=np.float32)
    maske = np.clip((0.55 - x) / 0.25, 0, 1)
    carpan = 1.0 - oran * maske
    return np.clip(kare.astype(np.float32) * carpan[None, :, None], 0, 255).astype(np.uint8)


def bulaniklik(kare: np.ndarray, sigma: float = 1.4) -> np.ndarray:
    return cv2.GaussianBlur(kare, (0, 0), sigma)


# ───────────────────────────── Eğitim / sınıflandırıcı yardımcıları ─────────────────────────────

def tek_parca_ogretme_karesi(tip: str, tohum: int, adet: int = 2, metal: bool = False) -> np.ndarray:
    """Öğretim için birbirinden uzak, tek türden parçalar (gerçek öğretme akışına benzer)."""
    rng = np.random.default_rng(tohum)
    parcalar = [Parca(tip, 190 + i * 230 + rng.uniform(-25, 25), 240 + rng.uniform(-60, 60), rng.uniform(0, 360))
                for i in range(adet)]
    return sahne_olustur(parcalar, tohum=tohum, metal=metal).kare
