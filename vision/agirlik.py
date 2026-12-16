"""
Ağırlık sensörü ile görüntü doğrulama (çapraz denetim).

Kamera tarafından tespit edilen parçaların tahmini toplam ağırlığını, USB tartıdan
(ESP32/HX711) gelen net ağırlıkla karşılaştırır. ESP32 koduna ve kalibrasyonuna dokunmaz.

Kurallar:
- Sensör bağlantısı yoksa veya ölçüm geçersizse görüntü servisini engellemez.
- Yetersiz ağırlık verisinden kesin ürün türü tahmin etmez.
- Belirsiz / bilinmeyen kamera nesnesi varken kesin onay üretmez.
- Kamera ağırlığı ile ölçülen ağırlık uyuşmazsa (ör. civatanın altında gizli ikinci parça)
  açık Türkçe uyarı üretir.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import tanima

VARSAYILAN_MUTLAK_TOLERANS_G = float(os.environ.get("VISION_AGIRLIK_TOL_G", "2.5"))
VARSAYILAN_ORANSAL_TOLERANS = float(os.environ.get("VISION_AGIRLIK_TOL_ORAN", "0.08"))


def birim_agirliklari_yukle() -> dict[str, float]:
    """
    Ortam değişkeninden (`VISION_BIRIM_AGIRLIK`, örn. '{"1": 10.0, "2": 20.0, "civata": 10.0}')
    ürün birim ağırlıklarını (gram) okur. Tanımsızsa boş sözlük döner.
    """
    ham = os.environ.get("VISION_BIRIM_AGIRLIK", "").strip()
    if not ham:
        return {}
    try:
        veri = json.loads(ham)
    except ValueError:
        return {}
    if not isinstance(veri, dict):
        return {}
    sonuc: dict[str, float] = {}
    for k, v in veri.items():
        try:
            g = float(v)
        except (TypeError, ValueError):
            continue
        if g > 0:
            sonuc[str(k).strip().lower()] = g
    return sonuc


def _birim_bul(urun_id: int, urun_adi: str | None, birim_agirliklar: dict[int | str, float]) -> float | None:
    if urun_id in birim_agirliklar and float(birim_agirliklar[urun_id]) > 0:
        return float(birim_agirliklar[urun_id])
    if str(urun_id) in birim_agirliklar and float(birim_agirliklar[str(urun_id)]) > 0:
        return float(birim_agirliklar[str(urun_id)])
    if urun_adi:
        ad_kucuk = urun_adi.strip().lower()
        for k, v in birim_agirliklar.items():
            if str(k).strip().lower() == ad_kucuk and float(v) > 0:
                return float(v)
    return None


@dataclass
class AgirlikDogrulama:
    durum: str                 # uyumlu | fazla_agirlik | eksik_agirlik | bilinmeyen_var | donanim_yok | olcum_gecersiz | birim_agirlik_eksik
    uyumlu: bool
    tahmini_gram: float | None
    olculen_gram: float | None
    fark_gram: float | None
    tolerans_gram: float
    uyarilar: list[str] = field(default_factory=list)

    def sozluk(self) -> dict:
        return {
            "durum": self.durum,
            "uyumlu": self.uyumlu,
            "tahminiGram": None if self.tahmini_gram is None else round(self.tahmini_gram, 2),
            "olculenGram": None if self.olculen_gram is None else round(self.olculen_gram, 2),
            "farkGram": None if self.fark_gram is None else round(self.fark_gram, 2),
            "toleransGram": round(self.tolerans_gram, 2),
            "uyarilar": list(self.uyarilar),
        }


def dogrula(
    tespitler: list[tanima.Tespit],
    *,
    olculen_gram: float | None,
    olcum_gecerli: bool,
    donanim_bagli: bool = True,
    birim_agirliklar: dict[int | str, float] | None = None,
    mutlak_tolerans_g: float = VARSAYILAN_MUTLAK_TOLERANS_G,
    oransal_tolerans: float = VARSAYILAN_ORANSAL_TOLERANS,
    min_guven: float = 0.5,
) -> AgirlikDogrulama:
    """
    Kamera tespitleri ile tartı ölçümünü çapraz doğrular.

    Ağırlık tek başına ürün türü tahmini için KULLANILMAZ; yalnızca kameranın gördüğü
    parçaların toplam beklenen ağırlığı ile tartıdaki net ağırlığın tutarlılığını denetler.
    """
    mutlak = max(0.1, float(mutlak_tolerans_g))
    oransal = max(0.0, float(oransal_tolerans))

    if not donanim_bagli and olculen_gram is None:
        return AgirlikDogrulama(
            durum="donanim_yok", uyumlu=False, tahmini_gram=None,
            olculen_gram=None, fark_gram=None, tolerans_gram=mutlak,
            uyarilar=["Ağırlık sensörü bağlı değil; görüntü işleme bağımsız çalışmaya devam ediyor."],
        )

    if not olcum_gecerli or olculen_gram is None:
        return AgirlikDogrulama(
            durum="olcum_gecersiz", uyumlu=False, tahmini_gram=None,
            olculen_gram=olculen_gram, fark_gram=None, tolerans_gram=mutlak,
            uyarilar=["Ağırlık sensörü ölçümü henüz kararlı/geçerli değil."],
        )

    agirlik_harita: dict[int | str, float] = (
        dict(birim_agirliklar) if birim_agirliklar is not None else birim_agirliklari_yukle()
    )

    taninan = [t for t in tespitler if t.urun_id is not None and t.guven >= min_guven]
    bilinmeyen = [t for t in tespitler if t.urun_id is None or t.guven < min_guven]

    tahmini = 0.0
    eksik_birim: list[str] = []
    for t in taninan:
        birim = _birim_bul(int(t.urun_id), t.urun_adi, agirlik_harita)
        if birim is None:
            ad = t.urun_adi or str(t.urun_id)
            if ad not in eksik_birim:
                eksik_birim.append(ad)
        else:
            tahmini += birim

    tolerans = max(mutlak, tahmini * oransal)
    fark = float(olculen_gram) - tahmini

    if eksik_birim:
        return AgirlikDogrulama(
            durum="birim_agirlik_eksik", uyumlu=False, tahmini_gram=None,
            olculen_gram=float(olculen_gram), fark_gram=None, tolerans_gram=tolerans,
            uyarilar=[f"Birim ağırlık tanımlı değil: {', '.join(eksik_birim)}. Ağırlık çapraz doğrulaması yapılamadı."],
        )

    uyarilar = tanima.sahne_uyarilari(tespitler)

    if fark > tolerans:
        uyarilar.append(
            f"Ölçülen ağırlık ({olculen_gram:.1f} g), kamerada görülen parçaların beklenen "
            f"ağırlığından ({tahmini:.1f} g) belirgin şekilde fazla (+{fark:.1f} g)."
        )
        uyarilar.append("Görülemeyen ek veya üst üste kalmış nesne bulunuyor olabilir. Lütfen ürünleri ayırarak tekrar deneyiniz.")
        return AgirlikDogrulama(
            durum="fazla_agirlik", uyumlu=False, tahmini_gram=tahmini,
            olculen_gram=float(olculen_gram), fark_gram=fark, tolerans_gram=tolerans,
            uyarilar=uyarilar,
        )

    if fark < -tolerans:
        uyarilar.append(
            f"Ölçülen ağırlık ({olculen_gram:.1f} g), kamerada görülen parçaların beklenen "
            f"ağırlığından ({tahmini:.1f} g) belirgin şekilde düşük ({fark:.1f} g)."
        )
        uyarilar.append("Yanlış ürün sınıflandırması, fazla sayım veya tartı darası hatası olabilir.")
        return AgirlikDogrulama(
            durum="eksik_agirlik", uyumlu=False, tahmini_gram=tahmini,
            olculen_gram=float(olculen_gram), fark_gram=fark, tolerans_gram=tolerans,
            uyarilar=uyarilar,
        )

    if bilinmeyen:
        uyarilar.append("Kamerada tanınamayan nesne bulunduğu için ağırlık uyumu kesin doğrulama sayılmaz.")
        return AgirlikDogrulama(
            durum="bilinmeyen_var", uyumlu=False, tahmini_gram=tahmini,
            olculen_gram=float(olculen_gram), fark_gram=fark, tolerans_gram=tolerans,
            uyarilar=uyarilar,
        )

    return AgirlikDogrulama(
        durum="uyumlu", uyumlu=True, tahmini_gram=tahmini,
        olculen_gram=float(olculen_gram), fark_gram=fark, tolerans_gram=tolerans,
        uyarilar=[],
    )
