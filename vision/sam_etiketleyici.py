"""
Yapay zekâ destekli otomatik segmentasyon ve tek-tıkla etiketleme motoru (FastSAM-s + SAM 2.1 Tiny).

Donanım uyumu (Intel i7-10750H CPU / 16 GB RAM):
- Toplu otomatik etiketleme: `FastSAM-s` (~23 MB, ~0.4–0.5 sn/görüntü CPU) ile tüm sahnedeki
  nesnelerin maskeleri hızla çıkarılır; tabak, gölge, zemin ve Camo filigranı elenir.
- Tek-tıkla hassas etiketleme: `SAM 2.1 Tiny` (`sam2.1_t.pt`, ~75 MB) ile kullanıcı nesnenin
  üzerine tek tık yaptığında o parçanın piksel-hassas poligon maskesi üretilir.
- Sınıf önerisi: mevcut `ProfilDeposu` + geometrik ipuçlarıyla (delik, en-boy, yuvarlaklık)
  0: Civata, 1: Somun, 2: Vida, 3: Rondela sınıfları otomatik önerilir.
"""
from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

import cv2
import numpy as np

import tanima

log = logging.getLogger(__name__)

MODEL_DIZINI = Path(__file__).parent / "yolo" / "modeller"
FASTSAM_YOL = MODEL_DIZINI / "FastSAM-s.pt"
SAM2_YOL = MODEL_DIZINI / "sam2.1_t.pt"

_SINIF_AD_ID = {"civata": 0, "somun": 1, "vida": 2, "rondela": 3}


def _urun_adi_sinif(ad: str | None) -> int | None:
    if not ad:
        return None
    k = ad.strip().lower()
    for anahtar, cid in _SINIF_AD_ID.items():
        if anahtar in k:
            return cid
    return None


def _maske_poligon_ve_kutu(maske_u8: np.ndarray, gen: int, yuk: int) -> tuple[list[list[float]], tuple[int, int, int, int], float, np.ndarray | None]:
    konturlar, _ = cv2.findContours(maske_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not konturlar:
        return [], (0, 0, 0, 0), 0.0, None
    k = max(konturlar, key=cv2.contourArea)
    alan = float(cv2.contourArea(k))
    if alan < 40.0:
        return [], (0, 0, 0, 0), 0.0, None
    kutu = cv2.boundingRect(k)
    eps = 0.008 * cv2.arcLength(k, True)
    yak = cv2.approxPolyDP(k, eps, True).reshape(-1, 2)
    if len(yak) < 3:
        return [], kutu, alan, None
    noktalar = [[round(min(max(float(x) / gen, 0.0), 1.0), 5),
                 round(min(max(float(y) / yuk, 0.0), 1.0), 5)] for x, y in yak]
    return noktalar, kutu, alan, k


def _ic_delik_var_mi(kare_gri: np.ndarray, maske_u8: np.ndarray, kutu: tuple[int, int, int, int]) -> bool:
    """Maskenin merkezindeki piksel parlaklığının halka gövdesinden belirgin farklı olup olmadığını (delik) kontrol eder."""
    x, y, w, h = kutu
    if w < 14 or h < 14:
        return False
    roi_g = kare_gri[y:y + h, x:x + w]
    roi_m = maske_u8[y:y + h, x:x + w] > 0
    if not np.any(roi_m):
        return False
    # Maske içinde kapalı siyah delik (maske_u8 == 0) varsa doğrudan deliklidir.
    _, hiy = cv2.findContours(roi_m.astype(np.uint8) * 255, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hiy is not None:
        if any(h_row[3] != -1 for h_row in hiy[0]):
            return True
    # Alternatif: merkez bölgesi (%28 yarıçap) ile dış halka arasındaki parlaklık kontrastı (somun deliği).
    yy, xx = np.ogrid[:h, :w]
    cx, cy = w * 0.5, h * 0.5
    r_norm = np.sqrt(((xx - cx) / max(w * 0.5, 1.0)) ** 2 + ((yy - cy) / max(h * 0.5, 1.0)) ** 2)
    merkez = roi_m & (r_norm <= 0.35)
    halka = roi_m & (r_norm >= 0.48) & (r_norm <= 0.90)
    if int(np.count_nonzero(merkez)) >= 12 and int(np.count_nonzero(halka)) >= 20:
        fark = abs(float(np.median(roi_g[halka])) - float(np.median(roi_g[merkez])))
        if fark >= 28.0:
            return True
    return False


def _sinif_oner(
    kare_bgr: np.ndarray,
    kare_gri: np.ndarray,
    hsv: np.ndarray,
    maske_u8: np.ndarray,
    kontur: np.ndarray,
    alan: float,
    kutu: tuple[int, int, int, int],
    depo: tanima.ProfilDeposu | None,
) -> tuple[int, float]:
    """Maske için en olası sınıf kimliğini (0: Civata, 1: Somun, 2: Vida, 3: Rondela) ve güvenini önerir."""
    yuk, gen = kare_bgr.shape[:2]
    kare_alani = float(yuk * gen)
    delik = 1.0 if _ic_delik_var_mi(kare_gri, maske_u8, kutu) else 0.0
    ozellik = tanima._ozellik_cikar(kontur, alan, kare_alani, hsv, maske_u8, delik)

    if depo is not None:
        uid, ad, g, _, _ = depo.siniflandir_ayrintili(ozellik)
        cid = _urun_adi_sinif(ad)
        if uid is not None and cid is not None and g >= 0.55:
            return cid, round(float(g), 3)

    # Profil eşleşmezse güçlü geometrik ön-bilgi (en-boy, delik, yuvarlaklık, boyut).
    yuvarlaklik = float(ozellik[4])
    en_boy = float(ozellik[6])
    boyut = float(ozellik[9])
    if delik >= 0.5:
        return (3 if yuvarlaklik >= 0.89 else 1), 0.70
    if en_boy >= 0.75:
        return (2 if boyut < 0.048 else 0), 0.70
    if yuvarlaklik >= 0.76:
        return 1, 0.55
    return 0, 0.50


def _gecerli_nesne_maskesi_mi(
    kare_gri: np.ndarray,
    hsv: np.ndarray,
    maske_u8: np.ndarray,
    kontur: np.ndarray,
    kutu: tuple[int, int, int, int],
    alan: float,
) -> bool:
    """Tabak kenarı, masa/siyah kumaş zemini, yumuşak gölge, siyah şerit ve Camo filigranını reddeder."""
    yuk, gen = kare_gri.shape[:2]
    kare_alani = float(yuk * gen)
    oran = alan / kare_alani
    if oran < 0.00045 or oran > 0.14:
        return False

    bx, by, bw, bh = kutu
    # Dev kutu veya tabak kenarı (geniş/yüksek yay): gerçek civata/somun karenin yarısını kaplamaz.
    if bw > 0.48 * gen or bh > 0.48 * yuk or (bw * bh) / kare_alani > 0.16:
        return False
    # İki kenara birden dayanan dev bölgeler (tabak/masa/arka plan) ürün değildir.
    if (bx <= 3 and bx + bw >= gen - 3) or (by <= 3 and by + bh >= yuk - 3):
        return False
    # İnce kenar şeritleri (masa/örtü/tabak kenarı).
    kenarda = (bx <= 2 or by <= 2 or bx + bw >= gen - 2 or by + bh >= yuk - 2)
    if kenarda and (bw < 0.025 * gen or bh < 0.025 * yuk):
        return False

    # Tabak kenarı gibi çok ince eğri yayların doluluğu (solidity) çok düşüktür (< 0.38).
    kabuk_alan = float(cv2.contourArea(cv2.convexHull(kontur)))
    if kabuk_alan > 0 and (alan / kabuk_alan) < 0.38:
        return False

    # Camo sağ alt köşe filigranı (x >= %85, y >= %75).
    if bx >= int(gen * 0.85) and by >= int(yuk * 0.75):
        return False

    # Zeminle yerel kontrast, karanlık kumaş/gölge ve kenar keskinliği kontrolü.
    pad = max(6, int(round(0.015 * min(gen, yuk))))
    x0, y0 = max(0, bx - pad), max(0, by - pad)
    x1, y1 = min(gen, bx + bw + pad), min(yuk, by + bh + pad)
    roi_g = kare_gri[y0:y1, x0:x1].astype(np.float32)
    roi_m = maske_u8[y0:y1, x0:x1] > 0
    cevre = (~roi_m)
    if int(np.count_nonzero(roi_m)) < 30 or int(np.count_nonzero(cevre)) < 20:
        return False
    ic_px = roi_g[roi_m]
    ic_med = float(np.median(ic_px))
    ic_p90 = float(np.percentile(ic_px, 90))
    dis_med = float(np.median(roi_g[cevre]))
    if abs(ic_med - dis_med) < 20.0:
        return False
    # Siyah zemin kıvrımı veya koyu gölge: içi tamamen karanlık (med < 28 ve p90 < 52) ise metal parça değildir.
    if dis_med < 55.0 and ic_med < 28.0 and ic_p90 < 52.0:
        return False
    # Kenar keskinliği: yumuşak gölgeler düşük gradyanlıdır, metal parçalar keskin sınıra sahiptir.
    gx = cv2.Sobel(roi_g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(roi_g, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.hypot(gx, gy)
    m_u8 = roi_m.astype(np.uint8) * 255
    cek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    sinir = (cv2.dilate(m_u8, cek) > 0) & (cv2.erode(m_u8, cek) == 0)
    if np.any(sinir) and float(np.percentile(grad[sinir], 85)) < 26.0:
        return False
    return True


class SamEtiketleyici:
    """FastSAM-s (otomatik tüm sahne) + SAM 2.1 Tiny (tek-tıkla nokta) yöneticisi."""

    def __init__(self) -> None:
        self._kilit = threading.Lock()
        self._fastsam = None
        self._sam2 = None
        self._hata: str | None = None

    def _fastsam_al(self):
        with self._kilit:
            if self._fastsam is not None:
                return self._fastsam
            from ultralytics import FastSAM
            MODEL_DIZINI.mkdir(parents=True, exist_ok=True)
            self._fastsam = FastSAM(str(FASTSAM_YOL))
            return self._fastsam

    def _sam2_al(self):
        with self._kilit:
            if self._sam2 is not None:
                return self._sam2
            from ultralytics import SAM
            MODEL_DIZINI.mkdir(parents=True, exist_ok=True)
            self._sam2 = SAM(str(SAM2_YOL))
            return self._sam2

    def durum(self) -> dict:
        return {
            "fastsamHazir": FASTSAM_YOL.is_file(),
            "sam2Hazir": SAM2_YOL.is_file(),
            "fastsamYolu": str(FASTSAM_YOL),
            "sam2Yolu": str(SAM2_YOL),
            "hata": self._hata,
        }

    def otomatik_etiketle(
        self,
        kare_bgr: np.ndarray,
        depo: tanima.ProfilDeposu | None = None,
    ) -> list[dict]:
        """
        Görüntüdeki tüm olası metal parçaları FastSAM-s ile otomatik segmente eder, tabak/zemin/
        gölge/filigran maskelerini eler ve her parça için normalize YOLO-seg poligonu + sınıf önerir.
        """
        yuk, gen = kare_bgr.shape[:2]
        gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2HSV)

        model = self._fastsam_al()
        sonuclar = model.predict(
            kare_bgr, imgsz=640, conf=0.32, iou=0.65,
            device="cpu", retina_masks=True, verbose=False,
        )
        if not sonuclar or sonuclar[0].masks is None:
            return []

        maskeler_veri = sonuclar[0].masks.data.cpu().numpy()
        adaylar: list[dict] = []
        for m in maskeler_veri:
            m_u8 = (m > 0.5).astype(np.uint8) * 255
            if m_u8.shape[:2] != (yuk, gen):
                m_u8 = cv2.resize(m_u8, (gen, yuk), interpolation=cv2.INTER_NEAREST)
            noktalar, kutu, alan, kontur = _maske_poligon_ve_kutu(m_u8, gen, yuk)
            if not noktalar or kontur is None:
                continue
            if not _gecerli_nesne_maskesi_mi(gri, hsv, m_u8, kontur, kutu, alan):
                continue
            sinif_id, guven = _sinif_oner(kare_bgr, gri, hsv, m_u8, kontur, alan, kutu, depo)
            adaylar.append({
                "sinifId": sinif_id,
                "guven": guven,
                "noktalar": noktalar,
                "kutu": kutu,
                "alan": alan,
                "maske": m_u8,
                "kaynak": "fastsam",
            })

        # Aynı nesne üzerinde tekrarlı poligon oluşmasını engelle: hem kutu IoU hem piksel
        # maske IoU (>= 0.45) hem de iç-parça içerme (>= 0.72) kontrolü uygulanır.
        adaylar.sort(key=lambda a: (a["alan"], a["guven"]), reverse=True)
        secilen: list[dict] = []
        for a in adaylar:
            tekrar = False
            for s in secilen:
                if (tanima.kutu_iou(a["kutu"], s["kutu"]) >= 0.48
                        or (a["alan"] < 0.75 * s["alan"] and tanima._kutu_ortusmesi(a["kutu"], s["kutu"]) >= 0.72)):
                    tekrar = True
                    break
                # Piksel bazlı gerçek maske kesişimi
                if tanima.kutu_iou(a["kutu"], s["kutu"]) > 0.15:
                    kes = int(np.count_nonzero((a["maske"] > 0) & (s["maske"] > 0)))
                    birl = int(np.count_nonzero((a["maske"] > 0) | (s["maske"] > 0)))
                    if birl > 0 and (kes / birl >= 0.45 or kes / max(a["alan"], 1.0) >= 0.72):
                        tekrar = True
                        break
            if not tekrar:
                secilen.append(a)

        return [
            {"sinifId": s["sinifId"], "guven": s["guven"], "noktalar": s["noktalar"], "kaynak": s["kaynak"]}
            for s in secilen
        ]

    def noktadan_maske(
        self,
        kare_bgr: np.ndarray,
        x_norm: float,
        y_norm: float,
        *,
        sinif_id: int | None = None,
        depo: tanima.ProfilDeposu | None = None,
    ) -> dict | None:
        """
        Kullanıcının fotoğraf üzerinde tek tıkladığı (x_norm, y_norm) nokta için SAM 2.1 Tiny
        ile piksel-hassas segmentasyon poligonu üretir.
        """
        yuk, gen = kare_bgr.shape[:2]
        px = min(max(int(round(x_norm * gen)), 0), gen - 1)
        py = min(max(int(round(y_norm * yuk)), 0), yuk - 1)

        model = self._sam2_al()
        sonuclar = model.predict(
            kare_bgr, points=[[px, py]], labels=[1], device="cpu", verbose=False,
        )
        if not sonuclar or sonuclar[0].masks is None or len(sonuclar[0].masks.data) == 0:
            return None

        m = sonuclar[0].masks.data[0].cpu().numpy()
        m_u8 = (m > 0.5).astype(np.uint8) * 255
        if m_u8.shape[:2] != (yuk, gen):
            m_u8 = cv2.resize(m_u8, (gen, yuk), interpolation=cv2.INTER_NEAREST)
        noktalar, kutu, alan, kontur = _maske_poligon_ve_kutu(m_u8, gen, yuk)
        if not noktalar or kontur is None:
            return None

        if sinif_id is None:
            gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
            hsv = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2HSV)
            cid, guven = _sinif_oner(kare_bgr, gri, hsv, m_u8, kontur, alan, kutu, depo)
        else:
            cid, guven = int(sinif_id), 1.0

        return {"sinifId": cid, "guven": guven, "noktalar": noktalar, "kaynak": "sam2.1"}


etiketleyici = SamEtiketleyici()
