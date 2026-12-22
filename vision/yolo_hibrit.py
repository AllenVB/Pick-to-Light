"""
YOLO11-seg Instance Segmentation + OpenCV hibrit tanıma katmanı (CPU ve GPU uyumlu).

Çalışma modları (`VISION_YOLO_MOD`):
- `yolo_oncelikli` (varsayılan, model yüklüyse): YOLO11-seg birincil tanıyıcıdır. Siyah, beyaz,
  renkli zeminlerde, tabak kenarlarında ve üst üste yığınlarda her nesneyi kendi örnek
  segmentasyon maskesiyle (instance mask) tespit eder; OpenCV yalnızca ön işleme, filigran
  eleme ve yardımcı doğrulama için kullanılır.
- `hibrit`: OpenCV + YOLO11-seg sonuçları IoU/içerme tekilleştirmesiyle birleştirilir.
- Model bulunmadığında sistem kesintisiz biçimde OpenCV (`tanima.tani`) ile çalışır ve
  `egitimDurumu: "model_yok"` bilgisini açıkça bildirir.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np

import renkli
import tanima

log = logging.getLogger(__name__)

SINIF_ANAHTARLARI: dict[int, str] = {0: "civata", 1: "somun", 2: "vida", 3: "rondela"}
VARSAYILAN_SINIFLAR: dict[int, tuple[int, str]] = {
    0: (1, "Civata"),
    1: (2, "Somun"),
    2: (4, "Vida"),
    3: (3, "Rondela"),
}


def _sinif_haritasi_yukle(yol_veya_json: str | None = None) -> dict[int, tuple[int, str]]:
    ham = (yol_veya_json or os.environ.get("VISION_YOLO_SINIFLAR", "")).strip()
    if not ham:
        return dict(VARSAYILAN_SINIFLAR)
    try:
        veri = json.loads(Path(ham).read_text(encoding="utf-8")) if Path(ham).is_file() else json.loads(ham)
    except (OSError, ValueError):
        log.warning("VISION_YOLO_SINIFLAR okunamadı; varsayılan sınıf eşlemesi kullanılıyor.")
        return dict(VARSAYILAN_SINIFLAR)
    sonuc: dict[int, tuple[int, str]] = {}
    if isinstance(veri, dict):
        for k, v in veri.items():
            try:
                sonuc[int(k)] = (int(v["urunId"]), str(v["ad"]))
            except (KeyError, TypeError, ValueError):
                continue
    return sonuc or dict(VARSAYILAN_SINIFLAR)


def _depo_sinif_coz(depo: tanima.ProfilDeposu | None, varsayilan: dict[int, tuple[int, str]]) -> dict[int, tuple[int, str]]:
    """YOLO sınıf indekslerini (0..3) depodaki gerçek ürün kimlik ve adlarıyla eşleştirir."""
    harita = dict(varsayilan)
    if depo is None:
        return harita
    profiller = depo.liste()
    for cid, anahtar in SINIF_ANAHTARLARI.items():
        # Aynı adlı birden çok profil olabilir (ör. eski "Civata M6" kimliği 1 ve güncel 6): en çok örnekle
        # öğretilmiş olan güncel üründür; ilk sıradakini almak eski/silinmiş kimliğe bağlıyordu.
        eslesenler = sorted(
            # Kancalı vidayı `renkli` tanır; YOLO'nun düz "vida" sınıfı ona bağlanmaz.
            (p for p in profiller if anahtar in str(p.get("ad", "")).lower() and "kanca" not in str(p.get("ad", "")).lower()),
            key=lambda p: int(p.get("ornekSayisi", 0) or 0), reverse=True,
        )
        if eslesenler:
            secilen = eslesenler[0]
            harita[cid] = (int(secilen["urunId"]), str(secilen["ad"]))
    return harita


def _kutu_icinde_mi(kucuk: tuple[int, int, int, int], buyuk: tuple[int, int, int, int]) -> float:
    return tanima._kutu_ortusmesi(kucuk, buyuk)


def _hibrit_birlestir(
    cv_tespitler: list[tanima.Tespit],
    yolo_tespitler: list[tanima.Tespit],
    iou_esik: float = 0.45,
) -> list[tanima.Tespit]:
    """OpenCV ve YOLO-seg tespitlerini çift sayım yapmadan birleştirir."""
    if not yolo_tespitler:
        return cv_tespitler
    if not cv_tespitler:
        return tanima._tekrar_tespitleri_ele(yolo_tespitler)

    sonuc: list[tanima.Tespit] = []
    kullanilan_yolo: set[int] = set()

    for cv_t in cv_tespitler:
        icindeki_yolo = [
            yi for yi, yt in enumerate(yolo_tespitler)
            if tanima.kutu_iou(cv_t.kutu, yt.kutu) >= iou_esik
            or _kutu_icinde_mi(yt.kutu, cv_t.kutu) >= 0.55
            or _kutu_icinde_mi(cv_t.kutu, yt.kutu) >= 0.55
        ]
        if len(icindeki_yolo) >= 2:
            for yi in icindeki_yolo:
                if yi not in kullanilan_yolo:
                    sonuc.append(yolo_tespitler[yi])
                    kullanilan_yolo.add(yi)
            continue
        if (cv_t.urun_id is None or cv_t.durum != "tanindi") and len(icindeki_yolo) == 1:
            yi = icindeki_yolo[0]
            if yolo_tespitler[yi].urun_id is not None:
                if yi not in kullanilan_yolo:
                    sonuc.append(yolo_tespitler[yi])
                    kullanilan_yolo.add(yi)
                continue
        if cv_t.urun_id is not None and cv_t.durum == "tanindi" and cv_t.guven >= 0.78:
            sonuc.append(cv_t)
            for yi in icindeki_yolo:
                kullanilan_yolo.add(yi)
            continue
        if len(icindeki_yolo) == 1:
            yi = icindeki_yolo[0]
            yt = yolo_tespitler[yi]
            if yt.urun_id is not None and yt.guven >= cv_t.guven:
                if yi not in kullanilan_yolo:
                    sonuc.append(yt)
                    kullanilan_yolo.add(yi)
            else:
                sonuc.append(cv_t)
                kullanilan_yolo.add(yi)
            continue
        sonuc.append(cv_t)

    for yi, yt in enumerate(yolo_tespitler):
        if yi not in kullanilan_yolo and yt.urun_id is not None:
            sonuc.append(yt)

    return tanima._tekrar_tespitleri_ele(sonuc)


def _onnx_maske_coz(
    katsayi: np.ndarray,
    proto: np.ndarray,
    kutu_xyxy_pad: tuple[float, float, float, float],
    boy: int,
    pad_x: int,
    pad_y: int,
    olcek: float,
    gen: int,
    yuk: int,
) -> tuple[float, list[list[int]]]:
    """YOLO11-seg ONNX proto maskelerini (32, Hm, Wm) çözerek piksel alanı ve dış poligonu döndürür."""
    c, hm, wm = proto.shape
    ham = (katsayi @ proto.reshape(c, -1)).reshape(hm, wm)
    prob = 1.0 / (1.0 + np.exp(-np.clip(ham, -20.0, 20.0)))
    maske_boy = cv2.resize(prob.astype(np.float32), (boy, boy), interpolation=cv2.INTER_LINEAR)
    x0, y0, x1, y1 = [int(round(v)) for v in kutu_xyxy_pad]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(boy, x1), min(boy, y1)
    if x1 <= x0 or y1 <= y0:
        return 0.0, []
    kirpik = np.zeros((boy, boy), dtype=np.uint8)
    kirpik[y0:y1, x0:x1] = (maske_boy[y0:y1, x0:x1] >= 0.5).astype(np.uint8) * 255
    # Padding'i çıkarıp orijinal kare boyutuna ölçekle.
    yg, yy = int(round(gen * olcek)), int(round(yuk * olcek))
    icerik = kirpik[pad_y:pad_y + yy, pad_x:pad_x + yg]
    if icerik.size == 0:
        return 0.0, []
    tam = cv2.resize(icerik, (gen, yuk), interpolation=cv2.INTER_NEAREST)
    konturlar, _ = cv2.findContours(tam, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not konturlar:
        return 0.0, []
    en_buyuk = max(konturlar, key=cv2.contourArea)
    alan = float(cv2.contourArea(en_buyuk))
    eps = 0.008 * cv2.arcLength(en_buyuk, True)
    yak = cv2.approxPolyDP(en_buyuk, eps, True).reshape(-1, 2)
    poligon = [[int(pt[0]), int(pt[1])] for pt in yak] if len(yak) >= 3 else []
    return alan, poligon


VARSAYILAN_YOLO_GUVEN = float(os.environ.get("VISION_YOLO_GUVEN", "0.65"))

# Model gerçek kamerada somunlara çoğu zaman genel eşiğin altında güven verir (%30–63). Somunun ortasında
# delik vardır: kutusu kareye yakın ve ortası halkasından belirgin farklıysa düşük güvenli somun da kabul
# edilir. Ölçüm (gerçek kareler): somun deliği kontrastı siyah zeminde 149–170, beyaz kapta 25–41;
# iki somunu tek kutuya alan sahte tespitte 1, Camo yer tutucusunda 0.
SOMUN_ALT_GUVEN = float(os.environ.get("VISION_YOLO_SOMUN_ALT_GUVEN", "0.25"))
SOMUN_DELIK_KONTRASTI = 20.0
SOMUN_AZAMI_EN_BOY = 1.35


def _somun_deligi_var(kare_bgr: np.ndarray, kutu: tuple[int, int, int, int]) -> bool:
    """Kutu kareye yakın ve merkezi (delik) çevresindeki halkadan belirgin farklı mı."""
    x, y, w, h = kutu
    if min(w, h) < 12 or max(w, h) / max(min(w, h), 1) > SOMUN_AZAMI_EN_BOY:
        return False
    yuk, gen = kare_bgr.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(gen, x + w), min(yuk, y + h)
    if x1 - x0 < 12 or y1 - y0 < 12:
        return False
    gri = cv2.cvtColor(cv2.GaussianBlur(kare_bgr[y0:y1, x0:x1], (3, 3), 0), cv2.COLOR_BGR2GRAY)
    cx, cy, r = x + w / 2.0 - x0, y + h / 2.0 - y0, min(w, h) / 2.0
    yy, xx = np.ogrid[:gri.shape[0], :gri.shape[1]]
    uzaklik = np.hypot(xx - cx, yy - cy)
    ic = gri[uzaklik <= 0.40 * r]
    halka = gri[(uzaklik >= 0.62 * r) & (uzaklik <= 0.92 * r)]
    if ic.size == 0 or halka.size == 0:
        return False
    return abs(float(np.median(halka)) - float(np.median(ic))) >= SOMUN_DELIK_KONTRASTI


# Civatalar da yan yana/çapraz durunca %44–64 güven alıyor. Civata uzun bir cisimdir: kutusu en az 1,8 kat
# uzunsa düşük güvenli civata da kabul edilir. Ölçüm: gerçek civatalar 2,0–4,2; kaptaki somun/gölge 1,2–1,6.
CIVATA_ALT_GUVEN = float(os.environ.get("VISION_YOLO_CIVATA_ALT_GUVEN", "0.40"))
CIVATA_ASGARI_EN_BOY = 1.8


def _civata_uzun_mu(kutu: tuple[int, int, int, int]) -> bool:
    _, _, w, h = kutu
    return min(w, h) >= 8 and max(w, h) / max(min(w, h), 1) >= CIVATA_ASGARI_EN_BOY


# Kabın rengi delikten göründüğünde (parlak somun, gri-beyaz kap) delik kontrastı kaybolur. Aynı kameradan
# aynı uzaklıkta görülen somunlar aynı boydadır: karede emin olunan bir somunla aynı boydaki aday da somundur.
SOMUN_ES_BOY_GUVEN = 0.40
SOMUN_ES_BOY_ARALIGI = (0.6, 1.6)


# Delik kap renginde olsa da kenarı yuvarlak bir çizgi olarak görünür. Çemberin çizgi görülen kısmı gerçek
# somunlarda ≥0,90; iki somunu birden alan kutuda ≤0,71; kancalı vidanın halkasında 0,83 ölçüldü.
SOMUN_CEMBER_ORANI = 0.88
SOMUN_CEMBER_KENAR = 6.0


def _somun_cemberi_var(kare_bgr: np.ndarray, kutu: tuple[int, int, int, int]) -> bool:
    """Kutunun ortasında, tek bir yarıçapta neredeyse tam dolanan bir kenar (deliğin ağzı) var mı."""
    x, y, w, h = kutu
    parca = kare_bgr[max(0, y):y + h, max(0, x):x + w]
    if min(parca.shape[:2]) < 12 or max(w, h) / max(min(w, h), 1) > SOMUN_AZAMI_EN_BOY:
        return False
    gri = cv2.cvtColor(cv2.resize(parca, (96, 96), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    gri = cv2.GaussianBlur(gri, (5, 5), 0).astype(np.float32)
    aci = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    yaricap = np.arange(14, 40)
    dx, dy = np.outer(np.cos(aci), yaricap), np.outer(np.sin(aci), yaricap)
    for cx in range(40, 57, 4):          # delik kutunun tam ortasında olmayabilir (eğik bakış)
        for cy in range(40, 57, 4):
            isin = gri[np.clip(np.rint(cy + dy), 0, 95).astype(int), np.clip(np.rint(cx + dx), 0, 95).astype(int)]
            kenar = np.abs(np.gradient(isin, axis=1)) > SOMUN_CEMBER_KENAR
            for k in range(2, len(yaricap) - 2):
                if kenar[:, k - 2:k + 3].any(axis=1).mean() >= SOMUN_CEMBER_ORANI:
                    return True
    return False


def _somun_mu(t: tanima.Tespit) -> bool:
    return "somun" in (t.urun_adi or "").lower()


def _es_boy_somun(t: tanima.Tespit, kesin: list[tanima.Tespit]) -> bool:
    alanlar = [k.kutu[2] * k.kutu[3] for k in kesin if _somun_mu(k)]
    _, _, w, h = t.kutu
    if not alanlar or t.guven < SOMUN_ES_BOY_GUVEN or max(w, h) / max(min(w, h), 1) > SOMUN_AZAMI_EN_BOY:
        return False
    return SOMUN_ES_BOY_ARALIGI[0] <= w * h / max(float(np.median(alanlar)), 1.0) <= SOMUN_ES_BOY_ARALIGI[1]


def _dusuk_guvenli_kabul(t: tanima.Tespit, kare_bgr: np.ndarray, kesin: list[tanima.Tespit]) -> bool:
    ad = (t.urun_adi or "").lower()
    if "somun" in ad:
        return t.guven >= SOMUN_ALT_GUVEN and (
            _somun_deligi_var(kare_bgr, t.kutu) or _es_boy_somun(t, kesin)
            or (t.guven >= SOMUN_ES_BOY_GUVEN and _somun_cemberi_var(kare_bgr, t.kutu)))
    if "civata" in ad:
        return t.guven >= CIVATA_ALT_GUVEN and _civata_uzun_mu(t.kutu)
    return False


def _guvene_gore_suz(tespitler: list[tanima.Tespit], kare_bgr: np.ndarray, esik: float) -> list[tanima.Tespit]:
    """
    Eşiği geçenler kalır. Eşiğin altındaki somunun deliği ya da emin olunan somunlarla aynı boyu, civatanın uzun
    şekli doğrulanırsa kalır; ancak daha önce kabul edilmiş bir parçanın ikinci tespitiyse ya da birkaç
    parçayı tek kutuya alıyorsa elenir (aynı civata iki kez, kancalı vidanın halkası "somun" sayılmasın).
    """
    kesin = [t for t in tespitler if t.guven >= esik]
    adaylar = sorted((t for t in tespitler if t.guven < esik and _dusuk_guvenli_kabul(t, kare_bgr, kesin)),
                     key=lambda t: t.guven, reverse=True)
    if not adaylar:
        return kesin
    yuk, gen = kare_bgr.shape[:2]
    maskeler = [_maske_olustur(t, yuk, gen) > 0 for t in kesin]
    kalanlar = {id(t) for t in kesin}
    for t in adaylar:
        if any(tanima._kutu_ortusmesi(t.kutu, k.kutu) > 0.6 for k in kesin if _somun_mu(t) or _somun_mu(k)):
            continue
        maske = _maske_olustur(t, yuk, gen) > 0
        alan = max(int(maske.sum()), 1)
        if any((ortak := int((maske & m).sum())) > 0.5 * alan or ortak > 0.5 * max(int(m.sum()), 1) for m in maskeler):
            continue
        maskeler.append(maske)
        kalanlar.add(id(t))
    return [t for t in tespitler if id(t) in kalanlar]


def _maske_olustur(t: tanima.Tespit, yuk: int, gen: int) -> np.ndarray:
    """Tespitin poligon segmentasyon maskesini (yoksa kutusunu) ikili maske olarak üretir."""
    m = np.zeros((yuk, gen), dtype=np.uint8)
    if t.poligon and len(t.poligon) >= 3:
        pts = np.array(t.poligon, dtype=np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(m, [pts], 255)
        if int(cv2.countNonZero(m)) > 0:
            return m
    x, y, w, h = t.kutu
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(gen, x + max(w, 1)), min(yuk, y + max(h, 1))
    if x1 > x0 and y1 > y0:
        m[y0:y1, x0:x1] = 255
    return m


def _camo_filigran_icinde_mi(kutu: tuple[int, int, int, int], gen: int, yuk: int) -> bool:
    """Sağ alt köşedeki Camo filigran bölgesindeki yanlış tespitleri yakalar."""
    x, y, w, h = kutu
    cx, cy = x + w * 0.5, y + h * 0.5
    if cx >= gen * 0.85 and cy >= yuk * 0.78:
        return True
    # Kutunun büyük kısmı sağ alt filigran köşesinde mi?
    fx0, fy0 = int(gen * 0.84), int(yuk * 0.78)
    ix0, iy0 = max(x, fx0), max(y, fy0)
    ix1, iy1 = min(x + w, gen), min(y + h, yuk)
    if ix1 > ix0 and iy1 > iy0:
        ort = ((ix1 - ix0) * (iy1 - iy0)) / max(float(w * h), 1.0)
        if ort >= 0.60 and (w * h) <= gen * yuk * 0.04:
            return True
    return False


def _yolo_tespit_dogrula(
    tespitler: list[tanima.Tespit],
    kare_bgr: np.ndarray,
    zemin_bgr: np.ndarray | None = None,
) -> list[tanima.Tespit]:
    """
    YOLO11-seg tespitlerini yardımcı doğrulamadan geçirir:
    1. Camo filigran köşesini eler.
    2. Segmentasyon maskesi boyut/geometri sınırlarıyla (aşırı küçük gürültü veya dev tabak/kap kenarı) eler;
       gerçek temas eden civata/somun maskelerine dokunmaz.
    3. Gölge / düz zemin kaynaklı düşük kenar enerjili hayalet tespitleri eler.
    4. Boş zemin kalibrasyonu (`zemin_bgr`) varsa, kalibre edilmiş boş kap/tabak ile farkı olmayan
       değişmemiş bölgeleri eler (boş kapta 0 ürün garanti edilir).
    """
    if not tespitler:
        return []
    yuk, gen = kare_bgr.shape[:2]
    kare_alani = float(max(yuk * gen, 1))

    gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gri, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gri, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)

    fark_haritasi: np.ndarray | None = None
    if zemin_bgr is not None and zemin_bgr.shape[:2] == kare_bgr.shape[:2]:
        k_yum = cv2.GaussianBlur(kare_bgr, (3, 3), 0)
        z_yum = cv2.GaussianBlur(zemin_bgr, (3, 3), 0)
        fark_bgr = cv2.absdiff(k_yum, z_yum)
        fark_haritasi = fark_bgr.max(axis=2)

    gecerli: list[tanima.Tespit] = []
    for t in tespitler:
        x, y, w, h = t.kutu
        # 1) Camo filigran köşesi
        if _camo_filigran_icinde_mi(t.kutu, gen, yuk):
            continue

        # 2) Boyut ve segmentasyon maskesi geometrisi
        if w < 10 or h < 10:
            continue
        kutu_alani = float(w * h)
        maske_alani = float(t.alan) if t.alan > 0 else kutu_alani
        if maske_alani < kare_alani * 0.00020 or maske_alani > kare_alani * 0.28:
            continue
        if w > gen * 0.80 or h > yuk * 0.80:
            continue
        en_boy = max(w, h) / max(min(w, h), 1)
        if en_boy > 14.0:
            continue
        # Poligon maskesi kutuya göre aşırı boş/ince şerit ise (ör. tabak kenarı yayı) ele
        if t.poligon and len(t.poligon) >= 3:
            doluluk = maske_alani / max(kutu_alani, 1.0)
            if doluluk < 0.08:
                continue

        # 3) Maske içi kenar enerjisi ve doku (düz zemin / yumuşak gölge eleme)
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(gen, x + w), min(yuk, y + h)
        if x1 <= x0 or y1 <= y0:
            continue

        tam_maske = _maske_olustur(t, yuk, gen)
        roi_m = tam_maske[y0:y1, x0:x1] > 0
        if not np.any(roi_m):
            continue

        roi_grad = grad[y0:y1, x0:x1][roi_m]
        roi_gri = gri[y0:y1, x0:x1][roi_m]
        if roi_grad.size >= 16:
            p95_grad = float(np.percentile(roi_grad, 95))
            std_gri = float(roi_gri.std())
            # Düz boyalı zemin veya yumuşak gölge: belirgin metal kenarı/parlaklığı yok
            if p95_grad < 18.0 and std_gri < 9.0:
                continue

        # 4) Boş zemin kalibrasyonu ile yardımcı doğrulama (boş tabak/kapta 0 ürün)
        if fark_haritasi is not None:
            roi_fark = fark_haritasi[y0:y1, x0:x1][roi_m]
            if roi_fark.size >= 16:
                degisen_oran = float(np.mean(roi_fark >= 18))
                p90_fark = float(np.percentile(roi_fark, 90))
                if degisen_oran < 0.14 and p90_fark < 26.0:
                    continue

        gecerli.append(t)

    return tanima._tekrar_tespitleri_ele(gecerli)


class HibritTanima:
    """
    YOLO11-seg Instance Segmentation ve OpenCV'yi birlikte yöneten hibrit tanıyıcı.

    Model bulunmadığında yalnızca OpenCV çalışır; model yüklendiğinde her örnek için
    ayrı segmentasyon maskesi (poligon) ve sınıf/güven üretir.
    """

    def __init__(
        self,
        model_yolu: str | Path | None = None,
        *,
        sinif_haritasi: dict[int, tuple[int, str]] | None = None,
        giris_boyutu: int = 640,
        iou_esik: float = 0.50,
        guven_esik: float | None = None,
        mod: str | None = None,
    ):
        yol_str = str(model_yolu) if model_yolu is not None else os.environ.get("VISION_YOLO_MODEL", "").strip()
        self.model_yolu: Path | None = Path(yol_str) if yol_str else None
        self.sinif_haritasi = sinif_haritasi if sinif_haritasi is not None else _sinif_haritasi_yukle()
        self.giris_boyutu = int(giris_boyutu)
        self.iou_esik = float(iou_esik)
        esik = VARSAYILAN_YOLO_GUVEN if guven_esik is None else float(guven_esik)
        self.guven_esik = min(max(esik, 0.25), 0.98)
        # yolo_oncelikli: eğitilmiş YOLO11-seg birincildir (siyah/beyaz/tabak kenarı ayrımı için en sağlam)
        # hibrit: OpenCV + YOLO birleştirme
        self.hibrit_mod = (mod or os.environ.get("VISION_YOLO_MOD", "yolo_oncelikli")).strip().lower()
        self._arka_uc: str = "opencv"
        self._model = None
        self._hata: str | None = None
        self._yukle()

    def guven_esigi_ayarla(self, yeni_esik: float) -> float:
        """YOLO güven eşiğini canlı olarak [0.25, 0.98] aralığında günceller."""
        self.guven_esik = round(min(max(float(yeni_esik), 0.25), 0.98), 3)
        return self.guven_esik

    def yeniden_yukle(self, model_yolu: str | Path | None) -> dict:
        """Servisi yeniden başlatmadan yeni eğitilmiş YOLO11-seg modelini (.onnx / .pt) canlı yükler."""
        self._model = None
        self._arka_uc = "opencv"
        self._hata = None
        yol_str = str(model_yolu).strip() if model_yolu is not None else ""
        self.model_yolu = Path(yol_str) if yol_str else None
        self._yukle()
        return self.durum()

    def _yukle(self) -> None:
        if self.model_yolu is None:
            return
        if not self.model_yolu.is_file():
            self._hata = f"Model dosyası bulunamadı: {self.model_yolu}"
            log.info("YOLO modeli bulunamadı (%s); OpenCV modunda devam ediliyor.", self.model_yolu)
            return
        uzanti = self.model_yolu.suffix.lower()
        if uzanti == ".onnx":
            try:
                import onnxruntime as ort
                self._model = ort.InferenceSession(
                    str(self.model_yolu), providers=["CPUExecutionProvider"],
                )
                self._arka_uc = "onnxruntime"
                log.info("YOLO11-seg ONNX modeli CPU üzerinde yüklendi: %s", self.model_yolu)
            except Exception as hata:
                self._hata = f"ONNX yükleme hatası: {hata}"
                log.warning("YOLO ONNX yüklenemedi (%s); OpenCV kullanılacak.", hata)
        elif uzanti == ".pt":
            try:
                from ultralytics import YOLO
                self._model = YOLO(str(self.model_yolu))
                self._arka_uc = "ultralytics"
                log.info("YOLO11-seg PyTorch modeli yüklendi: %s", self.model_yolu)
            except Exception as hata:
                self._hata = f"Ultralytics yükleme hatası: {hata}"
                log.warning("YOLO .pt yüklenemedi (%s); OpenCV kullanılacak.", hata)
        else:
            self._hata = f"Desteklenmeyen model uzantısı: {uzanti}"

    @property
    def yolo_aktif(self) -> bool:
        return self._model is not None and self._arka_uc in ("onnxruntime", "ultralytics")

    def durum(self) -> dict:
        return {
            "mod": "hibrit_yolo" if self.yolo_aktif else "opencv",
            "hibritStrateji": self.hibrit_mod,
            "yoloAktif": self.yolo_aktif,
            "arkaUc": self._arka_uc,
            "modelYolu": None if self.model_yolu is None else str(self.model_yolu),
            "guvenEsik": self.guven_esik,
            "egitimDurumu": "yuklu" if self.yolo_aktif else "model_yok",
            "hata": self._hata,
        }

    def _yolo_ultralytics_tani(
        self, kare_bgr: np.ndarray, min_guven: float, siniflar: dict[int, tuple[int, str]],
    ) -> list[tanima.Tespit]:
        sonuclar = self._model.predict(
            kare_bgr, imgsz=self.giris_boyutu, conf=max(min_guven, 0.25),
            iou=self.iou_esik, device="cpu", verbose=False,
        )
        tespitler: list[tanima.Tespit] = []
        if not sonuclar:
            return tespitler
        r = sonuclar[0]
        if r.boxes is None or len(r.boxes) == 0:
            return tespitler
        xyxy = r.boxes.xyxy.cpu().numpy()
        confs = r.boxes.conf.cpu().numpy()
        clss = r.boxes.cls.cpu().numpy().astype(int)
        maske_xy = r.masks.xy if getattr(r, "masks", None) is not None else None
        for i in range(len(xyxy)):
            x0, y0, x1, y1 = [int(round(v)) for v in xyxy[i]]
            w, h = max(x1 - x0, 1), max(y1 - y0, 1)
            guven = float(confs[i])
            poligon: list[list[int]] = []
            alan = float(w * h)
            if maske_xy is not None and i < len(maske_xy) and len(maske_xy[i]) >= 3:
                pts = maske_xy[i].astype(np.int32)
                alan = float(cv2.contourArea(pts)) or alan
                eps = 0.008 * cv2.arcLength(pts, True)
                yak = cv2.approxPolyDP(pts, eps, True).reshape(-1, 2)
                poligon = [[int(pt[0]), int(pt[1])] for pt in yak] if len(yak) >= 3 else []
            eslesen = siniflar.get(int(clss[i]))
            if eslesen is None or guven < min_guven:
                continue
            uid, ad = eslesen
            tespitler.append(tanima.Tespit(uid, ad, guven, (x0, y0, w, h), alan, durum="tanindi", poligon=poligon))
        return tanima._tekrar_tespitleri_ele(tespitler)

    def _yolo_onnx_tani(
        self, kare_bgr: np.ndarray, min_guven: float, siniflar: dict[int, tuple[int, str]],
    ) -> list[tanima.Tespit]:
        """Standart YOLO11-seg / YOLOv8-seg ONNX CPU çıkarımı (kutular + örnek segmentasyon maskeleri)."""
        yuk, gen = kare_bgr.shape[:2]
        boy = self.giris_boyutu
        olcek = min(boy / gen, boy / yuk)
        yg, yy = int(round(gen * olcek)), int(round(yuk * olcek))
        pad_x, pad_y = (boy - yg) // 2, (boy - yy) // 2
        tuval = np.full((boy, boy, 3), 114, dtype=np.uint8)
        tuval[pad_y:pad_y + yy, pad_x:pad_x + yg] = cv2.resize(kare_bgr, (yg, yy))
        rgb = cv2.cvtColor(tuval, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        giris = np.transpose(rgb, (2, 0, 1))[None, ...]

        giris_adi = self._model.get_inputs()[0].name
        ciktilar = self._model.run(None, {giris_adi: giris})
        det = ciktilar[0][0]
        proto = ciktilar[1][0] if len(ciktilar) >= 2 and ciktilar[1].ndim == 4 else None
        if det.ndim != 2 or det.shape[0] < 5:
            return []
        det = det.T
        n_sinif = len(siniflar)
        sinif_skor = det[:, 4:4 + n_sinif]
        sinif_id = np.argmax(sinif_skor, axis=1)
        guvenler = sinif_skor[np.arange(len(det)), sinif_id]
        sec = guvenler >= max(min_guven, 0.25)
        if not np.any(sec):
            return []

        secili = det[sec]
        sinif_id = sinif_id[sec]
        guvenler = guvenler[sec]
        # OpenCV NMS ile hızlı kutu ayıklama (maske çözmeden önce gereksiz adayları ele).
        nms_kutular = [
            [float(cx - bw / 2.0), float(cy - bh / 2.0), float(bw), float(bh)]
            for cx, cy, bw, bh in secili[:, :4]
        ]
        indeksler = cv2.dnn.NMSBoxes(nms_kutular, [float(g) for g in guvenler], max(min_guven, 0.25), self.iou_esik)
        if len(indeksler) == 0:
            return []

        tespitler: list[tanima.Tespit] = []
        for idx in np.array(indeksler).flatten():
            cx, cy, bw, bh = secili[idx, :4]
            px0, py0, px1, py1 = cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0
            x0 = max(0, int(round((px0 - pad_x) / olcek)))
            y0 = max(0, int(round((py0 - pad_y) / olcek)))
            w = max(int(round(bw / olcek)), 1)
            h = max(int(round(bh / olcek)), 1)
            cid = int(sinif_id[idx])
            g = float(guvenler[idx])

            poligon: list[list[int]] = []
            alan = float(w * h)
            if proto is not None and secili.shape[1] >= 4 + n_sinif + proto.shape[0]:
                katsayi = secili[idx, 4 + n_sinif:4 + n_sinif + proto.shape[0]]
                m_alan, m_pol = _onnx_maske_coz(katsayi, proto, (px0, py0, px1, py1), boy, pad_x, pad_y, olcek, gen, yuk)
                if m_alan > 0:
                    alan, poligon = m_alan, m_pol

            eslesen = siniflar.get(cid)
            if eslesen is None or g < min_guven:
                continue
            uid, ad = eslesen
            tespitler.append(tanima.Tespit(uid, ad, g, (x0, y0, w, h), alan, durum="tanindi", poligon=poligon))
        return tanima._tekrar_tespitleri_ele(tespitler)

    def tani(
        self,
        kare_bgr: np.ndarray,
        depo: tanima.ProfilDeposu,
        min_guven: float = 0.5,
        zemin_bgr: np.ndarray | None = None,
    ) -> list[tanima.Tespit]:
        """
        Model yoksa doğrudan OpenCV çalışır. Model yüklüyse varsayılan `yolo_oncelikli` modda
        YOLO11-seg tüm nesneleri örnek maskeleriyle tespit eder; boş zemin kalibrasyonu,
        maske geometrisi, gölge/kenar enerjisi ve Camo filigran filtresiyle doğrular.
        """
        if not self.yolo_aktif:
            return tanima.tani(kare_bgr, depo, min_guven=min_guven, zemin_bgr=zemin_bgr)

        siniflar = _depo_sinif_coz(depo, self.sinif_haritasi)
        etkin_esik = max(float(min_guven), float(self.guven_esik))
        aday_esik = min(etkin_esik, SOMUN_ALT_GUVEN, CIVATA_ALT_GUVEN)
        try:
            yolo_ham = (
                self._yolo_ultralytics_tani(kare_bgr, aday_esik, siniflar)
                if self._arka_uc == "ultralytics"
                else self._yolo_onnx_tani(kare_bgr, aday_esik, siniflar)
            )
            yolo_ham = _guvene_gore_suz(yolo_ham, kare_bgr, etkin_esik)
            yolo_t = _yolo_tespit_dogrula(yolo_ham, kare_bgr, zemin_bgr=zemin_bgr)
            if self.hibrit_mod == "yolo_oncelikli":
                # Pil ve kancalı vida modelin bilmediği ürünlerdir: renk ve şekilleriyle ayrıca aranır.
                return renkli.birlestir(yolo_t, renkli.tani(kare_bgr, renkli.urunleri_coz(depo)))
            cv_tespitler = tanima.tani(kare_bgr, depo, min_guven=min_guven, zemin_bgr=zemin_bgr)
            return _hibrit_birlestir(cv_tespitler, yolo_t)
        except Exception as hata:
            log.warning("YOLO11-seg çıkarımı başarısız (%s); OpenCV geri dönüşü kullanılıyor.", hata)
            return tanima.tani(kare_bgr, depo, min_guven=min_guven, zemin_bgr=zemin_bgr)
