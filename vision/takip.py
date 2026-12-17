"""
Gerçek zamanlı nesne takibi ve zamansal kararlılık (multi-frame validation & smoothing).

Sabit duran nesnelerde ürün adının ve adedinin kareler arasında titremesini engeller,
tek karelik yanlış pozitifleri eler, aynı nesnenin çift sayılmasını önler ve kamera
karşısından kaldırılan nesnelerin eski tespitlerini hızlıca temizler.
"""
from __future__ import annotations

import math
import os
import time
from collections import Counter, deque
from dataclasses import dataclass, field

import tanima


def _kutu_merkez(k: tuple[int, int, int, int]) -> tuple[float, float]:
    return k[0] + k[2] * 0.5, k[1] + k[3] * 0.5


def _eslesme_skoru(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """IoU ve normalize merkez mesafesini birleştiren [0, 1] eşleşme skoru."""
    iou = tanima.kutu_iou(a, b)
    if iou >= 0.25:
        return 0.5 + 0.5 * iou
    ax, ay = _kutu_merkez(a)
    bx, by = _kutu_merkez(b)
    olcek = max(a[2], a[3], b[2], b[3], 12)
    mesafe = math.hypot(ax - bx, ay - by) / olcek
    if mesafe <= 0.65:
        return 0.5 * (1.0 - mesafe / 0.65)
    return 0.0


@dataclass
class _Iz:
    iz_id: int
    kutu: tuple[int, int, int, int]
    alan: float
    son_zaman: float
    gorulme: int = 1
    kayip: int = 0
    poligon: list[list[int]] = field(default_factory=list)
    gecmis: deque = field(default_factory=lambda: deque(maxlen=5))


class NesneTakipci:
    """
    Kareler arası IoU + merkez eşleştirmeli hafif nesne takipçisi (CPU dostu, harici bağımlılıksız).

    Parametreler (ortam değişkenleriyle de ayarlanabilir):
    - `min_gorulme`: yeni nesnenin kesin sayılması için gereken ardışık/toplam kare (varsayılan 2).
    - `max_kayip`: nesne kaldırıldıktan sonra en fazla kaç kare bekleneceği (varsayılan 1 -> 2. boş karede düşer).
    - `pencere`: sınıf oylaması ve güven ortalaması için saklanan kare sayısı (varsayılan 5).
    - `kutu_yumusatma`: sabit nesnede kutu titremesini azaltan EMA katsayısı (0.0–1.0).
    """

    def __init__(
        self,
        *,
        min_gorulme: int | None = None,
        max_kayip: int | None = None,
        pencere: int = 5,
        kutu_yumusatma: float = 0.65,
    ):
        self.min_gorulme = max(1, int(
            os.environ.get("VISION_TAKIP_MIN_KARE", "2") if min_gorulme is None else min_gorulme
        ))
        self.max_kayip = max(0, int(
            os.environ.get("VISION_TAKIP_MAX_KAYIP", "1") if max_kayip is None else max_kayip
        ))
        self.pencere = max(1, int(pencere))
        self.kutu_yumusatma = min(max(float(kutu_yumusatma), 0.1), 1.0)
        self._izler: list[_Iz] = []
        self._siradaki_id = 1

    def sifirla(self) -> None:
        self._izler.clear()
        self._siradaki_id = 1

    def guncelle(
        self,
        tespitler: list[tanima.Tespit],
        *,
        min_guven: float = 0.5,
        zaman: float | None = None,
    ) -> list[tanima.Tespit]:
        """Yeni kare tespitlerini mevcut izlerle eşleştirir ve kararlı tespit listesini döndürür."""
        simdi = time.time() if zaman is None else float(zaman)
        temiz = tanima._tekrar_tespitleri_ele(list(tespitler))

        # Boş kare: tüm izlerin kayıp sayacını artır, eşiği aşanları hemen sil.
        if not temiz:
            kalan: list[_Iz] = []
            for iz in self._izler:
                iz.kayip += 1
                if iz.kayip <= self.max_kayip:
                    kalan.append(iz)
            self._izler = kalan
            return self._kararli_cikti(min_guven)

        # Açgözlü en iyi 1-1 eşleştirme (aynı nesnenin çift sayılmasını engeller).
        skorlar: list[tuple[float, int, int]] = []
        for ii, iz in enumerate(self._izler):
            for ti, t in enumerate(temiz):
                s = _eslesme_skoru(iz.kutu, t.kutu)
                if s > 0.0:
                    skorlar.append((s, ii, ti))
        skorlar.sort(key=lambda x: x[0], reverse=True)

        eslesen_iz: set[int] = set()
        eslesen_tespit: set[int] = set()
        a = self.kutu_yumusatma

        for _, ii, ti in skorlar:
            if ii in eslesen_iz or ti in eslesen_tespit:
                continue
            eslesen_iz.add(ii)
            eslesen_tespit.add(ti)
            iz = self._izler[ii]
            t = temiz[ti]
            kx, ky, kw, kh = iz.kutu
            tx, ty, tw, th = t.kutu
            iz.kutu = (
                int(round(a * tx + (1.0 - a) * kx)),
                int(round(a * ty + (1.0 - a) * ky)),
                int(round(a * tw + (1.0 - a) * kw)),
                int(round(a * th + (1.0 - a) * kh)),
            )
            iz.alan = a * t.alan + (1.0 - a) * iz.alan
            iz.son_zaman = simdi
            iz.gorulme += 1
            iz.kayip = 0
            if t.poligon:
                iz.poligon = list(t.poligon)
            iz.gecmis.append((t.urun_id, t.urun_adi, t.guven, t.durum, tuple(t.uyarilar)))

        # Eşleşmeyen eski izler: kayıp artır, eşiği aşanları kaldır.
        yeni_izler: list[_Iz] = []
        for ii, iz in enumerate(self._izler):
            if ii in eslesen_iz:
                yeni_izler.append(iz)
            else:
                iz.kayip += 1
                if iz.kayip <= self.max_kayip:
                    yeni_izler.append(iz)

        # Eşleşmeyen yeni tespitler için yeni iz aç.
        for ti, t in enumerate(temiz):
            if ti in eslesen_tespit:
                continue
            iz = _Iz(
                iz_id=self._siradaki_id, kutu=t.kutu, alan=t.alan,
                son_zaman=simdi, gorulme=1, kayip=0,
                poligon=list(t.poligon) if t.poligon else [],
                gecmis=deque([(t.urun_id, t.urun_adi, t.guven, t.durum, tuple(t.uyarilar))], maxlen=self.pencere),
            )
            self._siradaki_id += 1
            yeni_izler.append(iz)

        self._izler = yeni_izler
        return self._kararli_cikti(min_guven)

    def _kararli_cikti(self, min_guven: float) -> list[tanima.Tespit]:
        cikti: list[tanima.Tespit] = []
        for iz in self._izler:
            if iz.gorulme < self.min_gorulme:
                continue
            # İz penceresinde sınıf oylaması + güven ortalaması.
            gecmis = list(iz.gecmis)
            oylar = Counter(g[0] for g in gecmis)
            kazanan_id, kazanan_oy = oylar.most_common(1)[0]
            ilgili = [g for g in gecmis if g[0] == kazanan_id]
            ort_guven = sum(g[2] for g in ilgili) / len(ilgili)
            son = ilgili[-1]
            # Çoklu kare tutarlılık: kazanan sınıf en az min_gorulme karede tutarlı görülmemişse onaylama
            if kazanan_id is None or ort_guven < min_guven or kazanan_oy < self.min_gorulme:
                if kazanan_id is not None and kazanan_oy < self.min_gorulme:
                    continue
                urun_id, urun_adi = None, None
                durum = son[3] if son[3] != "tanindi" else "belirsiz"
                uyarilar = list(son[4]) if son[4] else tanima._uyari_uret(durum)
            else:
                urun_id, urun_adi = kazanan_id, son[1]
                durum = "tanindi"
                uyarilar = []
            cikti.append(tanima.Tespit(
                urun_id=urun_id, urun_adi=urun_adi, guven=float(ort_guven),
                kutu=iz.kutu, alan=float(iz.alan), durum=durum, uyarilar=uyarilar,
                poligon=list(iz.poligon),
            ))
        return tanima._tekrar_tespitleri_ele(cikti)
