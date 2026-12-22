"""
Klasik görüntü işleme ile ürün tanıma (OpenCV, eğitim verisi gerektirmez).

Fikir: sabit kameranın düz zeminde gördüğü nesneler arka plandan ayrılır, her nesne için
renk / şekil / boyut özellikleri çıkarılır ve öğretilmiş ürün profilleriyle karşılaştırılır.
Civata ile somunu ayıran şey şekildir (somunun deliği var, civata uzun), vidayı rondeladan
ayıran şey de rengi ve deliğidir — bu yüzden renk, delik, kontur ve en-boy oranı birlikte kullanılır.

Güven: en yakın profilin benzerliği, diğer profillerin ve bir "bilinmiyor" sınıfının toplamına
oranlanır. Hiçbir profile yakın olmayan nesne (el, kablo, başka bir parça) düşük güven alır
ve ürün olarak raporlanmaz.
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import uuid
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

log = logging.getLogger(__name__)

# Özellik sırası — profil dosyasıyla birebir aynı olmalıdır.
OZELLIK_ADLARI = [
    "ton_cos", "ton_sin", "parlaklik", "doygunluk",
    "yuvarlaklik", "doluluk", "en_boy", "delik", "kose", "boyut",
]
OZELLIK_SAYISI = len(OZELLIK_ADLARI)

# Özelliklerin önemi: delik ve en-boy şekli, ton ve parlaklık rengi belirler.
AGIRLIK = np.array([1.2, 1.2, 1.0, 0.8, 1.0, 0.8, 1.2, 1.8, 0.8, 1.6])
_AGIRLIK_TOPLAM = float(np.sum(AGIRLIK))
_AGIRLIK_ORAN_KOK = np.sqrt(AGIRLIK / (_AGIRLIK_TOPLAM / OZELLIK_SAYISI))
_AGIRLIK_NORM_KOK = np.sqrt(AGIRLIK / _AGIRLIK_TOPLAM)

# Örnek sayısı az olduğunda sapma tahmini güvenilmez; bu alt sınırlar aşırı keskin
# (kırılgan) profilleri önler. Gerçek kamerada ışık/zemin değişimi (parlaklık), silindirik
# civata gövdesindeki yan gölge (doluluk) ve kamera mesafesi (boyut) için makul tolerans sağlanır.
SAPMA_TABANI = np.array([0.08, 0.08, 0.09, 0.08, 0.045, 0.075, 0.11, 0.35, 0.09, 0.015])

# Geometrik özellik indeksleri: yuvarlaklik(4), doluluk(5), en_boy(6), delik(7), kose(8), boyut(9).
_GEO_INDEKS = np.array([4, 5, 6, 7, 8, 9], dtype=np.int32)
_GEO_AGIRLIK = AGIRLIK[_GEO_INDEKS]
_GEO_AGIRLIK_TOPLAM = float(np.sum(_GEO_AGIRLIK))
_GEO_ORAN_KOK = np.sqrt(_GEO_AGIRLIK / (_GEO_AGIRLIK_TOPLAM / len(_GEO_INDEKS)))

# Bu uzaklığın üstü "hiçbir ürün değil" sayılır (bilinmiyor sınıfının uzaklığı).
BILINMIYOR_UZAKLIK = 3.2

# Benzerlik eğrisinin keskinliği: küçük değer, birbirine yakın iki ürünü (civata/vida) daha net ayırır.
# "Bilinmiyor" sınıfı aynı ölçekte bu uzaklığın yarısında (1.6) başlar.
KESKINLIK = 0.6

# Tek-eksen aykırılık cezası: 9 özellik uyup tek özellik aşırı aykırıysa (|z_w| > AYKIRI_Z_ESIK)
# veya topolojik delik uyuşmazlığı varsa (delikli profil vs deliksiz aday), yabancı nesne reddedilir.
AYKIRI_Z_ESIK = 3.65
AYKIRI_Z_KATSAYI = 0.8
DELIK_UYUSMAZLIK_CEZASI = 1.6

# Belirsizlik ve çakışma eşikleri (ortam değişkenleriyle yapılandırılabilir).
MIN_GUVEN_FARK = float(os.environ.get("VISION_MIN_GUVEN_FARK", "0.15"))
TEKRAR_IOU_ESIK = float(os.environ.get("VISION_TEKRAR_IOU", "0.65"))

# Kullanıcıya gösterilen standart belirsizlik / temas / üst üste uyarı metinleri.
UYARI_TANINAMADI = "Nesne güvenilir şekilde tanımlanamadı."
UYARI_TEMAS = "Ürünler birbirine temas ediyor olabilir."
UYARI_UST_USTE = "Ürünler üst üste bulunuyor olabilir."
UYARI_AYIRIN = "Lütfen ürünleri ayırarak tekrar deneyiniz."

# Çoklu-küme (multi-prototype) sınırları: bir ürün birden fazla belirgin duruş/görünümle
# öğretildiyse (ör. yatay + dik civata) otomatik olarak en fazla bu kadar alt-kümeye ayrılır.
AZAMI_ALT_KUME = 3

# Tek bir nesnenin kare içindeki alan sınırları (kare alanına oran).
# Nesnenin zeminden farkının en belirgin %10'luk dilimi en az bu kadar olmalı (soluk leke elemesi).
# En soluk ürün (gümüş rondela) ~60, köşe kararması lekeleri ~40 civarındadır.
SOLUK_LEKE_FARKI = 50

# Zeminden bu farkın (aydınlatma düzeltmesi sonrası, 0–255) altı nesne sayılmaz.
ESIK_TABANI = 18
ESIK_TAVANI = 50

# Değen parçaları ayırırken mesafe dönüşümünün bu oranın üstündeki bölgeleri parça çekirdeği sayılır.
AYIRMA_CEKIRDEGI = 0.7
AZAMI_AYIRMA_PARCA = 32
DELIK_YUVARLAKLIK_ESIK = 0.75   # ızgara boşlukları (~0.65) yerine gerçek yuvarlak delikleri (~0.90) seçer
NESNE_KESKINLIK_ORANI = 3.2     # ham kenar gradyanı / |ΔL|: gerçek metal > 4.0, gölge penumbrası ~2.0

MIN_ALAN_ORANI = 0.00045
MAX_ALAN_ORANI = 0.45


@dataclass
class Nesne:
    kutu: tuple[int, int, int, int]            # x, y, w, h
    alan: float
    ozellik: np.ndarray
    kontur: np.ndarray = field(repr=False, default_factory=lambda: np.zeros((0, 1, 2), np.int32))
    kaynak_durum: str = "tekil"                # tekil | temas | ust_uste


@dataclass
class Tespit:
    urun_id: int | None
    urun_adi: str | None
    guven: float
    kutu: tuple[int, int, int, int]
    alan: float
    durum: str = "tanindi"                     # tanindi | bilinmiyor | belirsiz | temas | ust_uste
    uyarilar: list[str] = field(default_factory=list)
    poligon: list[list[int]] = field(default_factory=list)

    def sozluk(self) -> dict:
        veri = {
            "urunId": self.urun_id, "urunAdi": self.urun_adi, "guven": round(self.guven, 3),
            "kutu": list(self.kutu), "alan": round(self.alan, 1),
            "durum": self.durum, "uyarilar": list(self.uyarilar),
        }
        if self.poligon:
            veri["poligon"] = self.poligon
        return veri


# ───────────────────────────── Nesne bulma ─────────────────────────────

ZEMIN_SEVIYESI = np.float32(225.0)   # aydınlatma düzeltmesinden sonra açık zeminin her kanaldaki seviyesi
PARLAMA_V_ESIK = 235                 # metalik speküler parlama için alt parlaklık (HSV V) sınırı
PARLAMA_S_ESIK = 40                  # speküler parlama akromatiktir (düşük doygunluk, HSV S)
GOLGE_KROMA_ESIK = 6.0               # CIE-Lab ΔC bunun altındaysa piksel zeminle aynı renk tonundadır (gölge adayı)
GOLGE_NESNE_KROMA = 12.0             # bileşenin renkli (somun vb.) sayılması için P80(ΔC) eşiği
OGRETME_MIN_NETLIK = 15.0            # ürün öğretme karesi için en düşük Laplacian netlik varyansı
OGRETME_MIN_ALAN_ORANI = 0.35        # öğretme karesinde en büyük nesneye oranla en küçük örnek alanı


def _cekirdek_boyutu(sekil: tuple[int, ...], temel_480: int, en_kucuk: int = 3) -> int:
    """Morfoloji/bulanıklık çekirdek boyutunu görüntü çözünürlüğüne uyarlar (640×480'de temel_480)."""
    olcek = min(sekil[0], sekil[1]) / 480.0
    k = max(en_kucuk, int(round(temel_480 * olcek)))
    return k if k % 2 == 1 else k + 1


EL_EN_KUCUK_ALAN_ORANI = 0.035   # karenin bu oranından küçük ten rengi bölge el değil, üründür


def cilt_maskesi(kare_bgr: np.ndarray) -> np.ndarray:
    """Cilt tonundaki pikseller (YCrCb eşiği). Çekirdek boyutları çözünürlüğe uyarlanır."""
    ycc = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2YCrCb)
    cilt = cv2.inRange(ycc, (40, 140, 85), (255, 180, 130))
    k_ac = _cekirdek_boyutu(kare_bgr.shape, 5, 3)
    k_gen = _cekirdek_boyutu(kare_bgr.shape, 7, 3)
    cilt = cv2.morphologyEx(cilt, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_ac, k_ac)))
    cilt = cv2.dilate(cilt, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_gen, k_gen)))
    # Pil etiketi, pirinç vida gibi ten rengine benzeyen ürünler de bu renk aralığına girer. El, ürünlerden
    # çok daha büyüktür: yalnızca el büyüklüğündeki bölgeler cilt sayılır.
    _, etiketler, istat, _ = cv2.connectedComponentsWithStats(cilt)
    buyuk = istat[:, cv2.CC_STAT_AREA] >= EL_EN_KUCUK_ALAN_ORANI * cilt.size
    buyuk[0] = False   # arka plan
    return np.where(buyuk[etiketler], 255, 0).astype(np.uint8)


def _zemin_haritasi(kare_bgr: np.ndarray) -> np.ndarray:
    """Büyük çekirdekli medyan + Gaussian ile sahnenin yerel zemin ışık haritasını çıkarır."""
    yuk, gen = kare_bgr.shape[:2]
    # Zemin ışık haritası düşük frekanslıdır; yüksek çözünürlükte sabit ~120 px kısa kenara inmek
    # doğruluğu koruyarak medianBlur maliyetini 3–4× düşürür.
    olcek = max(4, min(yuk, gen) // 120)
    kucuk = cv2.resize(kare_bgr, (max(gen // olcek, 8), max(yuk // olcek, 8)), interpolation=cv2.INTER_AREA)
    k = max(3, int(min(kucuk.shape[:2]) * 0.22) | 1)
    harita = cv2.medianBlur(kucuk, k)
    harita = cv2.GaussianBlur(harita, (0, 0), k / 4)
    return cv2.resize(harita, (gen, yuk), interpolation=cv2.INTER_LINEAR)


def _aydinlatma_normalle(
    kare_bgr: np.ndarray, zemin_bgr: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Aydınlatma gradyanını düzeltir ve normalleştirilmiş (kare, hedef_zemin_bgr_tek_renk) çiftini döndürür.

    `zemin_bgr` verilirse referans boş zemin kullanılır (kalibreli mod). Koyu zemin üstünde parlak
    metal parçalar varsa 255'e kırpmayı önlemek için kazanç otomatik sınırlanır; açık ve loş
    sahnelerde zemin sabit ZEMIN_SEVIYESI (225) düzeyine çekilir.
    """
    yuk, gen = kare_bgr.shape[:2]
    if zemin_bgr is not None:
        if zemin_bgr.shape[:2] != (yuk, gen):
            ref = cv2.resize(zemin_bgr, (gen, yuk), interpolation=cv2.INTER_AREA)
        else:
            ref = zemin_bgr
        k_bul = _cekirdek_boyutu(kare_bgr.shape, 5, 3)
        harita_u8 = cv2.GaussianBlur(ref, (k_bul, k_bul), 0)
    else:
        harita_u8 = _zemin_haritasi(kare_bgr)

    harita_guvenli = np.maximum(harita_u8, 8)
    zemin_ort = np.median(harita_u8[::8, ::8].reshape(-1, 3), axis=0).astype(np.float32)
    zemin_parlaklik = float(zemin_ort.mean())
    # Tek bir küçük/ince nesne karenin %1'inden az yer kaplayabilir (ör. fotoğraftan tek nesne öğretirken);
    # %99 yerine %99.9 yüzdelik kullanılarak koyu zemindeki tekil parlak metal nesneler kırpılmaz.
    p999 = float(np.percentile(kare_bgr[::2, ::2], 99.9))
    acik_kazanc = float(ZEMIN_SEVIYESI) / max(zemin_parlaklik, 8.0)

    if zemin_parlaklik < 120.0 and p999 * acik_kazanc > 265.0:
        # Koyu zemin + parlak metal: 225'e çekmek metali 255'e kırpar; yerel gradyanı zemin
        # ortalamasına normalleştirip gerçek metal parlaklığını koruyoruz.
        hedef = np.maximum(zemin_ort, 8.0)
        duz_kanallar = [
            cv2.divide(kare_bgr[..., c], harita_guvenli[..., c], scale=float(hedef[c]))
            for c in range(3)
        ]
        duz = cv2.merge(duz_kanallar)
        zemin_renk = np.clip(hedef, 0, 255).astype(np.uint8)
    else:
        # OpenCV SIMD uint8 bölmesi: float32 geçici bellek tahsisi olmadan 2–3× hızlı ve kırpmalı.
        duz = cv2.divide(kare_bgr, harita_guvenli, scale=float(ZEMIN_SEVIYESI))
        zemin_renk = np.array([int(ZEMIN_SEVIYESI)] * 3, dtype=np.uint8)

    return duz, zemin_renk


def isik_duzelt(kare_bgr: np.ndarray, zemin_bgr: np.ndarray | None = None) -> np.ndarray:
    """Zemin ışık haritasını çıkarıp kareyi kararlı bir aydınlatma seviyesine normalleştirir."""
    duz, _ = _aydinlatma_normalle(kare_bgr, zemin_bgr=zemin_bgr)
    return duz


# ───────────────────────────── Sayım alanları ─────────────────────────────
# Kamerada kapların kenarı, masa ve çevredeki eşyalar da görünür. Kullanıcı kapların iç kısmını
# "sayım alanı" olarak işaretler; alan dışı boş zemin sayılır ve hiçbir nesne orada aranmaz.
# Alanlar kareden bağımsız oranlarla (0–1) tutulur: kamera çözünürlüğü değişse de geçerlidir.

AZAMI_ALAN = 6
EN_KUCUK_ALAN_KENARI = 0.03   # karenin kenarına oranla


def alan_gecerli_mi(alan: dict) -> bool:
    try:
        x, y, g, h = (float(alan[k]) for k in ("x", "y", "g", "h"))
    except (KeyError, TypeError, ValueError):
        return False
    return (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and g >= EN_KUCUK_ALAN_KENARI and h >= EN_KUCUK_ALAN_KENARI
            and x + g <= 1.0 + 1e-6 and y + h <= 1.0 + 1e-6)


# ───────────────────────────── Zemin uyarlama ─────────────────────────────
# Kalibrasyon referansı piksel piksel kullanılırsa web kamerasının birkaç piksellik titremesi ve otomatik
# pozlaması kap kenarlarında, parlamalarda sahte nesne üretir. Referans her karede kareye hizalanır,
# parlaklığı eşitlenir ve her piksel referansın küçük komşuluğuyla karşılaştırılır. Kamera ya da kaplar
# belirgin biçimde yer değiştirdiyse referans artık geçersizdir: kullanılmaz ve uyumsuz bildirilir.

ZEMIN_AZAMI_KAYMA = 0.025    # kare kenarına oranla (640 px'te 16 px)
ZEMIN_TOLERANS_FARKI = 20    # komşuluk aralığının dışına bu kadar taşan piksel "değişmiş" sayılır
ZEMIN_DEGISIM_ORANI = 0.22   # masaya çok sayıda parça konması kalibrasyonu bozmasın; yalnızca kurulum kayınca uyumsuz olur


def zemin_uyarla(kare_bgr: np.ndarray, zemin_bgr: np.ndarray | None) -> tuple[np.ndarray | None, bool]:
    """
    Referans boş zemini bu kareye uyarlar: (kullanılacak referans, uyumlu mu).

    Uyumsuzsa referans None döner; tanıma otomatik ışık haritasıyla sürer.
    """
    if zemin_bgr is None:
        return None, True
    yuk, gen = kare_bgr.shape[:2]
    ref_yuk, ref_gen = zemin_bgr.shape[:2]
    # Kamera çözünürlüğü/en-boy oranı değiştiyse (ör. 4:3 USB kameradan 16:9 Camo'ya geçiş)
    # eski kalibrasyon geçersizdir.
    if abs((ref_gen / max(ref_yuk, 1)) - (gen / max(yuk, 1))) > 0.08:
        return None, False
    ref = zemin_bgr if (ref_yuk, ref_gen) == (yuk, gen) else cv2.resize(
        zemin_bgr, (gen, yuk), interpolation=cv2.INTER_AREA)

    g_ref = cv2.cvtColor(ref, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g_kare = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Düz siyah/beyaz dokusuz zeminlerde phaseCorrelate anlamsız (gen/2, yuk/2) kayma ve
    # ~0 yanıt üretir; yalnızca dokulu referans ve anlamlı korelasyon zirvesinde kayma denetle.
    if float(g_ref.std()) >= 4.0:
        (dx, dy), yanit = cv2.phaseCorrelate(g_ref, g_kare, cv2.createHanningWindow((gen, yuk), cv2.CV_32F))
        if yanit >= 0.05 and max(abs(dx), abs(dy)) > ZEMIN_AZAMI_KAYMA * max(yuk, gen):
            return None, False
        if yanit < 0.05:
            dx, dy = 0.0, 0.0
    else:
        dx, dy = 0.0, 0.0
    hizali = (
        cv2.warpAffine(ref, np.float32([[1, 0, dx], [0, 1, dy]]), (gen, yuk), borderMode=cv2.BORDER_REPLICATE)
        if (abs(dx) > 0.25 or abs(dy) > 0.25) else ref
    )

    # Otomatik pozlama: kanal başına medyan parlaklık eşitlenir (çok koyu zeminde sıfıra bölmeden).
    ref_med = np.median(hizali.reshape(-1, 3), axis=0)
    if float(ref_med.mean()) >= 12.0:
        kazanc = np.median(kare_bgr.reshape(-1, 3), axis=0) / np.maximum(ref_med, 1.0)
        hizali = np.clip(hizali.astype(np.float32) * np.clip(kazanc, 0.8, 1.25), 0, 255).astype(np.uint8)

    k = _cekirdek_boyutu(kare_bgr.shape, 5, 3)
    cekirdek = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    en_az, en_cok = cv2.erode(hizali, cekirdek), cv2.dilate(hizali, cekirdek)
    kare_i = kare_bgr.astype(np.int16)
    tasma = np.maximum(en_az.astype(np.int16) - kare_i, kare_i - en_cok.astype(np.int16)).max(axis=2)
    if float(np.count_nonzero(tasma > ZEMIN_TOLERANS_FARKI)) / tasma.size > ZEMIN_DEGISIM_ORANI:
        return None, False
    # Komşuluk aralığına kırpılmış referans: titreşen kenar ve parlama zemine eşitlenir, parçalar korunur.
    return np.clip(kare_bgr, en_az, en_cok), True


def alan_maskesi(sekil: tuple[int, ...], alanlar: list[dict]) -> np.ndarray:
    """Alanların içi 255, dışı 0 olan maske."""
    yuk, gen = sekil[:2]
    maske = np.zeros((yuk, gen), np.uint8)
    for a in alanlar:
        x0, y0 = int(round(a["x"] * gen)), int(round(a["y"] * yuk))
        x1, y1 = int(round((a["x"] + a["g"]) * gen)), int(round((a["y"] + a["h"]) * yuk))
        maske[max(y0, 0):min(y1, yuk), max(x0, 0):min(x1, gen)] = 255
    return maske


def alan_disini_sil(kare_bgr: np.ndarray, alanlar: list[dict] | None,
                    zemin_bgr: np.ndarray | None = None) -> np.ndarray:
    """
    Sayım alanlarının dışını boş zeminle doldurur; alan yoksa kare aynen döner.

    Kalibreli zeminde dış kısım referans boş karenin kendisiyle doldurulur (ışık düzeltmesinden sonra
    tam zemin olur). Kalibrasyon yoksa karenin yumuşak ışık haritası kullanılır: keskin kenar
    (kap duvarı, masa eşyası) kalmaz, aydınlatma düzeltmesi de bozulmaz.
    """
    if not alanlar or kare_bgr is None or kare_bgr.ndim != 3:
        return kare_bgr
    maske = alan_maskesi(kare_bgr.shape, alanlar)
    yuk, gen = kare_bgr.shape[:2]
    if zemin_bgr is not None:
        dolgu = zemin_bgr if zemin_bgr.shape[:2] == (yuk, gen) else cv2.resize(
            zemin_bgr, (gen, yuk), interpolation=cv2.INTER_AREA)
    else:
        dolgu = _zemin_haritasi(kare_bgr)
    sonuc = kare_bgr.copy()
    dis = maske == 0
    sonuc[dis] = dolgu[dis]
    return sonuc


def _parlama_onar(maske: np.ndarray, hsv: np.ndarray, zemin_v: int) -> np.ndarray:
    """
    Metal yüzeylerdeki speküler parlamaların (yüksek V, düşük S) nesne maskesinde açtığı boşlukları
    onarır. Somun/rondela gibi delikli parçaların kapalı iç deliklerinin ortasında yüzen parlak
    lekeler (delik alanının %65'inden küçük) gerçek deliği kapatmamak için atlanır.
    """
    v_alt = max(PARLAMA_V_ESIK, zemin_v + 12)
    if v_alt > 255:
        return maske
    parlama = cv2.inRange(hsv, (0, 0, v_alt), (180, PARLAMA_S_ESIK, 255))
    if not np.any(parlama):
        return maske

    k_temas = _cekirdek_boyutu(maske.shape, 5, 3)
    nesne_cevre = cv2.dilate(maske, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_temas, k_temas)))
    yuk, gen = maske.shape[:2]

    # Kapalı iç delikleri (maske == 0 olup kare kenarına değmeyen boşluklar) tespit et.
    bos_sayi, bos_etiket, bos_istat, _ = cv2.connectedComponentsWithStats((maske == 0).astype(np.uint8))
    kapali_delikler: dict[int, int] = {}
    for bi in range(1, bos_sayi):
        bx, by, bw, bh, balan = bos_istat[bi]
        if bx > 0 and by > 0 and bx + bw < gen and by + bh < yuk:
            kapali_delikler[bi] = int(balan)

    sayi, etiketler, istat, _ = cv2.connectedComponentsWithStats(parlama)
    azami_parlama = 0.03 * yuk * gen
    sonuc = maske.copy()
    for i in range(1, sayi):
        alan = int(istat[i, cv2.CC_STAT_AREA])
        if alan > azami_parlama:
            continue
        leke = etiketler == i
        if not np.any(nesne_cevre[leke] > 0):
            continue
        # Parlama kapalı bir deliğin içinde kalıyor ve deliğin büyük kısmını kaplamıyorsa deliği koru.
        bos_idler = bos_etiket[leke]
        ic_idler = [int(b) for b in np.unique(bos_idler) if int(b) in kapali_delikler]
        if len(ic_idler) == 1 and int(np.count_nonzero(bos_idler == ic_idler[0])) >= int(0.8 * alan):
            delik_alan = kapali_delikler[ic_idler[0]]
            if delik_alan >= 1.5 * alan:
                continue
        sonuc[leke] = 255
    return sonuc


GOLGE_ARTIGI_ORANI = 0.25   # gölge silinince kopan, ana gövdenin bu oranından küçük soluk parça artıktır
GOLGE_ARTIGI_KROMA_ORANI = 0.65   # soluk: renk farkı gövdeninkinin bu oranından az


def _golge_temizle(
    maske: np.ndarray,
    lab_duz: np.ndarray,
    lab_zemin: np.ndarray,
    kare_ham_bgr: np.ndarray | None = None,
) -> np.ndarray:
    """
    CIE-Lab parlaklık (ΔL) ve kromatiklik (ΔC) farkıyla nesnelere yapışan gölgeleri bastırır:
    1) Renkli bileşenlerde (ör. somun) yapışık akromatik koyu bölgeyi inceler: ham kenar keskinlik
       oranı (|∇L_ham| / |ΔL|) düşükse gölge olarak siler; yüksekse (somuna değen gri vida/civata/
       rondela) silmek yerine iki parçayı temas sınırından ayırır.
    2) Akromatik bileşenlerde yalnızca keskin nesnelere yapışan düşük gradyanlı yarı-gölge (penumbra)
       kuyruklarını temizler; Sobel ve Lab farkı yalnızca her bileşenin küçük ROI'sinde hesaplanır.
    """
    sayi, etiketler, istat, _ = cv2.connectedComponentsWithStats(maske)
    if sayi <= 1:
        return maske

    sonuc = maske.copy()
    yuk, gen = maske.shape[:2]
    kare_alani = float(yuk * gen)
    k_inc = _cekirdek_boyutu(maske.shape, 3, 3)
    inc_cekirdek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_inc, k_inc))
    lz0, lz1, lz2 = float(lab_zemin[0]), float(lab_zemin[1]), float(lab_zemin[2])

    for i in range(1, sayi):
        x, y, w, h, alan = istat[i]
        if alan < 30:
            continue
        bolge = etiketler[y:y + h, x:x + w] == i
        roi_lab = lab_duz[y:y + h, x:x + w].astype(np.float32)
        b_dl = roi_lab[..., 0] - lz0
        b_dc = np.hypot(roi_lab[..., 1] - lz1, roi_lab[..., 2] - lz2)

        dc_p80 = float(np.percentile(b_dc[bolge], 80))
        if dc_p80 >= GOLGE_NESNE_KROMA:
            # Renkli nesne + yapışık akromatik koyu bölge: gölge mi, yoksa değen gri metal parça mı?
            golge_px = bolge & (b_dc < GOLGE_KROMA_ESIK) & (b_dl < -4.0)
            if np.any(golge_px):
                renkli_kisim = (bolge & ~golge_px).astype(np.uint8) * 255
                renkli_kisim = cv2.morphologyEx(renkli_kisim, cv2.MORPH_OPEN, inc_cekirdek)
                if not np.any(renkli_kisim > 0):
                    continue

                # Koparılan akromatik bölge yeterince büyükse keskinlik oranıyla gerçek parça mı kontrol et.
                akro_u8 = golge_px.astype(np.uint8) * 255
                akro_u8 = cv2.morphologyEx(akro_u8, cv2.MORPH_OPEN, inc_cekirdek)
                akro_alan = int(np.count_nonzero(akro_u8))
                gercek_parca = False
                if kare_ham_bgr is not None and akro_alan >= max(80, int(MIN_ALAN_ORANI * kare_alani * 0.8)):
                    x0, y0 = max(x - 2, 0), max(y - 2, 0)
                    x1, y1 = min(x + w + 2, gen), min(y + h + 2, yuk)
                    l_ham = cv2.cvtColor(kare_ham_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
                    gx = cv2.Sobel(l_ham, cv2.CV_32F, 1, 0, ksize=3)
                    gy = cv2.Sobel(l_ham, cv2.CV_32F, 0, 1, ksize=3)
                    g_ham = np.hypot(gx, gy)[y - y0:y - y0 + h, x - x0:x - x0 + w]
                    dil = cv2.dilate(akro_u8, inc_cekirdek) > 0
                    er = cv2.erode(akro_u8, inc_cekirdek) > 0
                    sinir = dil & ~er & (b_dc < GOLGE_KROMA_ESIK)
                    if np.any(sinir):
                        g_p90 = float(np.percentile(g_ham[sinir], 90))
                        dl_p90 = float(np.percentile(np.abs(b_dl[akro_u8 > 0]), 90))
                        gercek_parca = (g_p90 / max(dl_p90, 1.0)) >= NESNE_KESKINLIK_ORANI

                if gercek_parca:
                    # Somuna değen gri metal parça: silmek yerine 2 px sınır kesimiyle ayrı nesne yap.
                    renkli_gen = cv2.dilate(renkli_kisim, inc_cekirdek)
                    akro_ayri = np.where((akro_u8 > 0) & (renkli_gen == 0), 255, 0).astype(np.uint8)
                    birlesik = cv2.bitwise_or(renkli_kisim, akro_ayri)
                    sonuc[y:y + h, x:x + w][bolge] = birlesik[bolge]
                else:
                    # Gölge silinince gövdeden kopan küçük, renksiz kırıntılar (gölgenin uzak ucu)
                    # ayrı bir ürün sayılmasın.
                    n_p, parca, p_istat, _ = cv2.connectedComponentsWithStats(renkli_kisim)
                    if n_p > 2:
                        govde = 1 + int(np.argmax(p_istat[1:, cv2.CC_STAT_AREA]))
                        en_buyuk = p_istat[govde, cv2.CC_STAT_AREA]
                        govde_kroma = float(np.median(b_dc[parca == govde]))
                        for p in range(1, n_p):
                            if (p_istat[p, cv2.CC_STAT_AREA] < GOLGE_ARTIGI_ORANI * en_buyuk
                                    and np.median(b_dc[parca == p]) < GOLGE_ARTIGI_KROMA_ORANI * govde_kroma):
                                renkli_kisim[parca == p] = 0
                    sonuc[y:y + h, x:x + w][bolge] = renkli_kisim[bolge]
            continue

        # Akromatik (metalik gri) bileşen: yalnızca kontrast dağılımı belirgin biçimde çift-seviyeli
        # ve keskin kenarlı bileşenlerde dış yarı-gölgeyi (penumbra) temizle.
        abs_dl = np.abs(b_dl)
        dl_p85 = float(np.percentile(abs_dl[bolge], 85))
        dl_p25 = float(np.percentile(abs_dl[bolge], 25))
        if dl_p85 < 25.0 or dl_p25 >= 0.65 * dl_p85:
            continue

        # Sobel yalnızca küçük ROI üzerinde (1 px taşma payıyla) hesaplanır: tüm kareye göre ~16× hızlı.
        x0, y0 = max(x - 1, 0), max(y - 1, 0)
        x1, y1 = min(x + w + 1, gen), min(y + h + 1, yuk)
        l_pad = lab_duz[y0:y1, x0:x1, 0].astype(np.float32)
        gx = cv2.Sobel(l_pad, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(l_pad, cv2.CV_32F, 0, 1, ksize=3)
        b_grad = np.hypot(gx, gy)[y - y0:y - y0 + h, x - x0:x - x0 + w]
        if float(np.percentile(b_grad[bolge], 90)) < 50.0:
            continue

        penumbra = (
            bolge
            & (b_dl < -4.0)
            & (b_dc < GOLGE_KROMA_ESIK)
            & (abs_dl < 0.45 * dl_p85)
            & (b_grad < 32.0)
        )
        if np.any(penumbra):
            # Koparılan bölge keskin kenarlı gerçek bir soluk metal parça ise (ör. civataya değen rondela)
            # gölge sanıp silme; yalnızca yumuşak gölge penumbrasıysa temizle.
            pen_u8 = penumbra.astype(np.uint8) * 255
            pen_alan = int(np.count_nonzero(pen_u8))
            gercek_soluk = False
            if kare_ham_bgr is not None and pen_alan >= max(80, int(MIN_ALAN_ORANI * kare_alani * 0.8)):
                px0, py0 = max(x - 2, 0), max(y - 2, 0)
                px1, py1 = min(x + w + 2, gen), min(y + h + 2, yuk)
                lh = cv2.cvtColor(kare_ham_bgr[py0:py1, px0:px1], cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
                gh = np.hypot(cv2.Sobel(lh, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(lh, cv2.CV_32F, 0, 1, ksize=3))
                gh = gh[y - py0:y - py0 + h, x - px0:x - px0 + w]
                # Penumbra yüksek gradyanlı dış kenarı hariç tuttuğu için gerçek metal kenarını
                # doğrudan bileşenin penumbra'ya komşu dış sınırında ölç.
                bolge_u8 = bolge.astype(np.uint8) * 255
                bolge_sinir = (cv2.dilate(bolge_u8, inc_cekirdek) > 0) & (cv2.erode(bolge_u8, inc_cekirdek) == 0)
                k_yakin = _cekirdek_boyutu(maske.shape, 7, 5)
                yakin_cek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_yakin, k_yakin))
                ps = bolge_sinir & (cv2.dilate(pen_u8, yakin_cek) > 0)
                if not np.any(ps):
                    ps = (cv2.dilate(pen_u8, inc_cekirdek) > 0) & (cv2.erode(pen_u8, inc_cekirdek) == 0)
                if np.any(ps):
                    g_p90 = float(np.percentile(gh[ps], 90))
                    dl_pen = float(np.percentile(abs_dl[penumbra], 90))
                    gercek_soluk = (g_p90 / max(dl_pen, 1.0)) >= NESNE_KESKINLIK_ORANI
            if not gercek_soluk:
                kalan = (bolge & ~penumbra).astype(np.uint8) * 255
                kalan = cv2.morphologyEx(kalan, cv2.MORPH_OPEN, inc_cekirdek)
                if int(np.count_nonzero(kalan)) >= max(20, int(0.35 * alan)):
                    sonuc[y:y + h, x:x + w][bolge] = kalan[bolge]

    return sonuc


# Sanal kamera (Camo vb.) sağ alt köşe filigranı ve kenar siyah şeritleri için yapılandırılabilir koruma.
FILIGRAN_MASKE_ETKIN = os.environ.get("VISION_FILIGRAN_MASKE", "1").strip().lower() not in ("0", "false", "hayir")


def _letterbox_ve_filigran_maskele(maske: np.ndarray, kare_bgr: np.ndarray, hsv: np.ndarray) -> np.ndarray:
    """
    1) Telefon/sanal kameralardaki (Camo vb.) siyah letterbox/pillarbox şeritlerini maskeden çıkarır.
    2) Sağ alt köşedeki akromatik/yarı-saydam sanal kamera filigranını (Camo logosu) eler.
    """
    yuk, gen = maske.shape[:2]
    sonuc = maske
    # Siyah letterbox / pillarbox kenar şeritleri (tamamen karanlık kenar satır/sütunları).
    gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
    satir_max = gri.max(axis=1)
    sutun_max = gri.max(axis=0)
    if int(satir_max[0]) < 8 or int(satir_max[-1]) < 8 or int(sutun_max[0]) < 8 or int(sutun_max[-1]) < 8:
        sonuc = sonuc.copy()
        sonuc[satir_max < 8, :] = 0
        sonuc[:, sutun_max < 8] = 0

    if not FILIGRAN_MASKE_ETKIN:
        return sonuc

    # Sağ alt köşe filigranı (x >= %86, y >= %76): Camo logosu gibi yarı-saydam düşük doygunluklu
    # bindirmeler bu köşeye hapsolmuştur; yalnızca tamamen bu köşe içinde kalan akromatik bileşenleri ele.
    wx0, wy0 = int(round(gen * 0.86)), int(round(yuk * 0.76))
    kose = sonuc[wy0:yuk, wx0:gen]
    if np.any(kose):
        sayi, etiketler, istat, _ = cv2.connectedComponentsWithStats(sonuc)
        degisti = False
        for i in range(1, sayi):
            bx, by, bw, bh, _ = istat[i]
            if bx >= wx0 and by >= wy0:
                bolge = (etiketler[by:by + bh, bx:bx + bw] == i)
                s_med = float(np.median(hsv[by:by + bh, bx:bx + bw, 1][bolge]))
                v_p90 = float(np.percentile(hsv[by:by + bh, bx:bx + bw, 2][bolge], 90))
                if s_med < 35.0 and v_p90 < 175.0:
                    if not degisti:
                        sonuc = sonuc.copy()
                        degisti = True
                    sonuc[by:by + bh, bx:bx + bw][bolge] = 0
    return sonuc


def nesneleri_bul(
    kare_bgr: np.ndarray,
    siniflandir=None,
    min_guven: float = 0.0,
    zemin_bgr: np.ndarray | None = None,
) -> list[Nesne]:
    """
    Düz zemin varsayımıyla kareden nesneleri ve özelliklerini çıkarır.

    `zemin_bgr` verilirse referans boş zemin kalibrasyonu kullanılır (verilmezse otomatik ışık haritası).
    `siniflandir` (özellik -> (id, ad, güven)) verilirse, tanınamayan bir blob birbirine değen
    parçalardan oluşuyor olabilir: bölünür ve parçaların hepsi tanınıyorsa ayrı nesneler olarak döner.
    """
    if kare_bgr is None or kare_bgr.size == 0 or kare_bgr.ndim != 3 or kare_bgr.shape[2] != 3:
        return []
    yuk, gen = kare_bgr.shape[:2]
    if yuk < 8 or gen < 8:
        return []
    kare_alani = float(yuk * gen)

    k_bul = _cekirdek_boyutu(kare_bgr.shape, 5, 3)
    bulanik = cv2.GaussianBlur(kare_bgr, (k_bul, k_bul), 0)

    # Aydınlatma düzeltmesi: referans zemin verilmişse onu, yoksa büyük çekirdekli medyan haritasını
    # kullanır. Koyu zemindeki parlak metaller kırpılmadan korunur.
    duzlestirilmis, zemin_renk = _aydinlatma_normalle(bulanik, zemin_bgr=zemin_bgr)

    # CIE-Lab renk uzayında zemin farkı: tek karekök (1.85²·ΔL² + 2.4²·(Δa² + Δb²)) ile
    # matematiksel olarak özdeş ama iki aşamalı hypot'tan ~2× hızlı hesaplanır.
    lab_duz = cv2.cvtColor(duzlestirilmis, cv2.COLOR_BGR2LAB)
    zemin_1px = zemin_renk.reshape(1, 1, 3)
    lab_zemin = cv2.cvtColor(zemin_1px, cv2.COLOR_BGR2LAB).astype(np.float32)[0, 0]
    zemin_v = int(cv2.cvtColor(zemin_1px, cv2.COLOR_BGR2HSV)[0, 0, 2])

    dl = lab_duz[..., 0].astype(np.float32) - lab_zemin[0]
    da = lab_duz[..., 1].astype(np.float32) - lab_zemin[1]
    db = lab_duz[..., 2].astype(np.float32) - lab_zemin[2]
    fark2 = (dl * dl) * (1.85 * 1.85) + (da * da + db * db) * (2.4 * 2.4)
    fark8 = np.clip(np.sqrt(fark2), 0.0, 255.0).astype(np.uint8)

    esik, _ = cv2.threshold(fark8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    esik = float(min(max(esik, ESIK_TABANI), ESIK_TAVANI))
    maske = np.where(fark8 > esik, 255, 0).astype(np.uint8)
    bulanik = duzlestirilmis
    hsv = cv2.cvtColor(bulanik, cv2.COLOR_BGR2HSV)

    # Metal parçaların üzerindeki parlak yansımaların maskede açtığı boşlukları onar (delik içi korunur).
    maske = _parlama_onar(maske, hsv, zemin_v)

    # Ürün elde gösterilirken el ve bilek ürüne yapışıp tek büyük nesne olur: cilt tonundaki pikseller
    # maskeden çıkarılır, geriye yalnızca ürün kalır.
    maske[cilt_maskesi(duzlestirilmis) > 0] = 0

    # Çözünürlüğe uyarlanabilir morfolojik temizleme.
    k_morf = _cekirdek_boyutu(kare_bgr.shape, 3, 3)
    cekirdek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_morf, k_morf))
    maske = cv2.morphologyEx(maske, cv2.MORPH_OPEN, cekirdek)
    maske = cv2.morphologyEx(maske, cv2.MORPH_CLOSE, cekirdek)

    # CIE-Lab tabanlı gölge temizliği (gerçek değen gri metal parçaları silmek yerine ayırır).
    maske = _golge_temizle(maske, lab_duz, lab_zemin, kare_ham_bgr=kare_bgr)
    # Siyah letterbox şeritleri ve sağ alt köşe sanal kamera filigranını (Camo) temizle.
    maske = _letterbox_ve_filigran_maskele(maske, kare_bgr, hsv)
    # Not: _golge_temizle farklı türleri 2 px kesikle ayırmış olabileceği için yalnızca OPEN uygulanır;
    # CLOSE uygulanırsa ayrılan sınır geri kapanır.

    # RETR_CCOMP: dış konturların altında delikler (somun, rondela) alt kontur olarak gelir.
    konturlar, hiyerarsi = cv2.findContours(maske, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hiyerarsi is None:
        return []
    hiyerarsi = hiyerarsi[0]

    sonuc: list[Nesne] = []

    for i, kontur in enumerate(konturlar):
        if hiyerarsi[i][3] != -1:      # alt kontur (delik) — kendi başına nesne değil
            continue

        alan = cv2.contourArea(kontur)
        oran = alan / kare_alani
        if oran < MIN_ALAN_ORANI or oran > MAX_ALAN_ORANI:
            continue

        # Zemin ışık haritasının kusurundan (köşe kararması, hafif gölge) doğan soluk lekeler gerçek bir
        # nesne değildir: gerçek parçanın zeminden farkı eşiğin belirgin biçimde üstündedir.
        # Tüm kare yerine konturun sınırlayıcı ROI'si kullanılır (hem daha hızlı hem ~50× az bellek).
        bx, by, bw, bh = cv2.boundingRect(kontur)
        # Kare kenarına yapışmış çok ince kesik şeritleri (ör. masa/örtü kenarı) ürün sayma.
        kenarda = (bx <= 2 or by <= 2 or bx + bw >= gen - 2 or by + bh >= yuk - 2)
        if kenarda and (bw < 0.025 * gen or bh < 0.025 * yuk):
            continue
        leke = np.zeros((bh, bw), np.uint8)
        cv2.drawContours(leke, [kontur - np.array([bx, by])], -1, 255, thickness=cv2.FILLED)
        if np.percentile(fark8[by:by + bh, bx:bx + bw][leke > 0], 90) < SOLUK_LEKE_FARKI:
            continue

        # Delik: bu konturun altındaki, alanı makul büyüklükte alt konturlar.
        delik = 0.0
        delik_sayisi = 0
        min_delik_alani = max(18.0, 0.00010 * kare_alani)
        alt = hiyerarsi[i][2]
        while alt != -1:
            alt_alan = cv2.contourArea(konturlar[alt])
            if alt_alan >= min_delik_alani:
                delik_sayisi += 1
                if alt_alan >= 0.04 * alan:
                    delik = 1.0
            alt = hiyerarsi[alt][0]

        nesne = Nesne(
            kutu=(bx, by, bw, bh), alan=float(alan),
            ozellik=_ozellik_cikar(kontur, alan, kare_alani, hsv, maske, delik), kontur=kontur,
        )
        if siniflandir is not None:
            _, _, tek_guven = siniflandir(nesne.ozellik)
            doluluk = float(nesne.ozellik[5])
            # İç kontrast kontrolü: parlaklık (L) dağılımı çift-seviyeli ise (ör. rondela üstünde
            # koyu vida) tekil blob yüksek güven alsa bile ayrıştırma denenmelidir.
            roi_l = lab_duz[by:by + bh, bx:bx + bw, 0]
            l_px = roi_l[(leke > 0) & (maske[by:by + bh, bx:bx + bw] > 0)]
            ic_kontrast = (
                len(l_px) >= 40
                and float(np.percentile(l_px, 90) - np.percentile(l_px, 10)) >= 38.0
            )
            # Tanınamayan blob ya da belirgin temas/üst-üste şüphesi (birden fazla delik, içbükey
            # boyun, tek delikli ama uzamış/yuvarlaklığı bozulmuş parça veya güçlü iç kontrast).
            delikli_uzamis = delik_sayisi >= 1 and (float(nesne.ozellik[4]) < 0.72 or float(nesne.ozellik[6]) > 0.35)
            if (tek_guven < min_guven or delik_sayisi >= 2
                    or (doluluk < 0.88 and tek_guven < 0.82)
                    or (delikli_uzamis and tek_guven < 0.94)
                    or (ic_kontrast and tek_guven < 0.95)):
                parcalar = _degenleri_ayir(
                    kontur, kare_alani, hsv, maske,
                    lab_duz=lab_duz, fark8=fark8, siniflandir=siniflandir, min_guven=min_guven,
                )
                if len(parcalar) >= 2:
                    guvenler = [siniflandir(p.ozellik)[2] for p in parcalar]
                    taninan_guvenler = [g for g in guvenler if g >= min_guven]
                    taninan_renk = np.mean([_renk(p) for p, g in zip(parcalar, guvenler) if g >= min_guven], axis=0) \
                        if taninan_guvenler else None
                    # Tanınmayan kalan parçalar ürünlerden farklı renkte mi (değen yabancı cisim)
                    # veya delikli halka-merkezli üst-üste ayrımından mı geldi (aynı metal gri somun+civata)?
                    kalan_yabanci = taninan_renk is not None and all(
                        float(np.linalg.norm(_renk(p) - taninan_renk)) >= YABANCI_RENK_FARKI
                        for p, g in zip(parcalar, guvenler) if g < min_guven
                    )
                    kabul_esik = max(min_guven, 0.55)
                    delik_ust_uste = (
                        delik_sayisi >= 1
                        and any(p.ozellik[7] >= 0.5 and g >= kabul_esik for p, g in zip(parcalar, guvenler))
                    )
                    # Kısmi kabul + tek-nesne aşırı bölme koruması:
                    # - Tekil blob tanınamıyorsa: en az 1 parça yüksek güvenle (>= max(min_guven, 0.55))
                    #   tanınmalı VE (tanınmayan parçalar farklı renkte olmalı YA DA delikli bir
                    #   somun/rondela üstten güvenle çıkarılmış olmalıdır).
                    # - Tekil blob zaten tanınıyorsa: en az 2 parça yüksek güvenle tanınmalıdır (tek
                    #   civata/somun asla ikiye bölünmez).
                    kabul = (
                        (tek_guven < min_guven and len(taninan_guvenler) >= 1 and max(taninan_guvenler) >= kabul_esik
                         and (kalan_yabanci or delik_ust_uste))
                        or (delik_ust_uste and tek_guven < 0.78 and max(taninan_guvenler) >= tek_guven + 0.10)
                        or (tek_guven >= min_guven and len(taninan_guvenler) >= 2 and min(taninan_guvenler) >= kabul_esik)
                    )
                    if kabul:
                        durum_etiket = "ust_uste" if len(taninan_guvenler) < len(parcalar) else "temas"
                        for p in parcalar:
                            if p.kaynak_durum == "tekil":
                                p.kaynak_durum = durum_etiket
                        sonuc.extend(parcalar)
                        continue
        sonuc.append(nesne)

    return _ic_parcaciklari_ele(sonuc)


# Tanınamayan blob bölündüğünde tanınmayan parçalar ancak tanınanlardan bu kadar farklı renkteyse
# ayrı (değen yabancı) cisim sayılır. Ölçek: ton (cos, sin) ve doygunluk 0–1, parlaklık yarı ağırlıklı.
YABANCI_RENK_FARKI = 0.15


def _renk(n: Nesne) -> np.ndarray:
    o = n.ozellik
    return np.array([o[0], o[1], o[3], 0.5 * o[2]])

# Metal parlaması bir parçanın kenarını ana gövdeden koparabilir (ör. somunun parlak yan yüzü).
# Böyle bir parçacık, büyük komşusunun kutusunun neredeyse tamamen içinde kalır ve ondan çok küçüktür.
IC_PARCACIK_ALAN_ORANI = 0.20   # büyük nesnenin alanına oranla en fazla bu kadar
IC_PARCACIK_ORTUSME = 0.80      # parçacık kutusunun en az bu kadarı büyüğün kutusunda


def _kutu_ortusmesi(ic: tuple[int, int, int, int], dis: tuple[int, int, int, int]) -> float:
    """`ic` kutusunun `dis` kutusuyla kesişen alanının `ic` alanına oranı."""
    x0, y0 = max(ic[0], dis[0]), max(ic[1], dis[1])
    x1, y1 = min(ic[0] + ic[2], dis[0] + dis[2]), min(ic[1] + ic[3], dis[1] + dis[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0) / max(ic[2] * ic[3], 1)


def _ic_parcaciklari_ele(nesneler: list[Nesne]) -> list[Nesne]:
    """Başka bir nesnenin kutusu içinde kalan küçük parçacıkları (parlama kopuntusu) eler."""
    return [
        n for n in nesneler
        if not any(
            b is not n and n.alan < IC_PARCACIK_ALAN_ORANI * b.alan
            and _kutu_ortusmesi(n.kutu, b.kutu) >= IC_PARCACIK_ORTUSME
            for b in nesneler
        )
    ]


def _parcalari_cikar(
    isaret: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray,
) -> list[Nesne]:
    """Etiketlenmiş ROI haritasından gerçek maske pikselleriyle Nesne listesi ve korunan delik bilgisini çıkarır."""
    parcalar: list[Nesne] = []
    maske_roi = maske[y0:y1, x0:x1]
    for etiket in np.unique(isaret):
        if etiket <= 0:
            continue
        # Yalnızca gerçek maske pikselleri (maske_roi > 0) alınır: ızgara somunları arasındaki üçgen
        # boşlukların parçaya yapışması engellenir ve her parçanın gerçek iç deliği RETR_CCOMP ile korunur.
        parca_gercek = ((isaret == etiket) & (maske_roi > 0)).astype(np.uint8) * 255
        konturlar, hiy = cv2.findContours(parca_gercek, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hiy is None:
            continue
        hiy = hiy[0]
        dis_indeksler = [ci for ci in range(len(konturlar)) if hiy[ci][3] == -1]
        if not dis_indeksler:
            continue
        en_buyuk = max(dis_indeksler, key=lambda ci: cv2.contourArea(konturlar[ci]))
        k = konturlar[en_buyuk] + np.array([x0, y0])
        alan = cv2.contourArea(k)
        if alan / kare_alani < MIN_ALAN_ORANI:
            continue
        delik = 0.0
        alt = hiy[en_buyuk][2]
        while alt != -1:
            if cv2.contourArea(konturlar[alt]) >= 0.04 * alan:
                delik = 1.0
                break
            alt = hiy[alt][0]
        parcalar.append(Nesne(
            kutu=cv2.boundingRect(k), alan=float(alan),
            ozellik=_ozellik_cikar(k, alan, kare_alani, hsv, maske, delik), kontur=k,
        ))
    return parcalar


def _voronoi_bol(dolu: np.ndarray, cekirdekler: np.ndarray) -> np.ndarray:
    """Her dolu pikseli en yakın çekirdeğe atar (Voronoi bölme)."""
    _, en_yakin = cv2.distanceTransformWithLabels(
        np.where(cekirdekler > 0, 0, 255).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_CCOMP,
    )
    return np.where(dolu > 0, en_yakin, 0)


def _deliklerden_ayir(
    dolu: np.ndarray, maske_roi: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray,
) -> list[Nesne]:
    """
    Somun/rondela gibi delikli parçaların temas/ızgara kümelerini (2..32 parça) yuvarlak delik
    çekirdekleri üzerinden ayırır; parçalar arası sivri üçgen boşlukları yuvarlaklık filtresiyle eler.
    """
    bos = ((dolu > 0) & (maske_roi == 0)).astype(np.uint8)
    konturlar, _ = cv2.findContours(bos, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_delik = max(18.0, 0.00010 * kare_alani)
    aday_delikler = []
    for k in konturlar:
        a = cv2.contourArea(k)
        if a < min_delik:
            continue
        cevre = cv2.arcLength(k, True)
        yuv = 4.0 * math.pi * a / (cevre * cevre) if cevre > 0 else 0.0
        if yuv >= DELIK_YUVARLAKLIK_ESIK:
            aday_delikler.append((a, k))
    if len(aday_delikler) < 2 or len(aday_delikler) > AZAMI_AYIRMA_PARCA:
        return []
    cek = np.zeros_like(dolu)
    for _, k in aday_delikler:
        cv2.drawContours(cek, [k], -1, 255, thickness=cv2.FILLED)
    return _parcalari_cikar(_voronoi_bol(dolu, cek), x0, y0, x1, y1, kare_alani, hsv, maske)


def _renkten_ayir(
    dolu: np.ndarray, maske_roi: np.ndarray, lab_roi: np.ndarray,
    x0: int, y0: int, x1: int, y1: int, kare_alani: float,
    hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[Nesne]:
    """CIE-Lab 2-küme renk/parlaklık ayrımı: farklı tür temaslarını (ve değen yabancıları) sınırından böler."""
    onplan = (dolu > 0) & (maske_roi > 0)
    px = lab_roi[onplan].astype(np.float32)
    if len(px) < 60:
        return []
    oz = np.column_stack([px[:, 0], px[:, 1] * 2.0, px[:, 2] * 2.0])
    m0 = oz[int(np.argmin(oz[:, 0] + oz[:, 1]))]
    m1 = oz[int(np.argmax(np.sum((oz - m0) ** 2, axis=1)))]
    c0, c1 = m0.copy(), m1.copy()
    et = np.zeros(len(oz), dtype=np.int32)
    for _ in range(10):
        yeni = (np.sum((oz - c1) ** 2, axis=1) < np.sum((oz - c0) ** 2, axis=1)).astype(np.int32)
        if np.array_equal(yeni, et):
            break
        et = yeni
        if np.any(et == 0):
            c0 = oz[et == 0].mean(axis=0)
        if np.any(et == 1):
            c1 = oz[et == 1].mean(axis=0)
    if float(np.linalg.norm(c0 - c1)) < 20.0:
        return []

    k_morf = max(3, int(round(3 * olcek)) | 1)
    cek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_morf, k_morf))
    parcalar: list[Nesne] = []
    for kume in (0, 1):
        kmaske = np.zeros_like(dolu)
        kmaske[onplan] = ((et == kume) * 255).astype(np.uint8)
        kmaske = cv2.morphologyEx(kmaske, cv2.MORPH_OPEN, cek)
        kmaske = cv2.morphologyEx(kmaske, cv2.MORPH_CLOSE, cek)
        konts, hiy = cv2.findContours(kmaske, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hiy is None:
            continue
        hiy = hiy[0]
        for ci, kc in enumerate(konts):
            if hiy[ci][3] != -1:
                continue
            alan = cv2.contourArea(kc)
            if alan / kare_alani < MIN_ALAN_ORANI:
                continue
            alt_dolu = np.zeros_like(dolu)
            cv2.drawContours(alt_dolu, [kc], -1, 255, thickness=cv2.FILLED)
            # Aynı renk kümesi içinde birden fazla değen somun/rondela varsa deliklerden alt-böl.
            alt_ps = _deliklerden_ayir(alt_dolu, kmaske, x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(alt_ps) >= 2:
                parcalar.extend(alt_ps)
                continue
            k_global = kc + np.array([x0, y0])
            delik = 0.0
            alt = hiy[ci][2]
            while alt != -1:
                if cv2.contourArea(konts[alt]) >= 0.04 * alan:
                    delik = 1.0
                    break
                alt = hiy[alt][0]
            parcalar.append(Nesne(
                kutu=cv2.boundingRect(k_global), alan=float(alan),
                ozellik=_ozellik_cikar(k_global, alan, kare_alani, hsv, maske, delik), kontur=k_global,
            ))
    return parcalar if len(parcalar) >= 2 else []


def _boyun_adaylari(
    dolu: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """Kontur içbükey kusur (convexity defects) çiftleri üzerinden dar temas boyunlarını keser."""
    konturlar, _ = cv2.findContours(dolu, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not konturlar:
        return []
    k = max(konturlar, key=cv2.contourArea)
    hull = cv2.convexHull(k, returnPoints=False)
    if hull is None or len(hull) < 3:
        return []
    try:
        defects = cv2.convexityDefects(k, hull)
    except cv2.error:
        return []
    if defects is None:
        return []

    noktalar = []
    for d in defects.reshape(-1, 4):   # OpenCV 4: (N, 1, 4), OpenCV 5: (N, 4)
        derinlik = d[3] / 256.0
        if derinlik >= 2.5 * olcek:
            noktalar.append((derinlik, tuple(k[int(d[2])][0])))
    if len(noktalar) < 2:
        return []
    noktalar.sort(key=lambda t: t[0], reverse=True)
    noktalar = noktalar[:10]

    ciftler = []
    for i in range(len(noktalar)):
        for j in range(i + 1, len(noktalar)):
            p1, p2 = noktalar[i][1], noktalar[j][1]
            dist = math.hypot(p1[0] - p2[0], p1[1] - p2[1])
            if 2.0 <= dist <= 45.0 * olcek:
                orta = (int((p1[0] + p2[0]) / 2), int((p1[1] + p2[1]) / 2))
                if dolu[orta[1], orta[0]] > 0:
                    ciftler.append((dist, p1, p2))
    ciftler.sort(key=lambda t: t[0])

    sonuclar: list[list[Nesne]] = []
    kalinlik = max(2, int(round(2 * olcek)))
    for _, p1, p2 in ciftler[:10]:
        kesik = dolu.copy()
        cv2.line(kesik, p1, p2, 0, kalinlik)
        sayi, et = cv2.connectedComponents(kesik)
        if 2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA:
            ps = _parcalari_cikar(et, x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(ps) >= 2:
                sonuclar.append(ps)
    return sonuclar


def _watershed_yerel_ayir(
    dolu: np.ndarray, mesafe: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """
    Marker-Controlled Watershed: Distance Transform yerel zirvelerinden işaretçi (marker) çıkarıp
    farklı kalınlıktaki temas eden parçaları (ör. civata başı + gövde veya paralel civatalar) ayırır.
    """
    m_max = float(mesafe.max())
    if m_max < max(3.0, 4.0 * olcek):
        return []
    k_yerel = max(7, int(round(13 * olcek)) | 1)
    cek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_yerel, k_yerel))
    zirve = (mesafe >= cv2.dilate(mesafe, cek) - 1e-4) & (mesafe >= 0.42 * m_max) & (dolu > 0)
    k_b = max(3, int(round(3 * olcek)) | 1)
    zirve_u8 = cv2.dilate(zirve.astype(np.uint8) * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_b, k_b)))
    sayi, isaret = cv2.connectedComponents(zirve_u8)
    if not (2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA):
        return []

    # Watershed için ters mesafe haritasından 3 kanallı topografya yüzeyi oluştur.
    ters = np.clip(255.0 - (mesafe / max(m_max, 1e-3)) * 255.0, 0, 255).astype(np.uint8)
    yuzey = cv2.merge([ters, ters, ters])
    ws_isaret = isaret.astype(np.int32) + 1
    ws_isaret[dolu == 0] = 1   # arka plan sınıfı = 1
    belirsiz = (dolu > 0) & (zirve_u8 == 0)
    ws_isaret[belirsiz] = 0
    cv2.watershed(yuzey, ws_isaret)
    # Etiket >= 2 gerçek nesne parçalarıdır.
    temiz = np.where((ws_isaret >= 2) & (dolu > 0), ws_isaret - 1, 0).astype(np.int32)
    ps = _parcalari_cikar(temiz, x0, y0, x1, y1, kare_alani, hsv, maske)
    return [ps] if len(ps) >= 2 else []


def _hough_civata_ayir(
    dolu: np.ndarray, mesafe: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """
    Probabilistic Hough Transform ile paralel temas eden uzun civataların merkez eksenlerini
    tespit eder ve iki paralel eksen arasındaki orta hattan temiz kesim adayı üretir.
    """
    m_max = float(mesafe.max())
    if m_max < max(3.0, 4.0 * olcek):
        return []
    # Gövde merkez sırtlarını (ridge) çıkar.
    sirt = ((mesafe >= 0.48 * m_max) & (dolu > 0)).astype(np.uint8) * 255
    kenar = cv2.Canny(sirt, 40, 120)
    min_uzun = max(24, int(round(32 * olcek)))
    cizgiler = cv2.HoughLinesP(kenar, 1, math.pi / 180.0, threshold=18, minLineLength=min_uzun, maxLineGap=int(round(12 * olcek)))
    if cizgiler is None or len(cizgiler) < 2:
        return []

    # Çizgileri açı (0..180) ve orta nokta bazında grupla; benzer açılı ama yanal olarak ayrı 2 eksen ara.
    aday_cizgiler = []
    for x_a, y_a, x_b, y_b in cizgiler.reshape(-1, 4):
        uzun = math.hypot(x_b - x_a, y_b - y_a)
        if uzun < min_uzun:
            continue
        aci = math.degrees(math.atan2(y_b - y_a, x_b - x_a)) % 180.0
        mx, my = (x_a + x_b) * 0.5, (y_a + y_b) * 0.5
        aday_cizgiler.append((uzun, aci, mx, my, (int(x_a), int(y_a)), (int(x_b), int(y_b))))
    aday_cizgiler.sort(key=lambda t: t[0], reverse=True)
    aday_cizgiler = aday_cizgiler[:10]

    sonuclar: list[list[Nesne]] = []
    kalinlik = max(2, int(round(2 * olcek)))
    h, w = dolu.shape[:2]
    yariboy = int(max(h, w))
    for i in range(len(aday_cizgiler)):
        for j in range(i + 1, len(aday_cizgiler)):
            _, a1, mx1, my1, _, _ = aday_cizgiler[i]
            _, a2, mx2, my2, _, _ = aday_cizgiler[j]
            aci_fark = min(abs(a1 - a2), 180.0 - abs(a1 - a2))
            if aci_fark > 18.0:
                continue
            rad = math.radians((a1 + a2) * 0.5)
            ux, uy = math.cos(rad), math.sin(rad)
            nx, ny = -uy, ux
            yanal = abs((mx2 - mx1) * nx + (my2 - my1) * ny)
            if yanal < 8.0 * olcek or yanal > 48.0 * olcek:
                continue
            omx, omy = (mx1 + mx2) * 0.5, (my1 + my2) * 0.5
            kesik = dolu.copy()
            p1 = (int(round(omx - ux * yariboy)), int(round(omy - uy * yariboy)))
            p2 = (int(round(omx + ux * yariboy)), int(round(omy + uy * yariboy)))
            cv2.line(kesik, p1, p2, 0, kalinlik)
            sayi, et = cv2.connectedComponents(kesik)
            if 2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA:
                ps = _parcalari_cikar(et, x0, y0, x1, y1, kare_alani, hsv, maske)
                if len(ps) >= 2:
                    sonuclar.append(ps)
                    if len(sonuclar) >= 4:
                        return sonuclar
    return sonuclar


def _eksen_kesim_adaylari(
    dolu: np.ndarray, mesafe: np.ndarray, cekirdekler: np.ndarray,
    x0: int, y0: int, x1: int, y1: int, kare_alani: float,
    hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """
    İki çekirdekli uzun/uç-uca temas eden parçalar (civata, vida): iki çekirdek merkezi arasındaki
    eksen boyunca kalınlığın en dar olduğu boyun noktalarından eksene dik kesim adayları üretir.
    """
    sayi, isaret, _, merkezler = cv2.connectedComponentsWithStats(cekirdekler)
    if sayi - 1 != 2:
        return []
    c1, c2 = merkezler[1], merkezler[2]
    dx, dy = float(c2[0] - c1[0]), float(c2[1] - c1[1])
    uzunluk = math.hypot(dx, dy)
    if uzunluk < 12.0 * olcek:
        return []
    ux, uy = dx / uzunluk, dy / uzunluk
    nx, ny = -uy, ux   # eksene dik birim vektör
    h, w = dolu.shape[:2]

    # İki çekirdek merkezi arasında %15..%85 aralığında kalınlık profilini örnekle.
    ornek_n = max(12, int(uzunluk))
    ts = np.linspace(0.15, 0.85, ornek_n)
    profiller = []
    for t in ts:
        px = int(round(c1[0] + t * dx))
        py = int(round(c1[1] + t * dy))
        if 0 <= py < h and 0 <= px < w and dolu[py, px] > 0:
            profiller.append((float(mesafe[py, px]), float(t), px, py))
    if not profiller:
        return []

    min_m = min(p[0] for p in profiller)
    # Dar gövde boyunca uzanan minimum plato: sol ucu, ortası ve sağ ucu (civata kafa-gövde birleşimi!)
    darlar = [p for p in profiller if p[0] <= min_m + max(1.5, 1.5 * olcek)]
    aday_noktalar = [darlar[0], darlar[len(darlar) // 2], darlar[-1]]
    gorulen: set[tuple[int, int]] = set()
    sonuclar: list[list[Nesne]] = []
    yariboy = int(max(h, w))
    kalinlik = max(2, int(round(2 * olcek)))
    for _, _, px, py in aday_noktalar:
        anahtar = (px // 3, py // 3)
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        kesik = dolu.copy()
        p1 = (int(round(px - nx * yariboy)), int(round(py - ny * yariboy)))
        p2 = (int(round(px + nx * yariboy)), int(round(py + ny * yariboy)))
        cv2.line(kesik, p1, p2, 0, kalinlik)
        ksayi, ket = cv2.connectedComponents(kesik)
        if ksayi - 1 == 2:
            ps = _parcalari_cikar(ket, x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(ps) == 2:
                sonuclar.append(ps)
    return sonuclar


def _delik_halka_ayir(
    dolu: np.ndarray, maske_roi: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray,
) -> list[Nesne]:
    """
    Aynı renkteki üst üste parçalarda (ör. çelik gri civatanın üstünde çelik gri somun ya da
    vidanın üstünde rondela) tek bir yuvarlak iç delik varsa, deliğin merkezinden 36 açısal ışınla
    halkanın doğal dış yarıçapını tahmin eder ve halkayı alttaki/bitişik parçadan ayırır.
    """
    bos = ((dolu > 0) & (maske_roi == 0)).astype(np.uint8)
    konturlar, _ = cv2.findContours(bos, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_delik = max(18.0, 0.00010 * kare_alani)
    adaylar = []
    for k in konturlar:
        a = cv2.contourArea(k)
        if a < min_delik:
            continue
        cevre = cv2.arcLength(k, True)
        yuv = 4.0 * math.pi * a / (cevre * cevre) if cevre > 0 else 0.0
        if yuv >= DELIK_YUVARLAKLIK_ESIK:
            adaylar.append((a, k))
    if len(adaylar) != 1:
        return []

    delik_alan, delik_k = adaylar[0]
    m = cv2.moments(delik_k)
    if m["m00"] <= 0:
        return []
    cx, cy = m["m10"] / m["m00"], m["m01"] / m["m00"]
    r_ic = math.sqrt(delik_alan / math.pi)
    h, w = dolu.shape[:2]

    # Delik merkezinden 36 yönde dış sınıra kadar mesafeleri ölç.
    # Üst üste gelen civata/vida yalnızca dar bir açı aralığını uzatır; halkanın kendi dış
    # yarıçapı açıların çoğunluğunda kararlı kalır (45. yüzdelik).
    mesafeler: list[float] = []
    max_r = int(math.hypot(w, h))
    for i in range(36):
        aci = i * (2.0 * math.pi / 36.0)
        ca, sa = math.cos(aci), math.sin(aci)
        son_dolu = r_ic
        for r in range(int(r_ic) + 1, max_r):
            px = int(round(cx + ca * r))
            py = int(round(cy + sa * r))
            if px < 0 or px >= w or py < 0 or py >= h or dolu[py, px] == 0:
                break
            son_dolu = float(r)
        mesafeler.append(son_dolu)

    r_dis = float(np.percentile(mesafeler, 45)) * 1.08
    r_max = float(np.max(mesafeler))
    # Halkanın ötesine taşan anlamlı bir uzantı yoksa (tekil somun/rondela) bölme yapma.
    if r_dis <= r_ic * 1.35 or r_max < r_dis * 1.25:
        return []

    yy, xx = np.ogrid[:h, :w]
    halka = (((xx - cx) ** 2 + (yy - cy) ** 2) <= (r_dis ** 2)) & (dolu > 0)
    kalan = (dolu > 0) & (~halka)
    if int(np.count_nonzero(kalan)) < max(30, int(MIN_ALAN_ORANI * kare_alani * 0.8)):
        return []

    isaret = np.zeros_like(dolu, dtype=np.int32)
    isaret[halka] = 1
    isaret[kalan] = 2
    parcalar = _parcalari_cikar(isaret, x0, y0, x1, y1, kare_alani, hsv, maske)
    for p in parcalar:
        p.kaynak_durum = "ust_uste"
    return parcalar if len(parcalar) >= 2 else []


def _yuksek_esik_ayir(
    dolu: np.ndarray, fark_roi: np.ndarray, x0: int, y0: int, x1: int, y1: int,
    kare_alani: float, hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """
    Beyaz zemin üzerinde gölge köprüleriyle tek bir dev kütleye birleşen parçaları (ör. 3 civata +
    3 somun) ROI içinde daha yüksek kontrast eşikleri (Otsu ve üst yüzdelikler) deneyerek ayırır.
    """
    onplan = dolu > 0
    degerler = fark_roi[onplan]
    if len(degerler) < 80:
        return []
    # Yalnızca düşük kontrastlı gölge köprüsü (< 60) ile yüksek kontrastlı gerçek parçalar (> 75)
    # aynı kümede birleştiyse uygula; gerçek metal gövdeleri (fark8 > 100) asla kesme.
    if float(np.percentile(degerler, 15)) >= 62.0 or float(np.percentile(degerler, 85)) <= 70.0:
        return []
    k_morf = max(3, int(round(3 * olcek)) | 1)
    cek = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_morf, k_morf))
    otsu_e, _ = cv2.threshold(degerler.astype(np.uint8), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    esikler = sorted({int(round(min(otsu_e, 65.0))), 42, 55, 65})
    sonuclar: list[list[Nesne]] = []
    for e in esikler:
        if e <= ESIK_TABANI + 8 or e > 68:
            continue
        yuksek = ((fark_roi > e) & onplan).astype(np.uint8) * 255
        yuksek = cv2.morphologyEx(yuksek, cv2.MORPH_OPEN, cek)
        sayi, et = cv2.connectedComponents(yuksek)
        if 2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA:
            ps = _parcalari_cikar(et, x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(ps) >= 2:
                sonuclar.append(ps)
    return sonuclar


def _uzun_paralel_ayir(
    dolu: np.ndarray, mesafe: np.ndarray, lab_roi: np.ndarray | None,
    x0: int, y0: int, x1: int, y1: int, kare_alani: float,
    hsv: np.ndarray, maske: np.ndarray, olcek: float,
) -> list[list[Nesne]]:
    """
    Yan yana paralel temas eden iki silindirik civatayı, minAreaRect ana ekseni boyunca
    en karanlık (veya mesafe dönüşümü en düşük) temas oluğundan boylamasına keserek ayırır.
    """
    konturlar, _ = cv2.findContours(dolu, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not konturlar:
        return []
    k = max(konturlar, key=cv2.contourArea)
    (cx, cy), (rw, rh), aci = cv2.minAreaRect(k)
    uzun, kisa = max(rw, rh), min(rw, rh)
    if uzun < 45.0 * olcek or kisa < 24.0 * olcek or uzun / max(kisa, 1.0) < 1.35:
        return []

    # Ana eksen birim vektörü (ux, uy) ve ona dik vektör (nx, ny).
    ana_aci = math.radians(aci if rw >= rh else aci + 90.0)
    ux, uy = math.cos(ana_aci), math.sin(ana_aci)
    nx, ny = -uy, ux

    h, w = dolu.shape[:2]
    # Kısa eksen boyunca -%22..+%22 aralığında en karanlık (temas oluğu) veya en dar kesiti bul.
    l_kanal = lab_roi[..., 0].astype(np.float32) if lab_roi is not None else mesafe
    ofsetler = np.linspace(-0.22 * kisa, 0.22 * kisa, 15)
    ts = np.linspace(-0.38 * uzun, 0.38 * uzun, 25)
    aday_skorlar: list[tuple[float, float]] = []
    for off in ofsetler:
        degerler = []
        for t in ts:
            px = int(round(cx + ux * t + nx * off))
            py = int(round(cy + uy * t + ny * off))
            if 0 <= px < w and 0 <= py < h and dolu[py, px] > 0:
                degerler.append(float(l_kanal[py, px]))
        if len(degerler) >= 8:
            aday_skorlar.append((float(np.mean(degerler)), float(off)))
    if not aday_skorlar:
        return []

    aday_skorlar.sort(key=lambda item: item[0])
    secilen_ofsetler = [aday_skorlar[0][1]]
    if len(aday_skorlar) >= 3:
        secilen_ofsetler.append(aday_skorlar[1][1])
    secilen_ofsetler.append(0.0)

    sonuclar: list[list[Nesne]] = []
    kalinlik = max(2, int(round(3 * olcek)))
    yariboy = int(max(h, w))
    gorulen: set[int] = set()
    for off in secilen_ofsetler:
        anahtar = int(round(off / 2.0))
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        omx, omy = cx + nx * off, cy + ny * off
        kesik = dolu.copy()
        p1 = (int(round(omx - ux * yariboy)), int(round(omy - uy * yariboy)))
        p2 = (int(round(omx + ux * yariboy)), int(round(omy + uy * yariboy)))
        cv2.line(kesik, p1, p2, 0, kalinlik)
        sayi, et = cv2.connectedComponents(kesik)
        if 2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA:
            ps = _parcalari_cikar(et, x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(ps) >= 2:
                sonuclar.append(ps)
    return sonuclar


def _degenleri_ayir(
    kontur, kare_alani, hsv, maske,
    lab_duz: np.ndarray | None = None,
    fark8: np.ndarray | None = None,
    siniflandir=None,
    min_guven: float = 0.5,
) -> list[Nesne]:
    """
    Birbirine değen veya kısmen üst üste gelen parçaları çoklu-strateji hibrit yaklaşımla ayırır:
    1) Delik-merkezli Voronoi (2..32 somun/rondela ızgarası ve kısmi üst-üste)
    2) CIE-Lab renk/parlaklık kümeleme (farklı tür temasları ve değen yabancı cisimler)
    3) Çoklu-eşikli Distance Transform + Voronoi (0.70 ve 0.55; üst sınır 32)
    4) İki çekirdekli eksen-boyun dik kesimi (uç-uca değen civata/vida)
    5) Kontur içbükey boyun kesimi

    `siniflandir` verilmişse en fazla yüksek güvenli ürün çıkaran bölme seçilir.
    """
    x, y, w, h = cv2.boundingRect(kontur)
    olcek = min(maske.shape[0], maske.shape[1]) / 480.0
    pay = max(3, int(round(4 * olcek)))
    x0, y0 = max(x - pay, 0), max(y - pay, 0)
    x1, y1 = min(x + w + pay, maske.shape[1]), min(y + h + pay, maske.shape[0])

    dolu = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.drawContours(dolu, [kontur - np.array([x0, y0])], -1, 255, thickness=cv2.FILLED)
    mesafe = cv2.distanceTransform(dolu, cv2.DIST_L2, 5)
    m_max = float(mesafe.max())
    if m_max < max(2.0, 3.5 * olcek):
        return []

    adaylar: list[list[Nesne]] = []

    # 1) Delik-merkezli ayırma (2+ delik) + tek-delikli halka-merkezli üst-üste ayırma
    p_delik = _deliklerden_ayir(dolu, maske[y0:y1, x0:x1], x0, y0, x1, y1, kare_alani, hsv, maske)
    if len(p_delik) >= 2:
        adaylar.append(p_delik)
    else:
        p_halka = _delik_halka_ayir(dolu, maske[y0:y1, x0:x1], x0, y0, x1, y1, kare_alani, hsv, maske)
        if len(p_halka) >= 2:
            adaylar.append(p_halka)

    # 2) Renk/parlaklık kümeleme (farklı tür temasları ve değen yabancı cisimler)
    if lab_duz is not None:
        p_renk = _renkten_ayir(
            dolu, maske[y0:y1, x0:x1], lab_duz[y0:y1, x0:x1],
            x0, y0, x1, y1, kare_alani, hsv, maske, olcek,
        )
        if len(p_renk) >= 2:
            adaylar.append(p_renk)

    # 3) Çoklu-eşikli Distance Transform + Voronoi (üst sınır 32) + 4) İki çekirdekli eksen-boyun kesimi
    for oran in (AYIRMA_CEKIRDEGI, 0.55):
        cekirdekler = (mesafe > oran * m_max).astype(np.uint8)
        sayi, _ = cv2.connectedComponents(cekirdekler)
        if 2 <= sayi - 1 <= AZAMI_AYIRMA_PARCA:
            ps = _parcalari_cikar(_voronoi_bol(dolu, cekirdekler), x0, y0, x1, y1, kare_alani, hsv, maske)
            if len(ps) >= 2:
                adaylar.append(ps)
            if sayi - 1 == 2 and siniflandir is not None:
                adaylar.extend(_eksen_kesim_adaylari(
                    dolu, mesafe, cekirdekler, x0, y0, x1, y1, kare_alani, hsv, maske, olcek,
                ))

    # 5) Kontur içbükey boyun kesimi (Concavity Analysis)
    if siniflandir is not None:
        adaylar.extend(_boyun_adaylari(dolu, x0, y0, x1, y1, kare_alani, hsv, maske, olcek))

    # 6) Marker-Controlled Watershed, Probabilistic Hough ve boylamasına paralel civata oluk kesimi
    if siniflandir is not None:
        adaylar.extend(_watershed_yerel_ayir(dolu, mesafe, x0, y0, x1, y1, kare_alani, hsv, maske, olcek))
        adaylar.extend(_hough_civata_ayir(dolu, mesafe, x0, y0, x1, y1, kare_alani, hsv, maske, olcek))
        lab_roi = None if lab_duz is None else lab_duz[y0:y1, x0:x1]
        adaylar.extend(_uzun_paralel_ayir(dolu, mesafe, lab_roi, x0, y0, x1, y1, kare_alani, hsv, maske, olcek))

    # 7) Gölge köprüsü kırma: beyaz zeminde yumuşak gölgelerle birleşmiş kümeleri yüksek eşikle ayır
    if fark8 is not None:
        adaylar.extend(_yuksek_esik_ayir(dolu, fark8[y0:y1, x0:x1], x0, y0, x1, y1, kare_alani, hsv, maske, olcek))

    if not adaylar:
        return []
    if siniflandir is None:
        return adaylar[0]

    def _skor(ps: list[Nesne]) -> tuple[int, int, int, float]:
        gs = [siniflandir(p.ozellik)[2] for p in ps]
        taninan = [g for g in gs if g >= min_guven]
        bilinmeyen = len(gs) - len(taninan)
        # Temiz tam ayrışma (hiç bilinmeyen parça bırakmayan 2+ tanınan nesne) her zaman
        # çok sayıda bilinmeyen kırıntı üreten aşırı parçalanmış adaylara tercih edilir.
        tam_temiz = 1 if (len(taninan) >= 2 and bilinmeyen == 0) else 0
        return (tam_temiz, len(taninan) - bilinmeyen, len(taninan), float(np.mean(taninan)) if taninan else 0.0)

    return max(adaylar, key=_skor)


def _ozellik_cikar(kontur, alan, kare_alani, hsv, maske, delik) -> np.ndarray:
    # Renk: yalnızca nesnenin kendi pikselleri (delik ve zemin hariç).
    # Metal yüzeylerdeki speküler parlama pikselleri (yüksek V, düşük S) renk istatistiğini
    # bozmaması için yeterli normal piksel kaldığı sürece hariç tutulur.
    # Tüm kare yerine konturun ROI'si kullanılır: bellek tahsisi ~50× azalır.
    mh, mw = maske.shape[:2]
    bx, by, bw, bh = cv2.boundingRect(kontur)
    x0, y0 = max(bx, 0), max(by, 0)
    x1, y1 = min(bx + bw, mw), min(by + bh, mh)
    if x1 > x0 and y1 > y0:
        nesne_maskesi = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.drawContours(nesne_maskesi, [kontur - np.array([x0, y0])], -1, 255, thickness=cv2.FILLED)
        nesne_maskesi = cv2.bitwise_and(nesne_maskesi, maske[y0:y1, x0:x1])
        px = hsv[y0:y1, x0:x1][nesne_maskesi > 0]
    else:
        px = np.empty((0, 3), dtype=hsv.dtype)
    if len(px) == 0:
        px = hsv.reshape(-1, 3)

    parlama_degil = ~((px[:, 2] >= PARLAMA_V_ESIK) & (px[:, 1] <= PARLAMA_S_ESIK))
    if int(np.count_nonzero(parlama_degil)) >= max(10, int(0.25 * len(px))):
        px_renk = px[parlama_degil]
    else:
        px_renk = px

    # Kırpılmış ortalama (%10–%90): parlama kenarı ve kenar gölgesi uç değerlerini bastırır,
    # homojen yüzeylerde klasik ortalamayla uyumlu kalır.
    if len(px_renk) >= 20:
        v_sirali = np.sort(px_renk[:, 2])
        s_sirali = np.sort(px_renk[:, 1])
        kes = len(px_renk) // 10
        parlaklik = float(v_sirali[kes:-kes].mean()) / 255.0
        doygunluk = float(s_sirali[kes:-kes].mean()) / 255.0
    else:
        doygunluk = float(px_renk[:, 1].mean()) / 255.0
        parlaklik = float(px_renk[:, 2].mean()) / 255.0

    # Ton dairesel bir değerdir (OpenCV 0–179; 0 ve 179 aynı kırmızıdır). Piksel bazında
    # sin/cos ortalaması alınarak 0/179 sınırındaki kırılma önlenir; doygunluk ağırlığıyla
    # gri/parlak piksellerin anlamsız tonu (0, 0)'a bastırılır.
    ton_rad = px_renk[:, 0].astype(np.float64) * (2.0 * math.pi / 180.0)
    doygunluk_agirlik = px_renk[:, 1].astype(np.float64) / 255.0
    ton_cos = float(np.mean(np.cos(ton_rad) * doygunluk_agirlik))
    ton_sin = float(np.mean(np.sin(ton_rad) * doygunluk_agirlik))

    cevre = cv2.arcLength(kontur, True)
    yuvarlaklik = 4.0 * math.pi * alan / (cevre * cevre) if cevre > 0 else 0.0
    kabuk_alani = cv2.contourArea(cv2.convexHull(kontur))
    doluluk = alan / kabuk_alani if kabuk_alani > 0 else 0.0

    (_, _), (w, h), _ = cv2.minAreaRect(kontur)
    uzun, kisa = max(w, h), max(min(w, h), 1.0)
    en_boy = math.log(uzun / kisa)   # 0 = kare/yuvarlak, büyüdükçe uzun (civata)

    kose = len(cv2.approxPolyDP(kontur, 0.02 * cevre, True))
    kose = min(kose, 12) / 12.0

    boyut = math.sqrt(alan / kare_alani)

    return np.array([ton_cos, ton_sin, parlaklik, doygunluk,
                     min(yuvarlaklik, 1.0), doluluk, en_boy, delik, kose, boyut], dtype=np.float64)


def _perspektif_varyant(kare_bgr: np.ndarray, egim: float, zemin: tuple[int, int, int]) -> np.ndarray:
    """Kamera eğimini (perspektif daralma/kısalma) simüle eden hafif öğretme varyantı."""
    yuk, gen = kare_bgr.shape[:2]
    src = np.float32([[0, 0], [gen, 0], [gen, yuk], [0, yuk]])
    dx = gen * egim
    dy = yuk * (egim * 0.35)
    dst = np.float32([[dx, dy], [gen - dx, dy], [gen, yuk - dy], [0, yuk - dy]])
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(kare_bgr, M, (gen, yuk), borderValue=zemin)


def ogretme_ornekleri(
    kare_bgr: np.ndarray, azami: int = 12, zemin_bgr: np.ndarray | None = None,
) -> list[np.ndarray]:
    """
    Öğretme karesinden örnek özellikler. Yalnızca düz kareden değil, hafif odak kaybı, ±%10 uzaklık
    değişimi ve hafif kamera eğimi (perspektif) uygulanmış kopyalardan da örnek alınır: profil, gerçek
    kamerada odağın, parça yüksekliğinin ya da kamera açısının biraz oynamasına karşı sağlam olur.
    """
    yuk, gen = kare_bgr.shape[:2]
    zemin_renk = tuple(int(c) for c in np.median(
        (zemin_bgr if zemin_bgr is not None else kare_bgr).reshape(-1, 3), axis=0,
    ))
    # Boş zemin referansı her varyantta kareyle AYNI dönüşümden geçer: dönüştürülmeyen referans kap
    # kenarlarıyla örtüşmez ve sahte dev lekeler ürün örneği olarak kaydedilirdi.
    def olcekle(goruntu: np.ndarray, olcek: float) -> np.ndarray:
        yeniden = cv2.resize(goruntu, None, fx=olcek, fy=olcek, interpolation=cv2.INTER_LINEAR)
        if olcek < 1:   # küçülen kareyi zemin renginde kenar dolgusuyla eski boyuta getir
            tuval = np.full_like(goruntu, zemin_renk)
            y0, x0 = (yuk - yeniden.shape[0]) // 2, (gen - yeniden.shape[1]) // 2
            tuval[y0:y0 + yeniden.shape[0], x0:x0 + yeniden.shape[1]] = yeniden
            return tuval
        y0, x0 = (yeniden.shape[0] - yuk) // 2, (yeniden.shape[1] - gen) // 2
        return yeniden[y0:y0 + yuk, x0:x0 + gen]

    ref = zemin_bgr
    if ref is not None and ref.shape[:2] != (yuk, gen):
        ref = cv2.resize(ref, (gen, yuk), interpolation=cv2.INTER_AREA)

    donusumler = [
        lambda g: g,
        lambda g: cv2.GaussianBlur(g, (0, 0), 1.3),
        lambda g: olcekle(g, 0.86),
        lambda g: olcekle(g, 1.12),
        # Hafif eğik kamera açısı (perspektif kısalmasına ve ölçek farkına karşı tolerans)
        lambda g: _perspektif_varyant(g, 0.14, zemin_renk),
    ]
    varyantlar = [(d(kare_bgr), None if ref is None else d(ref)) for d in donusumler]

    ozellikler: list[np.ndarray] = []
    for v, ref in varyantlar:
        nesneler = sorted(nesneleri_bul(v, zemin_bgr=ref), key=lambda n: n.alan, reverse=True)[:azami]
        # Öğretilen ürünün yanında kalan küçük kopuntular (parlama, gölge kırıntısı) örneğe alınmaz.
        if nesneler:
            nesneler = [n for n in nesneler if n.alan >= OGRETME_MIN_ALAN_ORANI * nesneler[0].alan]
        ozellikler.extend(n.ozellik for n in nesneler)
    return ozellikler


# ───────────────────────────── Görüntü kalitesi ─────────────────────────────

KARANLIK_PARLAKLIK = 60        # kare ortalaması (0–255) bunun altındaysa ortam fazla karanlık
PATLAK_ORAN = 0.08             # piksellerin bu kadarı 250'nin üstündeyse görüntü patlamış (parlama/pozlama)
DUZENSIZ_ISIK_ORANI = 0.45     # ışık haritasının en parlak/en karanlık noktası arasındaki göreli fark
BULANIK_NETLIK = 8.0           # nesne kenarlarındaki Laplacian varyansı bunun altındaysa odak kaybı


def kare_netligi(kare_bgr: np.ndarray, nesneler: list[Nesne] | None = None) -> float | None:
    """Nesne kenarlarındaki medyan Laplacian varyansı (yüksek = daha net). Nesne yoksa None."""
    if not nesneler:
        return None
    gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
    pay = max(4, int(round(4 * min(gri.shape[0], gri.shape[1]) / 480.0)))
    netlikler = []
    for n in nesneler:
        x, y, w, h = n.kutu
        bolge = gri[max(y - pay, 0):y + h + pay, max(x - pay, 0):x + w + pay]
        if bolge.size:
            netlikler.append(cv2.Laplacian(bolge, cv2.CV_64F).var())
    return float(np.median(netlikler)) if netlikler else None


def goruntu_kalitesi(kare_bgr: np.ndarray, nesneler: list[Nesne] | None = None) -> list[str]:
    """
    Sunum öncesi kamera kurulumunu denetler: tanıma başarısız olmadan önce nedenini söyler.
    Dönen kodlar: karanlik, patlak, duzensiz_isik, bulanik. Boş liste = görüntü sağlıklı.

    Not: Siyah/koyu mat zemin üzerinde iyi aydınlatılmış parlak metal parçalar varsa (nesne
    parlaklığı yüksek ve zeminle kontrastı güçlü), ortam gerçekte karanlık değildir; sahte
    "karanlik" uyarısı üretilmez.
    """
    uyarilar: list[str] = []
    gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY)
    ort_parlaklik = float(gri.mean())
    if ort_parlaklik < KARANLIK_PARLAKLIK:
        # Siyah zemin üstünde iyi aydınlatılmış nesneler varsa ortam karanlık değildir.
        siyah_zeminde_net = False
        if nesneler:
            nesne_parlakliklar = []
            for n in nesneler:
                x, y, w, h = n.kutu
                bolge = gri[max(y, 0):y + h, max(x, 0):x + w]
                if bolge.size:
                    nesne_parlakliklar.append(float(np.percentile(bolge, 85)))
            if nesne_parlakliklar:
                nesne_p = float(np.median(nesne_parlakliklar))
                zemin_med = float(np.median(gri[::8, ::8]))
                if nesne_p >= 95.0 and (nesne_p - zemin_med) >= 55.0:
                    siyah_zeminde_net = True
        if not siyah_zeminde_net:
            uyarilar.append("karanlik")
    if float((gri > 250).mean()) > PATLAK_ORAN:
        uyarilar.append("patlak")

    kucuk = cv2.resize(gri, (max(gri.shape[1] // 4, 8), max(gri.shape[0] // 4, 8)), interpolation=cv2.INTER_AREA)
    k = max(3, int(min(kucuk.shape) * 0.22) | 1)
    harita = cv2.GaussianBlur(cv2.medianBlur(kucuk, k), (0, 0), k / 4).astype(np.float32)
    ust = float(np.percentile(harita, 98))
    if ust > 1 and (ust - float(np.percentile(harita, 2))) / ust > DUZENSIZ_ISIK_ORANI:
        uyarilar.append("duzensiz_isik")

    netlik = kare_netligi(kare_bgr, nesneler)
    if netlik is not None and netlik < BULANIK_NETLIK:
        uyarilar.append("bulanik")
    return uyarilar


# ───────────────────────────── Profil deposu ─────────────────────────────

ORNEK_CEKIM = 5   # bir öğretme çekiminden çıkan yaklaşık örnek sayısı (düz + odak + 2 ölçek …)
DOGRULAMA_MIN_KARE = 2   # tek karelik yanlış pozitifleri engellemek için gereken en az doğrulama karesi


def _vektor_gecerli_mi(ornek) -> bool:
    """Özellik vektörünün beklenen boyutta ve yalnızca sonlu sayılardan oluştuğunu doğrular."""
    if isinstance(ornek, np.ndarray):
        if ornek.ndim != 1 or ornek.shape[0] != OZELLIK_SAYISI:
            return False
        degerler = ornek.tolist()
    elif isinstance(ornek, (list, tuple)):
        if len(ornek) != OZELLIK_SAYISI:
            return False
        degerler = ornek
    else:
        return False
    return all(
        isinstance(v, (int, float, np.number)) and not isinstance(v, (bool, np.bool_)) and math.isfinite(float(v))
        for v in degerler
    )


def _kmeans_deterministik(xs: np.ndarray, k: int, adim: int = 12) -> np.ndarray:
    """En uzak nokta başlangıçlı deterministik k-means (rastgelelik olmadan tekrarlanabilir kümeleme)."""
    merkezler = [xs[0].copy()]
    for _ in range(1, k):
        d2 = np.min([np.sum((xs - m) ** 2, axis=1) for m in merkezler], axis=0)
        merkezler.append(xs[int(np.argmax(d2))].copy())
    merkezler_dizi = np.asarray(merkezler, dtype=np.float64)
    etiketler = np.zeros(len(xs), dtype=np.int32)
    for _ in range(adim):
        d2 = np.stack([np.sum((xs - m) ** 2, axis=1) for m in merkezler_dizi], axis=1)
        yeni = np.argmin(d2, axis=1)
        if np.array_equal(yeni, etiketler):
            break
        etiketler = yeni
        for c in range(k):
            sec = etiketler == c
            if np.any(sec):
                merkezler_dizi[c] = xs[sec].mean(axis=0)
    return etiketler


def _alt_kumeler_olustur(m: np.ndarray, azami_k: int = AZAMI_ALT_KUME) -> list[tuple[np.ndarray, np.ndarray]]:
    """
    Bir ürünün örneklerini uyarlanabilir çoklu-küme (multi-prototype) Gaussian istatistiklerine çevirir.

    Tek duruşlu ürünlerde tek küme (K=1) korunur; çok duruşlu ürünlerde (ör. yatay + dik civata)
    iç varyansı belirgin düşürüyorsa K=2..azami_k dar alt-küme oluşturulur.
    """
    xs = (m / SAPMA_TABANI) * _AGIRLIK_NORM_KOK
    tek_var = float(np.mean(np.sum((xs - xs.mean(axis=0)) ** 2, axis=1)))
    en_iyi_etiket = np.zeros(len(m), dtype=np.int32)
    en_iyi_var = tek_var

    if len(m) >= 8 and tek_var > 2.2:
        for k in range(2, min(azami_k, len(m) // 4) + 1):
            etiket = _kmeans_deterministik(xs, k)
            if min(int(np.sum(etiket == c)) for c in range(k)) < 3:
                continue
            kume_var = float(sum(
                np.sum((xs[etiket == c] - xs[etiket == c].mean(axis=0)) ** 2)
                for c in range(k)
            ) / len(m))
            if kume_var < 0.55 * en_iyi_var:
                en_iyi_var = kume_var
                en_iyi_etiket = etiket

    kumeler: list[tuple[np.ndarray, np.ndarray]] = []
    for c in np.unique(en_iyi_etiket):
        alt = m[en_iyi_etiket == c]
        kumeler.append((alt.mean(axis=0), np.maximum(alt.std(axis=0), SAPMA_TABANI)))
    return kumeler


def _geometrik_uzaklik(vektor: np.ndarray, ort: np.ndarray, sapma: np.ndarray) -> float:
    """Yalnızca şekil/topoloji/boyut (renkten bağımsız) uzaklığı: akromatik gerçek metal parçalar için."""
    vg, og, sg = vektor[_GEO_INDEKS], ort[_GEO_INDEKS], sapma[_GEO_INDEKS]
    z = (vg - og) / sg
    d2 = float(np.sum(_GEO_AGIRLIK * z * z) / _GEO_AGIRLIK_TOPLAM)
    z_max = float(np.max(np.abs(z) * _GEO_ORAN_KOK))
    if z_max > AYKIRI_Z_ESIK:
        d2 += AYKIRI_Z_KATSAYI * (z_max - AYKIRI_Z_ESIK) ** 2
    if sapma[7] <= 0.40 and abs(float(vektor[7] - ort[7])) >= 0.80:
        d2 += DELIK_UYUSMAZLIK_CEZASI
    return math.sqrt(d2)


def _profil_uzakligi(vektor: np.ndarray, ort: np.ndarray, sapma: np.ndarray) -> float:
    """Ağırlıklı RMS z-skoru + topolojik delik uyuşmazlığı ve aşırı tek-eksen aykırılık cezası."""
    z = (vektor - ort) / sapma
    d2 = float(np.sum(AGIRLIK * z * z) / _AGIRLIK_TOPLAM)
    z_max = float(np.max(np.abs(z) * _AGIRLIK_ORAN_KOK))
    if z_max > AYKIRI_Z_ESIK:
        d2 += AYKIRI_Z_KATSAYI * (z_max - AYKIRI_Z_ESIK) ** 2
    # Topolojik delik kontrolü (indeks 7): kararlı delikli/deliksiz profillerde zıt aday cezalandırılır.
    if sapma[7] <= 0.40 and abs(float(vektor[7] - ort[7])) >= 0.80:
        d2 += DELIK_UYUSMAZLIK_CEZASI
    return math.sqrt(d2)


class ProfilDeposu:
    """Ürün başına öğretilmiş örnek özellikleri; JSON dosyasında kalıcıdır."""

    def __init__(self, dosya: Path | None = None):
        self._dosya = dosya
        self._kilit = threading.Lock()
        self._profiller: dict[int, dict] = {}
        self._istatistik_onbellek: list[tuple[int, str, list[tuple[np.ndarray, np.ndarray]]]] | None = None
        if dosya and dosya.exists():
            try:
                ham = json.loads(dosya.read_text(encoding="utf-8"))
                if not isinstance(ham, dict):
                    ham = {}
            except (json.JSONDecodeError, OSError, ValueError):
                ham = {}

            for k, v in ham.items():
                if not isinstance(v, dict):
                    continue
                try:
                    urun_id = int(k)
                except (TypeError, ValueError):
                    continue
                ham_ornekler = v.get("ornekler", [])
                if not isinstance(ham_ornekler, list):
                    continue
                gecerli = [[float(x) for x in o] for o in ham_ornekler if _vektor_gecerli_mi(o)]
                elenen = len(ham_ornekler) - len(gecerli)
                if elenen:
                    log.warning("Profil %s: beklenen boyut (%d) dışı veya geçersiz %d örnek atlandı.",
                                urun_id, OZELLIK_SAYISI, elenen)
                if not gecerli:
                    continue

                kayit = {"ad": str(v.get("ad", urun_id)), "ornekler": gecerli}
                if "cekimler" in v and isinstance(v["cekimler"], list) and elenen == 0:
                    cekimler = [int(c) for c in v["cekimler"] if isinstance(c, int) and c >= 0]
                    if sum(cekimler) == len(gecerli):
                        kayit["cekimler"] = cekimler
                bilgiler = v.get("bilgiler")
                if ("cekimler" in kayit and isinstance(bilgiler, list) and len(bilgiler) == len(kayit["cekimler"])
                        and all(isinstance(b, dict) and isinstance(b.get("id"), str) for b in bilgiler)):
                    kayit["bilgiler"] = bilgiler
                if "cekimler" not in kayit:
                    # Eski kayıtlarda çekim bilgisi yok (ya da bozuk örnek elendi): örnek sayısından tahmin edilir.
                    n = len(gecerli)
                    kayit["cekimler"] = [ORNEK_CEKIM] * (n // ORNEK_CEKIM) + ([n % ORNEK_CEKIM] if n % ORNEK_CEKIM else [])
                # Kimliği olmayan eski çekimler de tek tek silinip taşınabilsin.
                kayit.setdefault("bilgiler", [{"id": f"eski-{urun_id}-{i}", "zaman": None}
                                              for i in range(len(kayit["cekimler"]))])
                self._profiller[urun_id] = kayit

    @property
    def goruntu_dizini(self) -> Path | None:
        """Öğretim fotoğraflarının klasörü (profil dosyasının yanında); dosyasız depoda None."""
        return self._dosya.with_name(f"{self._dosya.stem}_goruntuleri") if self._dosya else None

    def kimlikler(self) -> set[str]:
        with self._kilit:
            return {b["id"] for p in self._profiller.values() for b in p["bilgiler"]}

    def cekimler(self) -> list[dict]:
        """Ürün başına çekim listesi (en yeni önce): öğretim ekranı için."""
        with self._kilit:
            return [{"urunId": k, "ad": v["ad"], "ornekSayisi": len(v["ornekler"]),
                     "cekimler": [{"id": b["id"], "zaman": b.get("zaman"), "ornekSayisi": n}
                                  for n, b in zip(v["cekimler"], v["bilgiler"])][::-1]}
                    for k, v in sorted(self._profiller.items())]

    def _cekim_cikar(self, urun_id: int, kimlik: str) -> tuple[list, dict] | None:
        """Kilit altında çağrılır: çekimin örneklerini profilden çıkarıp döndürür."""
        profil = self._profiller.get(urun_id)
        sira = next((i for i, b in enumerate(profil["bilgiler"]) if b["id"] == kimlik), None) if profil else None
        if sira is None:
            return None
        # Konum sondan hesaplanır: eski kayıtların başında hiçbir çekime ait olmayan örnek olabilir.
        son = len(profil["ornekler"]) - sum(profil["cekimler"][sira + 1:])
        bas = son - profil["cekimler"][sira]
        ornekler = profil["ornekler"][bas:son]
        del profil["ornekler"][bas:son]
        del profil["cekimler"][sira]
        bilgi = profil["bilgiler"].pop(sira)
        if not profil["cekimler"]:
            del self._profiller[urun_id]
        return ornekler, bilgi

    def _cekim_ekle(self, urun_id: int, ad: str, ornekler: list, bilgi: dict) -> int:
        """Kilit altında çağrılır."""
        profil = self._profiller.setdefault(urun_id, {"ad": ad, "ornekler": [], "cekimler": [], "bilgiler": []})
        profil["ad"] = ad or profil["ad"]
        profil["ornekler"].extend(ornekler)
        profil["cekimler"].append(len(ornekler))
        profil["bilgiler"].append(bilgi)
        profil["ornekler"] = profil["ornekler"][-120:]   # en yeni 120 örnek yeter
        while profil["cekimler"] and sum(profil["cekimler"]) > len(profil["ornekler"]):
            profil["cekimler"].pop(0)
            profil["bilgiler"].pop(0)
        return len(profil["ornekler"])

    def cekim_sil(self, urun_id: int, kimlik: str) -> bool:
        with self._kilit:
            if self._cekim_cikar(urun_id, kimlik) is None:
                return False
            self._istatistik_onbellek = None
            self._kaydet()
            return True

    def cekim_tasi(self, urun_id: int, kimlik: str, hedef_id: int, hedef_ad: str) -> bool:
        """Yanlış ürüne öğretilmiş çekimi doğru ürüne taşır."""
        with self._kilit:
            cikan = self._cekim_cikar(urun_id, kimlik)
            if cikan is None:
                return False
            self._cekim_ekle(hedef_id, hedef_ad, *cikan)
            self._istatistik_onbellek = None
            self._kaydet()
            return True

    def ekle(self, urun_id: int, ad: str, ozellikler: list[np.ndarray], kimlik: str | None = None) -> int:
        gecerli = []
        for o in ozellikler:
            if not _vektor_gecerli_mi(o):
                raise ValueError(f"Özellik vektörü {OZELLIK_SAYISI} adet sonlu sayıdan oluşmalıdır.")
            gecerli.append([float(x) for x in (o.tolist() if isinstance(o, np.ndarray) else o)])
        with self._kilit:
            toplam = self._cekim_ekle(urun_id, ad, gecerli, {"id": kimlik or uuid.uuid4().hex, "zaman": time.time()})
            self._istatistik_onbellek = None
            self._kaydet()
            return toplam

    def son_cekimi_sil(self, urun_id: int) -> dict | None:
        """Son öğretme çekiminin örneklerini geri alır (yanlış ürün öğretildiyse). Profil yoksa None."""
        with self._kilit:
            profil = self._profiller.get(urun_id)
            if not profil or not profil["cekimler"]:
                return None
            adet = profil["cekimler"].pop()
            profil["bilgiler"].pop()
            if adet:
                del profil["ornekler"][-adet:]
            if not profil["ornekler"]:
                del self._profiller[urun_id]
                sonuc = {"toplamOrnek": 0, "cekimSayisi": 0}
            else:
                sonuc = {"toplamOrnek": len(profil["ornekler"]), "cekimSayisi": len(profil["cekimler"])}
            self._istatistik_onbellek = None
            self._kaydet()
            return sonuc

    def sil(self, urun_id: int) -> bool:
        with self._kilit:
            var = self._profiller.pop(urun_id, None) is not None
            if var:
                self._istatistik_onbellek = None
                self._kaydet()
            return var

    def liste(self) -> list[dict]:
        with self._kilit:
            return [{"urunId": k, "ad": v["ad"], "ornekSayisi": len(v["ornekler"]),
                     "cekimSayisi": len(v["cekimler"])}
                    for k, v in sorted(self._profiller.items())]

    def _kaydet(self) -> None:
        if not self._dosya:
            return
        self._dosya.parent.mkdir(parents=True, exist_ok=True)
        veri = json.dumps(self._profiller, ensure_ascii=False)
        gecici_yol: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self._dosya.parent,
                prefix=f".{self._dosya.name}.", suffix=".tmp", delete=False,
            ) as f:
                gecici_yol = Path(f.name)
                f.write(veri)
                f.flush()
                os.fsync(f.fileno())
            os.replace(gecici_yol, self._dosya)
        except BaseException:
            if gecici_yol is not None:
                gecici_yol.unlink(missing_ok=True)
            raise

    def _istatistik(self) -> list[tuple[int, str, list[tuple[np.ndarray, np.ndarray]]]]:
        """(urun_id, ad, [(ortalama, sapma), ...]) önbellekli alt-küme istatistik listesi."""
        if self._istatistik_onbellek is not None:
            return self._istatistik_onbellek
        sonuc: list[tuple[int, str, list[tuple[np.ndarray, np.ndarray]]]] = []
        for urun_id, p in self._profiller.items():
            m = np.array(p["ornekler"], dtype=np.float64)
            if m.ndim != 2 or m.shape[0] == 0 or m.shape[1] != OZELLIK_SAYISI:
                continue
            sonuc.append((urun_id, p["ad"], _alt_kumeler_olustur(m)))
        self._istatistik_onbellek = sonuc
        return sonuc

    def siniflandir_ayrintili(self, ozellik: np.ndarray) -> tuple[int | None, str | None, float, float, float]:
        """
        En olası ürün, güveni, ikinci en olası ürünün güveni ve en küçük profil uzaklığı.
        İkinci güven, iki ürün arasında kararsız kalınan (ör. üst üste/kısmi gizli) adayları
        belirsiz olarak ayırmak için kullanılır.
        """
        if not _vektor_gecerli_mi(ozellik):
            raise ValueError(f"Özellik vektörü {OZELLIK_SAYISI} adet sonlu sayıdan oluşmalıdır.")
        vektor = np.asarray(ozellik, dtype=np.float64)
        with self._kilit:
            adaylar = list(self._istatistik())
        if not adaylar:
            return None, None, 0.0, 0.0, float("inf")

        uzakliklar = [
            min(_profil_uzakligi(vektor, ort, sapma) for ort, sapma in kumeler)
            for _, _, kumeler in adaylar
        ]

        benzerlik = [math.exp(-0.5 * (d / KESKINLIK) ** 2) for d in uzakliklar]
        bilinmiyor = math.exp(-0.5 * ((BILINMIYOR_UZAKLIK / 2.0) / KESKINLIK) ** 2)
        payda = sum(benzerlik) + bilinmiyor

        sirali = sorted(range(len(benzerlik)), key=lambda i: benzerlik[i], reverse=True)
        en_iyi = sirali[0]
        guven = benzerlik[en_iyi] / payda
        ikinci = (benzerlik[sirali[1]] / payda) if len(sirali) >= 2 else 0.0
        urun_id, ad, _ = adaylar[en_iyi]

        # Akromatik gerçek metal geri dönüşü (ör. çelik gri somun vs sarı öğretilmiş profil ya da
        # siyah/beyaz zemin parlaklık farkı): aday renksiz metalse (doygunluk < 0.24) ve tam renk+şekil
        # eşleşmesi düşük kaldıysa, yalnızca geometri (delik, en-boy, yuvarlaklık, doluluk, köşe, boyut)
        # ile benzersiz ve sıkı eşleşme (d_geo < 1.35, ikinciyle fark >= 1.5) varsa onu kabul et.
        if guven < 0.50 and float(vektor[3]) < 0.24:
            geo_uzakliklar = [
                min(_geometrik_uzaklik(vektor, ort, sapma) for ort, sapma in kumeler)
                for _, _, kumeler in adaylar
            ]
            geo_sirali = sorted(range(len(geo_uzakliklar)), key=lambda i: geo_uzakliklar[i])
            g0 = geo_sirali[0]
            d0 = geo_uzakliklar[g0]
            d1 = geo_uzakliklar[geo_sirali[1]] if len(geo_sirali) >= 2 else float("inf")
            if d0 < 1.65 and (d1 - d0) >= 1.50:
                geo_benz = [math.exp(-0.5 * (d / KESKINLIK) ** 2) for d in geo_uzakliklar]
                geo_payda = sum(geo_benz) + bilinmiyor
                g_guven = geo_benz[g0] / geo_payda
                g_ikinci = (geo_benz[geo_sirali[1]] / geo_payda) if len(geo_sirali) >= 2 else 0.0
                if g_guven > guven:
                    uid_g, ad_g, _ = adaylar[g0]
                    return uid_g, ad_g, float(g_guven), float(g_ikinci), float(d0)

        return urun_id, ad, float(guven), float(ikinci), float(uzakliklar[en_iyi])

    def siniflandir(self, ozellik: np.ndarray) -> tuple[int | None, str | None, float]:
        """En olası ürün ve güveni (çoklu-küme Gaussian + tek-eksen aykırılık cezası)."""
        urun_id, ad, guven, _, _ = self.siniflandir_ayrintili(ozellik)
        return urun_id, ad, guven


# ───────────────────────────── Tanıma ─────────────────────────────

def kutu_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """İki (x, y, w, h) kutusu arasındaki kesişim/birleşim (IoU) oranı."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    kes = float((x1 - x0) * (y1 - y0))
    birlesim = float(a[2] * a[3] + b[2] * b[3]) - kes
    return kes / birlesim if birlesim > 0 else 0.0


def _tekrar_tespitleri_ele(tespitler: list[Tespit], iou_esik: float = TEKRAR_IOU_ESIK) -> list[Tespit]:
    """
    Aynı fiziksel nesnenin birden fazla kez veya çelişkili (ör. hem Civata hem üst üste)
    sayılmasını önlemek için yüksek örtüşmeli kutuları eler.
    """
    if len(tespitler) <= 1:
        return tespitler
    sirali = sorted(
        tespitler,
        key=lambda t: (t.urun_id is not None, t.guven, t.alan),
        reverse=True,
    )
    secilen: list[Tespit] = []
    for aday in sirali:
        cakisma = False
        for s in secilen:
            iou = kutu_iou(aday.kutu, s.kutu)
            if iou >= iou_esik:
                cakisma = True
                break
            # Tanınan bir nesnenin üzerinde çelişkili belirsiz/üst-üste kutusu varsa onu ele.
            if s.urun_id is not None and aday.urun_id is None:
                if iou >= 0.45 or _kutu_ortusmesi(aday.kutu, s.kutu) >= 0.70 or _kutu_ortusmesi(s.kutu, aday.kutu) >= 0.75:
                    cakisma = True
                    break
        if not cakisma:
            secilen.append(aday)
    return secilen


def _uyari_uret(durum: str) -> list[str]:
    if durum == "ust_uste":
        return [UYARI_TANINAMADI, UYARI_UST_USTE, UYARI_AYIRIN]
    if durum == "temas":
        return [UYARI_TANINAMADI, UYARI_TEMAS, UYARI_AYIRIN]
    if durum in ("belirsiz", "bilinmiyor"):
        return [UYARI_TANINAMADI, UYARI_AYIRIN]
    return []


def sahne_uyarilari(tespitler: list[Tespit]) -> list[str]:
    """Karedeki tüm belirsiz / temas / üst-üste tespitlerden tekilleştirilmiş kullanıcı uyarıları üretir."""
    sonuc: list[str] = []
    for t in tespitler:
        for u in t.uyarilar:
            if u not in sonuc:
                sonuc.append(u)
    return sonuc


def _birlesik_suphesi(n: Nesne, depo: ProfilDeposu, kare_alani: float) -> str:
    """
    Tanınamayan bir nesnenin basit bir yabancı cisim mi yoksa birbirine temas eden / üst üste
    binmiş parçalar mı olduğunu geometrik ipuçlarıyla tahmin eder.
    """
    if n.kaynak_durum == "ust_uste":
        return "ust_uste"
    if n.kaynak_durum == "temas":
        return "temas"
    doluluk = float(n.ozellik[5])
    yuvarlaklik = float(n.ozellik[4])
    delik = float(n.ozellik[7])
    boyut = float(n.ozellik[9])
    # Tek delik var ama şekil uzamış/yuvarlaklığı bozulmuş -> büyük olasılıkla somun/rondela üst üste.
    if delik >= 0.5 and yuvarlaklik < 0.68:
        return "ust_uste"
    # Öğretilmiş profillerin ortanca boyutundan belirgin biçimde büyük + içbükey -> birleşik/üst üste.
    with depo._kilit:
        ist = list(depo._istatistik())
    if ist:
        ort_boyutlar = [float(ort[9]) for _, _, kumeler in ist for ort, _ in kumeler]
        if ort_boyutlar:
            en_buyuk_profil = max(ort_boyutlar)
            if boyut > en_buyuk_profil * 1.28 and doluluk < 0.90:
                return "ust_uste"
    if doluluk < 0.70 and float(n.ozellik[6]) < 1.1 and n.alan / max(kare_alani, 1.0) > 0.002:
        return "temas"
    return "bilinmiyor"


def tani(
    kare_bgr: np.ndarray,
    depo: ProfilDeposu,
    min_guven: float = 0.0,
    zemin_bgr: np.ndarray | None = None,
    min_fark: float | None = None,
) -> list[Tespit]:
    """Karedeki her nesne için en olası ürünü bulur; belirsiz ve üst-üste adaylarda rastgele ürün üretmez."""
    if kare_bgr is None or kare_bgr.size == 0 or kare_bgr.ndim != 3 or kare_bgr.shape[2] != 3:
        return []
    kare_alani = float(kare_bgr.shape[0] * kare_bgr.shape[1])
    fark_esik = MIN_GUVEN_FARK if min_fark is None else float(min_fark)
    tespitler: list[Tespit] = []
    for n in nesneleri_bul(kare_bgr, depo.siniflandir, min_guven if min_guven > 0 else 0.5, zemin_bgr=zemin_bgr):
        urun_id, ad, guven, ikinci_guven, _ = depo.siniflandir_ayrintili(n.ozellik)
        belirsiz_fark = (min_guven > 0 and guven >= min_guven and (guven - ikinci_guven) < fark_esik)
        # Boyut/alan taşması kontrolü: eşleşen profilin beklenen alanından belirgin biçimde büyük
        # (>1.56× alan) ve şekil olarak da tekil somun/civata geometrisinden sapmış bir blob
        # (ör. deliğinden civata gövdesi geçen somun: doluluk < 0.90, en_boy < 1.15) üst üste sayılır.
        # Kameraya daha yakın çekimdeki (ör. 16:9 iPhone/Camo) temiz tekil somun veya uzun civata
        # yalnızca büyük göründüğü için yanlışlıkla üst üste sayılmaz.
        alan_tasmasi = False
        temiz_somun_geometrisi = float(n.ozellik[7]) >= 0.5 and float(n.ozellik[5]) >= 0.92 and float(n.ozellik[4]) >= 0.78
        temiz_civata_geometrisi = float(n.ozellik[7]) < 0.5 and float(n.ozellik[6]) >= 1.25 and float(n.ozellik[5]) >= 0.65
        if (min_guven > 0 and urun_id is not None and min_guven <= guven < 0.86
                and not temiz_somun_geometrisi and not temiz_civata_geometrisi):
            with depo._kilit:
                eslesen_kumeler = next((k for uid, _, k in depo._istatistik() if uid == urun_id), None)
            if eslesen_kumeler:
                en_buyuk_profil_boyut = max(float(ort[9]) for ort, _ in eslesen_kumeler)
                if float(n.ozellik[9]) > en_buyuk_profil_boyut * 1.25:
                    alan_tasmasi = True
        if guven < min_guven or belirsiz_fark or alan_tasmasi:
            urun_id, ad = None, None
            durum = "ust_uste" if alan_tasmasi else _birlesik_suphesi(n, depo, kare_alani)
            if durum == "bilinmiyor" and belirsiz_fark:
                durum = "belirsiz"
            uyarilar = _uyari_uret(durum)
        else:
            durum = "tanindi"
            uyarilar = []
        tespitler.append(Tespit(urun_id, ad, guven, n.kutu, n.alan, durum=durum, uyarilar=uyarilar))
    return _tekrar_tespitleri_ele(tespitler)


def baskin_urun(tespitler: list[Tespit], min_guven: float) -> dict | None:
    """Karedeki baskın ürün: en çok nesne ve en yüksek ortalama güven."""
    sayac: dict[int, list[Tespit]] = {}
    for t in tespitler:
        if t.urun_id is not None and t.guven >= min_guven:
            sayac.setdefault(t.urun_id, []).append(t)
    if not sayac:
        return None

    urun_id, liste = max(sayac.items(), key=lambda kv: (len(kv[1]), np.mean([t.guven for t in kv[1]])))
    return {
        "urunId": urun_id, "urunAdi": liste[0].urun_adi,
        "guven": round(float(np.mean([t.guven for t in liste])), 3), "adet": len(liste),
    }


def dogrulama_karari(analizler: list[list[Tespit]], beklenen_id: int, depo: "ProfilDeposu",
                     min_guven: float) -> dict:
    """
    "Ürünü kameraya göster" doğrulaması: son karelerin oylamasıyla, gösterilen ürün beklenen ürün mü?

    durum: ogretilmemis (beklenen ürün için profil yok) | bekliyor (kamerada nesne yok) |
           dogru | yanlis (başka bir ürün algılandı) | taninmadi (nesne var, hiçbir ürüne benzemiyor) |
           belirsiz (kareler birbirini tutmuyor: el/titreme)
    """
    profiller = {p["urunId"]: p["ad"] for p in depo.liste()}
    if beklenen_id not in profiller:
        return {"durum": "ogretilmemis", "algilanan": None, "nesneSayisi": 0, "guven": 0.0}

    etiketler: list[tuple[str, Tespit | None]] = []
    for tespitler in analizler:
        taninan = [t for t in tespitler if t.urun_id is not None and t.guven >= min_guven]
        if not tespitler:
            etiketler.append(("bekliyor", None))
        elif not taninan:
            etiketler.append(("taninmadi", max(tespitler, key=lambda t: t.alan)))
        else:
            en_iyi = max(taninan, key=lambda t: t.guven)
            # Beklenen ürün karede varsa doğrudur: yanındaki başka bir parça sonucu değiştirmez.
            dogru = [t for t in taninan if t.urun_id == beklenen_id]
            etiketler.append(("dogru", max(dogru, key=lambda t: t.guven)) if dogru else ("yanlis", en_iyi))

    if not etiketler:
        return {"durum": "bekliyor", "algilanan": None, "nesneSayisi": 0, "guven": 0.0}

    # Beklenen ürün ardışık en az DOGRULAMA_MIN_KARE (2) karede doğrulandıysa kabul edilir:
    # tek karelik yanlış pozitif (gölge/yansıma/el) doğrudan onay üretmez; ancak ürün
    # sahneye konduğunda başka cisimler olsa bile 2 ardışık kareyle hızlıca kabul edilir.
    son_kareler = etiketler[-DOGRULAMA_MIN_KARE:]
    if len(son_kareler) == DOGRULAMA_MIN_KARE and all(d == "dogru" and t is not None for d, t in son_kareler):
        en_iyi = max((t for _, t in son_kareler if t is not None), key=lambda t: t.guven)
        return {
            "durum": "dogru",
            "algilanan": {"urunId": en_iyi.urun_id, "urunAdi": en_iyi.urun_adi, "guven": round(en_iyi.guven, 3)},
            "nesneSayisi": len(analizler[-1]), "guven": round(en_iyi.guven, 3),
        }

    sayac: dict[str, int] = {}
    for d, _ in etiketler:
        sayac[d] = sayac.get(d, 0) + 1
    en_cok = max(sayac.values())
    liderler = [d for d, oy in sayac.items() if oy == en_cok]
    if len(liderler) != 1 or en_cok * 2 < len(etiketler):
        durum = "belirsiz"
    else:
        durum = liderler[0]
        if durum == "dogru" and en_cok < DOGRULAMA_MIN_KARE:
            durum = "belirsiz"

    ornek = next((t for d, t in reversed(etiketler) if d == durum and t is not None), None)
    return {
        "durum": durum,
        "algilanan": None if ornek is None or ornek.urun_id is None
        else {"urunId": ornek.urun_id, "urunAdi": ornek.urun_adi, "guven": round(ornek.guven, 3)},
        "nesneSayisi": len(analizler[-1]) if analizler else 0,
        "guven": round(ornek.guven, 3) if ornek else 0.0,
    }


def etiketle(kare_bgr: np.ndarray, tespitler: list[Tespit]) -> np.ndarray:
    """Önizleme için nesnelerin çevresine kutu, (varsa) segmentasyon maskesi ve ürün adı çizer."""
    cikti = kare_bgr.copy()
    maske_katman = None
    for idx, t in enumerate(tespitler):
        x, y, w, h = t.kutu
        taninan = t.urun_id is not None
        if taninan:
            renk = (80, 200, 80)
            etiket = f"{t.urun_adi} %{t.guven * 100:.0f}"
        elif t.durum in ("ust_uste", "temas"):
            renk = (30, 165, 255)   # turuncu: üst üste / temas uyarısı
            etiket = "ust uste!" if t.durum == "ust_uste" else "temas!"
        elif t.durum == "belirsiz":
            renk = (40, 200, 230)
            etiket = "belirsiz"
        else:
            renk = (60, 60, 230)
            etiket = "bilinmiyor"
        if t.poligon and len(t.poligon) >= 3:
            if maske_katman is None:
                maske_katman = cikti.copy()
            # Her örneğe ayırt edilebilir yarı-saydam maske rengi ver.
            palet = [(80, 210, 90), (240, 180, 50), (80, 220, 240), (210, 110, 240)]
            m_renk = palet[(int(t.urun_id or idx)) % len(palet)]
            pts = np.array(t.poligon, dtype=np.int32).reshape(-1, 1, 2)
            cv2.fillPoly(maske_katman, [pts], m_renk)
            cv2.polylines(cikti, [pts], True, m_renk, 2, cv2.LINE_AA)
        cv2.rectangle(cikti, (x, y), (x + w, y + h), renk, 2)
        cv2.putText(cikti, etiket, (x, max(y - 6, 12)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, renk, 1, cv2.LINE_AA)
    if maske_katman is not None:
        cv2.addWeighted(maske_katman, 0.32, cikti, 0.68, 0, cikti)
    return cikti
