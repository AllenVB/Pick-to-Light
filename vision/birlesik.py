"""
Kamera + tartı birleşik sayımı: üst üste binen ürünlerde altta kalan parça kamerada görünmez ama tartılır.

Kameranın gördüğü adet alt sınırdır; toplam ağırlık kalanını söyler. Sırayla:
1. Görünenlerin ağırlığı tartıyla uyuşuyorsa sayım görünenlerdir ("uyumlu") ve referans olarak saklanır.
2. Uyuşmuyorsa son kesin sayımdan ağırlık DEĞİŞİMİNE uyan en yakın sayım aranır. Ürünler yalnızca üst üste
   konduysa ağırlık değişmez, sayım da değişmez; biri alındıysa değişim hangisi olduğunu gösterir.
3. Referans yoksa ya da çok değiştiyse eksik ağırlığı en az gizli parçayla açıklayan bileşim aranır; önce
   karede zaten görünen ürünler denenir.
Aynı derecede iyi birden çok cevap varsa (ör. 10 g kanca / 11 g pil) sayı uydurulmaz: "belirsiz" denir.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

EK_PARCA_SINIRI = 6          # tek seferde en çok bu kadar gizli parça / değişen parça aranır
AZAMI_SAPMA_G = 4.5          # en hafif ürün 10 g: tolerans yarısını geçemez
# Kartın sıfırı eksik gösterir: 47–281 g arasındaki canlı ölçümlerde 2,0–3,8 g eksik okudu. Son kesin
# sayımda ölçülen kayma varsa o kullanılır.
VARSAYILAN_KAYMA_G = -2.7
KAYMA_ARALIGI_G = (-7.0, 3.0)


@dataclass(frozen=True)
class Birim:
    ad: str
    gram: float


@dataclass
class Sonuc:
    durum: str                                   # uyumlu | tamamlandi | belirsiz | tutarsiz | tartisiz
    adetler: dict[int, int]
    gizli: dict[int, int] = field(default_factory=dict)
    eksik_g: float = 0.0


@dataclass
class _Referans:
    adetler: dict[int, int]
    gram: float


def _degisim_toleransi(fark: float) -> float:
    return min(AZAMI_SAPMA_G, 2.0 + 0.01 * abs(fark))


class BirlesikSayim:
    """Son kesin sayımı hatırlayarak görünen adetleri tartıyla tamamlar."""

    def __init__(self) -> None:
        self._ref: _Referans | None = None

    def sifirla(self) -> None:
        self._ref = None

    def say(self, gorunen: dict[int, int], gram: float | None, birimler: dict[int, Birim]) -> Sonuc:
        gorunen = {u: n for u, n in gorunen.items() if n > 0}
        # Birim ağırlığı bilinmeyen bir ürün görünüyorsa toplam ağırlık yorumlanamaz.
        if gram is None or not birimler or any(u not in birimler for u in gorunen):
            return Sonuc("tartisiz", gorunen)

        idler = sorted(birimler)
        g = np.array([birimler[u].gram for u in idler])
        alt = np.array([gorunen.get(u, 0) for u in idler])
        # Tartının sıfırı birkaç gram kaymış olabilir; son kesin sayımda ölçülen kayma düşülür.
        kayma = VARSAYILAN_KAYMA_G
        if self._ref is not None:
            ref = np.array([self._ref.adetler.get(u, 0) for u in idler])
            kayma = float(np.clip(self._ref.gram - ref @ g, *KAYMA_ARALIGI_G))
        eksik = float(gram - alt @ g)

        if KAYMA_ARALIGI_G[0] <= eksik <= KAYMA_ARALIGI_G[1] and abs(eksik - kayma) <= AZAMI_SAPMA_G:
            self._ref = _Referans(dict(gorunen), gram)
            return Sonuc("uyumlu", gorunen, eksik_g=eksik)
        if eksik < KAYMA_ARALIGI_G[1]:
            return Sonuc("tutarsiz", gorunen, eksik_g=eksik)

        bulunan = self._referanstan(gram, g, alt, idler)
        if bulunan is None:
            bulunan = self._en_az_ek(eksik - kayma, g, alt, AZAMI_SAPMA_G)
        if bulunan is None:
            return Sonuc("belirsiz", gorunen, eksik_g=eksik - kayma)
        adetler = {u: int(n) for u, n in zip(idler, bulunan) if n > 0}
        self._ref = _Referans(dict(adetler), gram)
        return Sonuc("tamamlandi", adetler,
                     {u: int(n - a) for u, n, a in zip(idler, bulunan, alt) if n > a}, eksik - kayma)

    def _referanstan(self, gram: float, g: np.ndarray, alt: np.ndarray, idler: list[int]) -> np.ndarray | None:
        if self._ref is None:
            return None
        ref = np.array([self._ref.adetler.get(u, 0) for u in idler])
        fark = gram - self._ref.gram
        # Ne görünen ne de son sayımda olan bir ürün burada varsayılmaz.
        adaylar = _izgara(alt, np.where((alt > 0) | (ref > 0), np.maximum(ref, alt) + EK_PARCA_SINIRI, 0))
        uzaklik = np.abs(adaylar - ref).sum(axis=1)
        uyan = (np.abs((adaylar - ref) @ g - fark) <= _degisim_toleransi(fark)) & (uzaklik <= EK_PARCA_SINIRI)
        return _tek_en_iyi(adaylar[uyan], uzaklik[uyan])

    @staticmethod
    def _en_az_ek(eksik: float, g: np.ndarray, alt: np.ndarray, tolerans: float) -> np.ndarray | None:
        for yalniz_gorunen in (True, False):
            ust = alt + np.where((alt > 0) | (not yalniz_gorunen), EK_PARCA_SINIRI, 0)
            adaylar = _izgara(alt, ust)
            ek = (adaylar - alt).sum(axis=1)
            uyan = (np.abs((adaylar - alt) @ g - eksik) <= tolerans) & (ek <= EK_PARCA_SINIRI)
            if uyan.any():
                return _tek_en_iyi(adaylar[uyan], ek[uyan])   # belirsizse diğer ürünlerle zorlanmaz
        return None


def _izgara(alt: np.ndarray, ust: np.ndarray) -> np.ndarray:
    eksenler = np.meshgrid(*[np.arange(a, u + 1) for a, u in zip(alt, ust)], indexing="ij")
    return np.stack([e.ravel() for e in eksenler], axis=1)


def _tek_en_iyi(adaylar: np.ndarray, puan: np.ndarray) -> np.ndarray | None:
    if not len(adaylar):
        return None
    en_iyi = adaylar[puan == puan.min()]
    return en_iyi[0] if len(en_iyi) == 1 else None
