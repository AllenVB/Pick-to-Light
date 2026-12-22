"""
Pick-to-Light görüntü işleme servisi.

Kamerayı okur, ürünleri tanır ve sonucu HTTP ile sunar. Backend teyit anında GET /tani çağırır:
tespit edilen ürüne göre baskül düşüşü adede çevrilir (civata 10 g, somun 20 g → 100 g = 10 civata
ya da 5 somun).

Çalıştırma:   uvicorn app:app --port 5100        (vision klasöründe)
Ortam:        VISION_KAYNAK=kamera:0 | sim | tarayici   (varsayılan: kamera, açılamazsa sanal sahne)
              Çalışırken POST /kaynak ile değiştirilebilir. "tarayici": kareleri tarayıcı POST /kare ile gönderir.
              VISION_MIN_GUVEN=0.5               VISION_PROFIL=profiller.json
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter, deque
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

import agirlik
import birlesik
import donanim
import kaynak as kaynak_modulu
import renkli
import sam_etiketleyici
import takip
import tanima
import yolo_hibrit

MIN_GUVEN = float(os.environ.get("VISION_MIN_GUVEN", "0.5"))
PROFIL_DOSYASI = Path(os.environ.get("VISION_PROFIL", Path(__file__).with_name("profiller.json")))
KAYIT_DIZINI = Path(os.environ.get("VISION_KAYIT_DIZINI", Path(__file__).with_name("kayitlar")))
# Zemin kalibrasyonu ve sayım alanları burada saklanır: servis yeniden başlayınca kaybolmaz.
KALIBRASYON_DIZINI = Path(os.environ.get("VISION_KALIBRASYON_DIZINI", PROFIL_DOSYASI.with_name("kalibrasyon")))
PENCERE_SN = 3.0   # baskın ürün son bu kadar saniyenin analizlerinden oylanır

depo = tanima.ProfilDeposu(PROFIL_DOSYASI)
hibrit = yolo_hibrit.HibritTanima()
takipci = takip.NesneTakipci()
# "Fotoğraf çek" ile çekilen son fotoğraflar (kaydet bunlara id ile başvurur; en eskisi düşer).
fotograflar: dict[str, dict] = {}
FOTOGRAF_SAKLAMA = 12
fotograf_kilidi = threading.Lock()
kayit_kilidi = threading.Lock()
durum_kilidi = threading.RLock()
log = logging.getLogger(__name__)
durum: dict = {"kaynak": None, "analizler": deque(maxlen=12), "calisiyor": True, "kaynaklar": {},
               "kalite": [], "netlik_dusuk": False, "zeminler": {}, "alanlar": {},
               # Son karelerde kalibrasyon referansı sahneye uydu mu (kamera/kaplar oynadıysa False).
               "zemin_uyum": deque(maxlen=8),
               # Kamera değiştirildiğinde eski zemin kalibrasyonunun geçersiz olduğunu bildirir.
               "kalibrasyon_uyarisi": None}


def _aktif_kaynak():
    with durum_kilidi:
        return durum["kaynak"]


def _aktif_zemin(kaynak_adi: str | None = None) -> np.ndarray | None:
    with durum_kilidi:
        if kaynak_adi is None:
            kaynak = durum["kaynak"]
            kaynak_adi = kaynak.ad if kaynak is not None else None
        if not kaynak_adi:
            return None
        zemin = durum["zeminler"].get(kaynak_adi)
        return None if zemin is None else zemin.copy()


def _aktif_alanlar(kaynak_adi: str | None) -> list[dict]:
    with durum_kilidi:
        return [dict(a) for a in durum["alanlar"].get(kaynak_adi or "", [])]


def _tani(kare: np.ndarray, kaynak_adi: str | None) -> list[tanima.Tespit]:
    """Kaynağın zemin kalibrasyonu ve sayım alanlarıyla tanıma (alan dışı yok sayılır)."""
    zemin, _ = tanima.zemin_uyarla(kare, _aktif_zemin(kaynak_adi))
    hazir = tanima.alan_disini_sil(kare, _aktif_alanlar(kaynak_adi), zemin)
    return hibrit.tani(hazir, depo, min_guven=MIN_GUVEN, zemin_bgr=zemin)


def _dosya_adi(kaynak_adi: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", kaynak_adi)


def _alan_dosyasi() -> Path:
    return KALIBRASYON_DIZINI / "alanlar.json"


def _kamera_tercih_dosyasi() -> Path:
    return KALIBRASYON_DIZINI / "kamera.json"


def _kamera_tercihi_kaydet(kaynak_adi: str, cihaz_adi: str | None = None) -> None:
    """Seçilen kamerayı (kamera:N ve cihaz adı) diske kaydeder; servis yeniden başlayınca hatırlanır."""
    if not kaynak_adi.startswith("kamera:"):
        return
    try:
        KALIBRASYON_DIZINI.mkdir(parents=True, exist_ok=True)
        veri: dict[str, str] = {"kaynak": kaynak_adi}
        if cihaz_adi and cihaz_adi.strip():
            veri["cihazAdi"] = cihaz_adi.strip()
        _kamera_tercih_dosyasi().write_text(
            json.dumps(veri, ensure_ascii=False), encoding="utf-8",
        )
    except OSError:
        log.exception("Kamera tercihi diske yazılamadı.")


def _kamera_tercihi_oku() -> tuple[str | None, str | None]:
    try:
        if not _kamera_tercih_dosyasi().is_file():
            return None, None
        veri = json.loads(_kamera_tercih_dosyasi().read_text(encoding="utf-8"))
        kaynak_adi = str(veri.get("kaynak", "")).strip().lower()
        cihaz_adi = str(veri.get("cihazAdi", "")).strip() or None
        if not kaynak_adi.startswith("kamera:"):
            return None, cihaz_adi
        # Eski sürümden kalma cihaz adı olmayan kamera:0 tercihini yoksay (harici/Camo tercih edilsin).
        if kaynak_adi == "kamera:0" and cihaz_adi is None:
            return None, None
        return kaynak_adi, cihaz_adi
    except (OSError, ValueError):
        return None, None


def _kalibrasyonu_kaydet(kaynak_adi: str) -> None:
    """Kaynağın zemin karesini ve tüm sayım alanlarını diske yazar (hata servisi durdurmaz)."""
    try:
        KALIBRASYON_DIZINI.mkdir(parents=True, exist_ok=True)
        with durum_kilidi:
            zemin = durum["zeminler"].get(kaynak_adi)
            alanlar = {k: list(v) for k, v in durum["alanlar"].items()}
        dosya = KALIBRASYON_DIZINI / f"zemin_{_dosya_adi(kaynak_adi)}.png"
        if zemin is not None:
            cv2.imwrite(str(dosya), zemin)
        else:
            dosya.unlink(missing_ok=True)
        _alan_dosyasi().write_text(json.dumps(alanlar, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        log.exception("Kalibrasyon diske yazılamadı.")


def _yolo_ayar_dosyasi() -> Path:
    return KALIBRASYON_DIZINI / "yolo_ayar.json"


def _yolo_ayar_kaydet() -> None:
    try:
        KALIBRASYON_DIZINI.mkdir(parents=True, exist_ok=True)
        _yolo_ayar_dosyasi().write_text(
            json.dumps({
                "guvenEsik": hibrit.guven_esik,
                "modelYolu": None if hibrit.model_yolu is None else str(hibrit.model_yolu),
            }, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        log.exception("YOLO ayarları diske yazılamadı.")


VARSAYILAN_PORTATIF_MODEL = Path(__file__).parent / "yolo" / "modeller" / "best.onnx"


def _yolo_ayar_yukle(gercek_kamera: bool = False) -> None:
    ayar_yuklendi = False
    try:
        if _yolo_ayar_dosyasi().is_file():
            veri = json.loads(_yolo_ayar_dosyasi().read_text(encoding="utf-8"))
            if isinstance(veri, dict):
                if "guvenEsik" in veri and veri["guvenEsik"] is not None:
                    hibrit.guven_esigi_ayarla(float(veri["guvenEsik"]))
                yol = veri.get("modelYolu")
                if yol and not hibrit.yolo_aktif:
                    aday = Path(str(yol))
                    if not aday.is_file():
                        aday = Path(__file__).parent / str(yol)
                    if aday.is_file():
                        hibrit.yeniden_yukle(str(aday))
                        ayar_yuklendi = True
    except (OSError, ValueError):
        log.warning("YOLO ayarları okunamadı; varsayılan değerler kullanılıyor.")
    if gercek_kamera and not hibrit.yolo_aktif and not ayar_yuklendi and VARSAYILAN_PORTATIF_MODEL.is_file():
        hibrit.yeniden_yukle(str(VARSAYILAN_PORTATIF_MODEL))


def _kalibrasyonu_yukle() -> None:
    try:
        alanlar = json.loads(_alan_dosyasi().read_text(encoding="utf-8")) if _alan_dosyasi().exists() else {}
    except (OSError, ValueError):
        log.exception("Sayım alanları okunamadı; alansız devam ediliyor.")
        alanlar = {}
    with durum_kilidi:
        durum["alanlar"] = {k: [a for a in v if tanima.alan_gecerli_mi(a)] for k, v in alanlar.items()
                            if isinstance(v, list)}
        durum["zeminler"] = {}
    if KALIBRASYON_DIZINI.exists():
        for dosya in KALIBRASYON_DIZINI.glob("zemin_*.png"):
            kare = cv2.imread(str(dosya), cv2.IMREAD_COLOR)
            ad = dosya.stem[len("zemin_"):]
            # Dosya adı güvenli biçimdedir; bilinen kaynak adlarına (sim, tarayici, kamera:N) geri çevrilir.
            ad = re.sub(r"^kamera_(\d+)$", r"kamera:\1", ad)
            if kare is not None:
                with durum_kilidi:
                    durum["zeminler"][ad] = kare


def _kaynagi_al(tip: str, cihaz_adi: str | None = None):
    """Kaynakları bir kez oluşturup saklar: sim ve tarayıcı her zaman hazırdır, kamera ilk seçildiğinde açılır."""
    with durum_kilidi:
        mevcut = durum["kaynaklar"].get(tip)
        if mevcut is not None:
            return mevcut

    if tip.startswith("kamera:"):
        try:
            indeks = kaynak_modulu.kamera_indeksi_coz(tip)
        except ValueError as hata:
            raise HTTPException(422, str(hata))
        cozulen_ad = (cihaz_adi or "").strip() or None
        if cozulen_ad is None:
            dshow = kaynak_modulu._windows_dshow_kameralari()
            if 0 <= indeks < len(dshow):
                cozulen_ad = dshow[indeks]
        kanonik = f"kamera:{indeks}"
        with durum_kilidi:
            mevcut = durum["kaynaklar"].get(kanonik)
            if mevcut is not None:
                return mevcut
        kamera = kaynak_modulu.KameraKaynak(indeks, cihaz_adi=cozulen_ad)
        if not kamera.acik:
            kamera.kapat()
            raise HTTPException(409, "Sunucu kamerası açılamadı (Windows gizlilik izni ya da başka bir uygulama).")
        with durum_kilidi:
            mevcut = durum["kaynaklar"].get(kanonik)
            if mevcut is not None:
                kamera.kapat()
                return mevcut
            durum["kaynaklar"][kanonik] = kamera
            return kamera
    elif tip == "sim":
        yeni = kaynak_modulu.SimKaynak()
    elif tip == "tarayici":
        yeni = kaynak_modulu.PushKaynak()
    else:
        raise HTTPException(422, "Bilinmeyen kaynak. Seçenekler: sim, tarayici, kamera:0")

    with durum_kilidi:
        return durum["kaynaklar"].setdefault(tip, yeni)


def _analiz_dongusu():
    """Son kareyi sürekli analiz eder; tek karedeki titreme (el, gölge) oylamayla yumuşar."""
    sayac = 0
    while True:
        with durum_kilidi:
            if not durum["calisiyor"]:
                break
            kaynak = durum["kaynak"]
            zemin = durum["zeminler"].get(kaynak.ad) if kaynak else None
            zemin = None if zemin is None else zemin.copy()
            alanlar = [dict(a) for a in durum["alanlar"].get(kaynak.ad, [])] if kaynak else []
        try:
            kare = kaynak.son_kare() if kaynak else None
            if kare is not None:
                kalibreli = zemin is not None
                zemin, uyumlu = tanima.zemin_uyarla(kare, zemin)
                kare = tanima.alan_disini_sil(kare, alanlar, zemin)
                t_ham = hibrit.tani(kare, depo, min_guven=MIN_GUVEN, zemin_bgr=zemin)
                zaman = time.time()
                sayac += 1
                kalite = netlik = None
                if sayac % 5 == 1:   # kalite denetimi her karede gerekmez; mevcut tespit kutuları yeniden kullanılır
                    kalite = tanima.goruntu_kalitesi(kare, t_ham)
                    netlik = tanima.kare_netligi(kare, t_ham)
                with durum_kilidi:
                    if durum["kaynak"] is kaynak:
                        t = takipci.guncelle(t_ham, min_guven=MIN_GUVEN, zaman=zaman)
                        durum["analizler"].append({"zaman": zaman, "tespitler": t})
                        if kalibreli:
                            durum["zemin_uyum"].append(uyumlu)
                        if kalite is not None:
                            durum["kalite"] = kalite
                            durum["netlik_dusuk"] = netlik is not None and netlik < tanima.OGRETME_MIN_NETLIK
        except Exception:   # tek bir karedeki hata canlı analizi durdurmamalı
            log.exception("Kare analizi başarısız; döngü sürüyor.")
        time.sleep(0.2)


@asynccontextmanager
async def omur(_: FastAPI):
    istek_kaynak = os.environ.get("VISION_KAYNAK")
    tercih_ad: str | None = None
    if not (istek_kaynak or "").strip():
        istek_kaynak, tercih_ad = _kamera_tercihi_oku()
    ilk = kaynak_modulu.kaynak_sec(istek_kaynak, cihaz_adi=tercih_ad)
    _kalibrasyonu_yukle()
    _yolo_ayar_yukle(gercek_kamera=(ilk.ad != "sim"))
    with durum_kilidi:
        durum["calisiyor"] = True
        durum["kalibrasyon_uyarisi"] = None
        durum["kaynaklar"][ilk.ad] = ilk
        # Tarayıcı ve sanal kaynak her zaman hazır tutulur: arayüzden anında geçiş yapılabilsin.
        durum["kaynaklar"].setdefault("tarayici", kaynak_modulu.PushKaynak())
        durum["kaynaklar"].setdefault("sim", kaynak_modulu.SimKaynak())
        durum["kaynak"] = ilk
    threading.Thread(target=_analiz_dongusu, daemon=True).start()
    yield
    with durum_kilidi:
        durum["calisiyor"] = False
        kapatilacaklar = list(durum["kaynaklar"].values())
    for k in kapatilacaklar:
        k.kapat()
    donanim.baglanti.kes()


app = FastAPI(title="Pick-to-Light Görüntü Tanıma", lifespan=omur)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(donanim.router)   # USB tartı köprüsü (/donanim)


def _kare() -> np.ndarray:
    kaynak = _aktif_kaynak()
    kare = kaynak.son_kare() if kaynak is not None else None
    if kare is None:
        raise HTTPException(503, "Kameradan görüntü alınamıyor.")
    return kare


def _yanit(tespitler: list[tanima.Tespit], oylanan: dict | None, kaynak_adi: str | None = None) -> dict:
    if kaynak_adi is None:
        kaynak = _aktif_kaynak()
        kaynak_adi = kaynak.ad if kaynak is not None else ""
    return {
        "kaynak": kaynak_adi,
        "zaman": time.time(),
        "tespitler": [t.sozluk() for t in tespitler],
        "baskin": oylanan,
        "toplamAdet": oylanan["adet"] if oylanan else 0,
        "uyarilar": tanima.sahne_uyarilari(tespitler),
    }


# ───────────────────────────── Durum ─────────────────────────────

@app.get("/saglik")
def saglik():
    with durum_kilidi:
        kaynak = durum["kaynak"]
        kaynak_adlari = sorted(durum["kaynaklar"])
        kalite = list(durum["kalite"])
        netlik_dusuk = durum["netlik_dusuk"]
        zemin_kalibreli = kaynak.ad in durum["zeminler"]
        alan_sayisi = len(durum["alanlar"].get(kaynak.ad, []))
        uyum = list(durum["zemin_uyum"])
        kalibrasyon_uyarisi = durum["kalibrasyon_uyarisi"]
    kare = kaynak.son_kare()
    kamera_sorunu = kaynak.sorun
    if kamera_sorunu is None and kare is not None and kaynak_modulu.kare_gecersiz_siyah_mi(kare):
        kamera_sorunu = "siyah_kare"
    kamera_hazir = bool(kare is not None and kamera_sorunu is None)
    return {
        "durum": "hazir", "kaynak": kaynak.ad, "sanal": kaynak.ad == "sim",
        "kameraAdi": getattr(kaynak, "cihaz_adi", None),
        "kareVar": kare is not None, "kameraHazir": kamera_hazir,
        "profilSayisi": len(depo.liste()),
        "kaynaklar": kaynak_adlari,
        # "donuk", "kopuk", "siyah_kare" veya "bekliyor": canlı görüntü geçerli değil.
        "kameraSorunu": kamera_sorunu,
        # Kurulum uyarıları: karanlik, patlak, duzensiz_isik, bulanik (boş = görüntü sağlıklı).
        "goruntuUyarilari": kalite,
        "zeminKalibreli": zemin_kalibreli,
        # Yalnızca bu alanların (ör. kapların içi) içindeki nesneler sayılır; 0 ise kare tamamen.
        "sayimAlanlari": alan_sayisi,
        # Kalibrasyondan sonra kamera ya da kaplar yer değiştirmiş: referans kullanılmıyor, yeniden kalibre edilmeli.
        "zeminUyumsuz": zemin_kalibreli and len(uyum) >= 4 and uyum.count(False) * 2 > len(uyum),
        # Kamera değiştirildiğinde önceki zemin kalibrasyonunun geçersiz olduğunu bildirir.
        "kalibrasyonUyarisi": kalibrasyon_uyarisi,
        # True ise öğretme reddedilir (görüntü öğretmek için yeterince net değil).
        "netlikDusuk": netlik_dusuk,
        # Hibrit tanıma arka ucu (OpenCV veya yüklü YOLO-seg modeli).
        "hibrit": hibrit.durum(),
    }


@app.post("/kalibrasyon/zemin")
def zemin_kalibre(zorla: bool = False):
    """Aktif kameranın mevcut boş zemin karesini referans olarak kaydeder (geriye uyumlu, opsiyonel)."""
    kaynak = _aktif_kaynak()
    kare = kaynak.son_kare() if kaynak is not None else None
    if kare is None:
        raise HTTPException(503, "Kameradan görüntü alınamıyor.")
    # Zeminde nesne varken kalibre edilirse o nesneler "zemin" sayılıp bir daha görülmez.
    # `zorla`: sahnede sabit duran boş kaplar nesne sanılabilir; kullanıcı onayıyla zemine dahil edilir.
    bulunan = 0 if zorla else len(tanima.nesneleri_bul(tanima.alan_disini_sil(kare, _aktif_alanlar(kaynak.ad))))
    if bulunan:
        raise HTTPException(422, f"Zemin boş değil ({bulunan} nesne görünüyor). Parçaları kaldırıp tekrar deneyin.")
    with durum_kilidi:
        durum["zeminler"][kaynak.ad] = kare.copy()
        durum["analizler"].clear()
        durum["zemin_uyum"].clear()
        durum["kalibrasyon_uyarisi"] = None
        takipci.sifirla()
    _kalibrasyonu_kaydet(kaynak.ad)
    return {"kalibreli": True, "kaynak": kaynak.ad, "genislik": int(kare.shape[1]), "yukseklik": int(kare.shape[0])}


@app.delete("/kalibrasyon/zemin")
def zemin_kalibrasyon_sil():
    """Aktif kaynağın referans boş zemin kalibrasyonunu temizler (otomatik ışık haritasına döner)."""
    with durum_kilidi:
        kaynak = durum["kaynak"]
        if kaynak is not None:
            durum["zeminler"].pop(kaynak.ad, None)
            durum["analizler"].clear()
            durum["zemin_uyum"].clear()
            takipci.sifirla()
        kaynak_adi = kaynak.ad if kaynak is not None else ""
    if kaynak_adi:
        _kalibrasyonu_kaydet(kaynak_adi)
    return {"kalibreli": False, "kaynak": kaynak_adi}


# ───────────────────────────── Sayım alanları ─────────────────────────────

class SayimAlani(BaseModel):
    ad: str = ""
    x: float
    y: float
    g: float
    h: float


class AlanIstek(BaseModel):
    alanlar: list[SayimAlani]


@app.get("/alanlar")
def alanlari_getir():
    kaynak = _aktif_kaynak()
    ad = kaynak.ad if kaynak is not None else ""
    return {"kaynak": ad, "alanlar": _aktif_alanlar(ad)}


@app.put("/alanlar")
def alanlari_kaydet(istek: AlanIstek):
    """Aktif kaynağın sayım alanlarını değiştirir (boş liste: kare tamamen sayılır)."""
    if len(istek.alanlar) > tanima.AZAMI_ALAN:
        raise HTTPException(422, f"En fazla {tanima.AZAMI_ALAN} sayım alanı tanımlanabilir.")
    alanlar = []
    for i, a in enumerate(istek.alanlar, start=1):
        sozluk = {"ad": a.ad.strip()[:40] or f"Alan {i}", "x": round(a.x, 4), "y": round(a.y, 4),
                  "g": round(a.g, 4), "h": round(a.h, 4)}
        if not tanima.alan_gecerli_mi(sozluk):
            raise HTTPException(422, f"{sozluk['ad']} geçersiz: alan karenin içinde ve yeterince büyük olmalı.")
        alanlar.append(sozluk)
    kaynak = _aktif_kaynak()
    if kaynak is None:
        raise HTTPException(503, "Aktif görüntü kaynağı yok.")
    with durum_kilidi:
        if alanlar:
            durum["alanlar"][kaynak.ad] = alanlar
        else:
            durum["alanlar"].pop(kaynak.ad, None)
        durum["analizler"].clear()
        takipci.sifirla()
    _kalibrasyonu_kaydet(kaynak.ad)
    return {"kaynak": kaynak.ad, "alanlar": alanlar}


# ───────────────────────────── Kaynak seçimi ─────────────────────────────

class KaynakIstek(BaseModel):
    tip: str
    cihazAdi: str | None = None


@app.get("/kameralar")
def kameralari_getir():
    """Bilgisayara bağlı kullanılabilir dahili ve harici USB kameraları cihaz adlarıyla listeler."""
    with durum_kilidi:
        aktif = durum["kaynak"]
        aktif_ad = aktif.ad if aktif is not None else ""
        acik_indeksler: dict[int, str] = {}
        for k_ad, k_nesne in durum["kaynaklar"].items():
            if k_ad.startswith("kamera:") and getattr(k_nesne, "acik", False):
                try:
                    acik_indeksler[kaynak_modulu.kamera_indeksi_coz(k_ad)] = getattr(k_nesne, "arka_uc", "dshow")
                except ValueError:
                    pass
    liste = kaynak_modulu.kameralari_listele(acik_indeksler=acik_indeksler)
    return {"aktif": aktif_ad, "aktifAd": getattr(aktif, "cihaz_adi", None), "kameralar": liste}


@app.post("/kaynak")
def kaynak_sec(istek: KaynakIstek):
    """Aktif görüntü kaynağını değiştirir: sim (sanal sahne), tarayici (tarayıcı kamerası), kamera:N (sunucu kamerası)."""
    hedef_tip = istek.tip.strip().lower()
    hedef_cihaz = (istek.cihazAdi or "").strip() or None
    if hedef_cihaz and hedef_tip.startswith("kamera:"):
        cozulen = kaynak_modulu.cihaz_adina_gore_indeks(hedef_cihaz)
        if cozulen is not None:
            hedef_tip = f"kamera:{cozulen}"
    with durum_kilidi:
        onceki = durum["kaynak"]
        onceki_ad = onceki.ad if onceki is not None else None
        onceki_cihaz = getattr(onceki, "cihaz_adi", None)
        eski_kalibreli = bool(onceki_ad and onceki_ad in durum["zeminler"])

    # Başka bir fiziksel kameraya geçiliyorsa önce eski kamerayı güvenli şekilde kapat (sürücü kilidini bırak).
    kapatilacak = None
    if onceki is not None and onceki.ad.startswith("kamera:") and onceki.ad != hedef_tip:
        with durum_kilidi:
            kapatilacak = durum["kaynaklar"].pop(onceki.ad, None)
        if kapatilacak is not None:
            kapatilacak.kapat()

    try:
        yeni = _kaynagi_al(hedef_tip, cihaz_adi=hedef_cihaz)
    except HTTPException:
        # Yeni kamera açılamadıysa eski kamera kapatıldıysa tekrar açmaya çalış (kesinti önleme).
        if kapatilacak is not None and onceki_ad:
            try:
                eski_geri = _kaynagi_al(onceki_ad, cihaz_adi=onceki_cihaz)
                with durum_kilidi:
                    durum["kaynak"] = eski_geri
            except HTTPException:
                pass
        raise

    degisti = onceki_ad is not None and onceki_ad != yeni.ad
    with durum_kilidi:
        durum["kaynak"] = yeni
        durum["analizler"].clear()
        durum["zemin_uyum"].clear()
        durum["kalite"] = []
        durum["netlik_dusuk"] = False
        takipci.sifirla()
        yeni_kalibreli = yeni.ad in durum["zeminler"]
        if degisti and (eski_kalibreli or yeni.ad.startswith("kamera:")):
            durum["kalibrasyon_uyarisi"] = (
                "Kamera değiştirildi: önceki zemin kalibrasyonu bu kamera için geçersizdir. "
                "Lütfen yeni kamera ile boş zeminde yeniden kalibre edin."
            )
            if not yeni_kalibreli:
                durum["zeminler"].pop(yeni.ad, None)
        kaynak_adlari = sorted(durum["kaynaklar"])

    if yeni.ad.startswith("kamera:"):
        _kamera_tercihi_kaydet(yeni.ad, getattr(yeni, "cihaz_adi", None))

    return {
        "kaynak": yeni.ad,
        "kameraAdi": getattr(yeni, "cihaz_adi", None),
        "kaynaklar": kaynak_adlari,
        "kalibrasyonGecersiz": bool(degisti and (eski_kalibreli or yeni.ad.startswith("kamera:"))),
    }


@app.post("/kare")
async def kare_al(request: Request):
    """
    Tarayıcı kamerasının karesi (ham JPEG gövdesi). Aktif kaynak başka olsa da kare saklanır:
    kullanıcı tarayıcı kaynağına geçtiğinde ilk kare hazır olur.
    """
    govde = await request.body()
    with durum_kilidi:
        tarayici = durum["kaynaklar"].get("tarayici")
    if not govde or tarayici is None or not tarayici.kare_ver(govde):
        raise HTTPException(422, "Kare çözülemedi (JPEG bekleniyor).")
    return {"ok": True}


# ───────────────────────────── Görüntü ─────────────────────────────

@app.get("/kare.jpg")
def kare_jpg():
    _, jpg = cv2.imencode(".jpg", _kare(), [cv2.IMWRITE_JPEG_QUALITY, 85])
    return Response(jpg.tobytes(), media_type="image/jpeg")


@app.get("/onizleme")
def onizleme():
    """MJPEG akışı: nesne kutuları ve tanınan ürün adlarıyla canlı görüntü."""
    def uret():
        while True:
            with durum_kilidi:
                if not durum["calisiyor"]:
                    break
                kaynak = durum["kaynak"]
                son = list(durum["analizler"][-1]["tespitler"]) if durum["analizler"] else []
            kare = kaynak.son_kare() if kaynak is not None else None
            if kare is not None:
                _, jpg = cv2.imencode(".jpg", tanima.etiketle(kare, son), [cv2.IMWRITE_JPEG_QUALITY, 75])
                yield b"--kare\r\nContent-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n"
            time.sleep(0.12)

    return StreamingResponse(uret(), media_type="multipart/x-mixed-replace; boundary=kare")


# ───────────────────────────── Tanıma ─────────────────────────────

@app.get("/tani")
def tani_et(kutuId: int | None = None):
    """
    Son birkaç saniyenin analizinden oylanan baskın ürün. `kutuId` şimdilik yok sayılır: tek kamera
    vardır; kutu başına kamera eşlemesi eklendiğinde buradan seçilecek.
    """
    simdi = time.time()
    with durum_kilidi:
        kaynak = durum["kaynak"]
        taze = [a for a in durum["analizler"] if simdi - a["zaman"] <= PENCERE_SN]

    if not taze:   # servis yeni açıldı ya da kamera kareleri gelmiyor: anlık analiz
        kare = _kare()
        t = _tani(kare, kaynak.ad if kaynak else None)
        return _yanit(t, tanima.baskin_urun(t, MIN_GUVEN), kaynak.ad if kaynak else None)

    son = taze[-1]["tespitler"]
    # Nesneler kamera karşısından kaldırıldıysa (son 2 kare boşsa) eski tespitler ekranda kalmasın.
    if len(taze) >= 2 and not taze[-1]["tespitler"] and not taze[-2]["tespitler"]:
        return _yanit([], None, kaynak.ad if kaynak else None)

    oylar = Counter()
    for a in taze:
        b = tanima.baskin_urun(a["tespitler"], MIN_GUVEN)
        if b:
            oylar[b["urunId"]] += 1

    son = taze[-1]["tespitler"]
    if not oylar:
        return _yanit(son, None, kaynak.ad if kaynak else None)

    kazanan, oy = oylar.most_common(1)[0]
    # Oy çoğunluğu yoksa (el kareyi kapatıyor, tespit gidip geliyor) emin olunamaz.
    if oy * 2 < len(taze):
        return _yanit(son, None, kaynak.ad if kaynak else None)

    kazanan_karelerden = [tanima.baskin_urun(a["tespitler"], MIN_GUVEN) for a in taze]
    kazanan_karelerden = [b for b in kazanan_karelerden if b and b["urunId"] == kazanan]
    ort_guven = float(np.mean([b["guven"] for b in kazanan_karelerden]))
    # Tek karedeki geçici adet sıçramasını yumuşatmak için kazanan karelerin medyan adedi alınır.
    adet_sirali = sorted(b["adet"] for b in kazanan_karelerden)
    medyan_adet = int(adet_sirali[len(adet_sirali) // 2])
    return _yanit(son, {
        "urunId": kazanan, "urunAdi": kazanan_karelerden[-1]["urunAdi"],
        "guven": round(ort_guven, 3), "adet": medyan_adet,
    }, kaynak.ad if kaynak else None)


@app.get("/dogrula/{urun_id}")
def dogrula(urun_id: int):
    """
    "Ürünü kameraya gösterin": gösterilen ürün beklenen ürün mü? Son birkaç saniyenin karelerinin
    oylamasıyla doğru / yanlış / tanınamadı / bekliyor kararı verir (tek kare el ya da titremeyle yanıltmaz).
    """
    simdi = time.time()
    with durum_kilidi:
        kaynak = durum["kaynak"]
        taze = [a["tespitler"] for a in durum["analizler"] if simdi - a["zaman"] <= 2.0]
    if not taze and kaynak is not None:
        kare = kaynak.son_kare()
        if kare is not None:
            taze = [_tani(kare, kaynak.ad)]
    karar = tanima.dogrulama_karari(taze, urun_id, depo, MIN_GUVEN)
    karar["beklenenId"] = urun_id
    karar["kaynak"] = kaynak.ad if kaynak is not None else ""
    return karar


def _kare_sayimi(tespitler: list[tanima.Tespit]) -> tuple[dict[int, int], dict[int, str], int]:
    """Bir karedeki ürün başına adet, ürün adları ve tanınamayan nesne sayısı."""
    adetler: dict[int, int] = {}
    adlar: dict[int, str] = {}
    bilinmeyen = 0
    for t in tespitler:
        if t.urun_id is None or t.guven < MIN_GUVEN:
            bilinmeyen += 1
        else:
            adetler[t.urun_id] = adetler.get(t.urun_id, 0) + 1
            adlar[t.urun_id] = t.urun_adi or str(t.urun_id)
    return adetler, adlar, bilinmeyen


birlesik_sayim = birlesik.BirlesikSayim()
birlesik_kilidi = threading.Lock()


def _tarti_birimleri(kart: dict) -> dict[int, birlesik.Birim]:
    """Kartın birim ağırlıklarını sistemdeki ürün kimliklerine bağlar (adın ilk kelimesi eşleşir)."""
    siniflar = yolo_hibrit._depo_sinif_coz(depo, hibrit.sinif_haritasi)
    urunler = [siniflar[c] for c in (0, 1) if c in siniflar] + list(renkli.urunleri_coz(depo).values())
    birimler: dict[int, birlesik.Birim] = {}
    for kimlik, ad in urunler:
        anahtar = donanim._ascii(ad).split()[0]
        for u in kart["stok"]:
            if u["birimG"] and anahtar in donanim._ascii(u["ad"]).split():
                birimler[kimlik] = birlesik.Birim(ad, float(u["birimG"]))
                break
    return birimler


def _tartiyla_tamamla(gorunen: dict[int, int], kamera_kararli: bool, sanal: bool) -> tuple[birlesik.Sonuc, bool]:
    """
    Görünen adetleri tartıyla tamamlar; ikinci değer sayımın kararlı olup olmadığıdır. Tartı bağlıyken ağırlık
    oturmadan sayım kararlı sayılmaz: el kaptayken gizli parçalar bir an yok görünüp alınmış sanılmasın.
    """
    ozet = donanim.tarti.ozet()
    kart = ozet["kart"]
    if sanal or not donanim.baglanti.bagli or kart is None or not kart["taze"]:
        return birlesik.Sonuc("tartisiz", gorunen), kamera_kararli
    if ozet["gram"] is None or not kart["kararli"]:
        return birlesik.Sonuc("tartisiz", gorunen), False
    with birlesik_kilidi:
        s = birlesik_sayim.say(gorunen, ozet["gram"], _tarti_birimleri(kart))
    # Yığında kamera sayımı kareden kareye oynayabilir; ağırlık adedi açıklıyorsa sayım yine kesindir.
    return s, kamera_kararli or s.durum in ("uyumlu", "tamamlandi")


def _gizli_uyarisi(s: birlesik.Sonuc, birim_adlari: dict[int, str]) -> list[str]:
    if s.durum == "tamamlandi":
        liste = ", ".join(f"{n} {birim_adlari.get(u, u)}" for u, n in s.gizli.items())
        return [f"Altta kalan {liste} kamerada görünmüyor; tartıdan sayıldı."]
    if s.durum == "belirsiz" and s.eksik_g > 0:
        return [f"Tartı, kamerada görünenden {s.eksik_g:.0f} g fazla: üst üste duran ürünleri ayırın."]
    return []


@app.get("/sahne")
def sahne():
    """
    Paket doğrulaması için sahnenin tamamı: ürün başına SAYILAN adet ve tanınamayan nesne sayısı.

    Tek kareye güvenilmez (el, gölge, titreşim): son birkaç saniyenin karelerinin medyanı alınır ve
    karelerin çoğu aynı sayımı veriyorsa sayım `kararli` sayılır. Kararsız sayımda backend adet hatası
    üretmez; kullanıcıya "elinizi çekin, tekrar deneyin" der.
    """
    simdi = time.time()
    with durum_kilidi:
        kaynak = durum["kaynak"]
        taze = [a for a in durum["analizler"] if simdi - a["zaman"] <= PENCERE_SN]

    if not taze:   # analiz döngüsü henüz kare üretmedi (servis yeni açıldı ya da kaynak yeni değişti)
        taze = [{"zaman": simdi, "tespitler": _tani(_kare(), kaynak.ad if kaynak else None)}]

    sayimlar = [_kare_sayimi(a["tespitler"]) for a in taze]
    urun_idleri = sorted({u for adet, _, _ in sayimlar for u in adet})
    adlar = {u: ad for _, a, _ in sayimlar for u, ad in a.items()}

    def medyan(degerler: list[int]) -> int:
        return int(sorted(degerler)[len(degerler) // 2])

    medyanlar = {u: medyan([adet.get(u, 0) for adet, _, _ in sayimlar]) for u in urun_idleri}
    medyan_bilinmeyen = medyan([b for _, _, b in sayimlar])

    # Kararlılık: karelerin en az %70'i VE son 2 karenin ikisi de medyanla birebir aynı sayımı
    # vermeli (sahne yeni değiştiğinde eski karelerin çoğunluğuyla yanlış paket onayı engellenir).
    def _medyana_uyar(adet: dict[int, int], b: int) -> bool:
        return (
            b == medyan_bilinmeyen
            and all(adet.get(u, 0) == n for u, n in medyanlar.items())
            and set(adet) <= set(medyanlar)
        )

    uyan = sum(1 for adet, _, b in sayimlar if _medyana_uyar(adet, b))
    son_iki_tutarli = len(sayimlar) >= 2 and all(_medyana_uyar(adet, b) for adet, _, b in sayimlar[-2:])
    kararli = len(sayimlar) >= 3 and uyan / len(sayimlar) >= 0.7 and son_iki_tutarli

    sonuc, kararli = _tartiyla_tamamla(
        {u: n for u, n in medyanlar.items() if n > 0}, kararli, kaynak is not None and kaynak.ad == "sim")
    if sonuc.durum == "tamamlandi":
        adlar |= {u: b.ad for u, b in _tarti_birimleri(donanim.tarti.ozet()["kart"] or {"stok": []}).items()}

    urunler = [{"urunId": u, "urunAdi": adlar.get(u, str(u)), "adet": n,
                "gizli": sonuc.gizli.get(u, 0)} for u, n in sorted(sonuc.adetler.items()) if n > 0]
    return {
        "kaynak": kaynak.ad if kaynak is not None else "",
        "urunler": urunler,
        "bilinmeyen": medyan_bilinmeyen,
        "nesneSayisi": sum(u["adet"] for u in urunler) + medyan_bilinmeyen,
        "kararli": kararli,
        "kareSayisi": len(sayimlar),
        "tartiDurumu": sonuc.durum,
        "uyarilar": tanima.sahne_uyarilari(taze[-1]["tespitler"]) + _gizli_uyarisi(sonuc, adlar),
    }


class AgirlikDogrulamaIstek(BaseModel):
    birimAgirliklar: dict[str, float] | None = None
    olculenGram: float | None = None
    olcumGecerli: bool | None = None
    mutlakToleransG: float = agirlik.VARSAYILAN_MUTLAK_TOLERANS_G
    oransalTolerans: float = agirlik.VARSAYILAN_ORANSAL_TOLERANS


def _agirlik_dogrula(istek: AgirlikDogrulamaIstek | None = None) -> dict:
    simdi = time.time()
    with durum_kilidi:
        kaynak = durum["kaynak"]
        taze = [a for a in durum["analizler"] if simdi - a["zaman"] <= PENCERE_SN]
    tespitler = taze[-1]["tespitler"] if taze else _tani(_kare(), kaynak.ad if kaynak else None)
    tarti_ozet = donanim.tarti.ozet()
    olculen = tarti_ozet["gram"] if istek is None or istek.olculenGram is None else istek.olculenGram
    gecerli = tarti_ozet["gecerli"] if istek is None or istek.olcumGecerli is None else istek.olcumGecerli
    bagli = donanim.baglanti.bagli or (istek is not None and istek.olculenGram is not None)
    sonuc = agirlik.dogrula(
        tespitler,
        olculen_gram=olculen,
        olcum_gecerli=bool(gecerli),
        donanim_bagli=bagli,
        birim_agirliklar=None if istek is None else istek.birimAgirliklar,
        mutlak_tolerans_g=agirlik.VARSAYILAN_MUTLAK_TOLERANS_G if istek is None else istek.mutlakToleransG,
        oransal_tolerans=agirlik.VARSAYILAN_ORANSAL_TOLERANS if istek is None else istek.oransalTolerans,
        min_guven=MIN_GUVEN,
    )
    return {
        "kaynak": kaynak.ad if kaynak is not None else "",
        "tespitSayisi": len(tespitler),
        **sonuc.sozluk(),
    }


@app.get("/dogrulama/agirlik")
def agirlik_dogrulama_get():
    """Canlı kamera tespitleri ile bağlı USB tartı ölçümünü çapraz doğrular."""
    return _agirlik_dogrula()


@app.post("/dogrulama/agirlik")
def agirlik_dogrulama_post(istek: AgirlikDogrulamaIstek):
    """İsteğe bağlı birim ağırlık/tolerans parametreleriyle kamera–ağırlık çapraz doğrulaması yapar."""
    return _agirlik_dogrula(istek)


def _fotograf_yaniti(fotograf_id: str, foto: dict, tespitler: list[tanima.Tespit]) -> dict:
    kare = foto["kare"]
    return {
        "fotografId": fotograf_id,
        "kaynak": foto["kaynak"],
        "zaman": foto["zaman"],
        "goruntu": "data:image/jpeg;base64," + base64.b64encode(foto["jpg"]).decode("ascii"),
        "genislik": int(kare.shape[1]), "yukseklik": int(kare.shape[0]),
        "tespitler": [t.sozluk() for t in tespitler],
        "urunler": foto["urunler"],
        "bilinmeyen": foto["bilinmeyen"],
        "nesneSayisi": len(tespitler),
    }


def _fotografi_tani(foto: dict) -> list[tanima.Tespit]:
    """Fotoğrafın ham karesini güncel profillerle yeniden tanır ve sayımını günceller."""
    tespitler = _tani(foto["kare"], foto["kaynak"])
    adetler, adlar, bilinmeyen = _kare_sayimi(tespitler)
    foto["urunler"] = [{"urunId": u, "urunAdi": adlar[u], "adet": n} for u, n in sorted(adetler.items())]
    foto["bilinmeyen"] = bilinmeyen
    return tespitler


@app.post("/fotograf")
def fotograf():
    """
    "Fotoğraf çek": şu anki kareyi alır, karedeki tüm ürünleri tespit eder ve görüntüyle birlikte döndürür.
    Görüntü ve tespitler aynı kareden gelir (kutu koordinatları görüntüyle birebir uyumludur).
    """
    kaynak = _aktif_kaynak()
    kare = kaynak.son_kare() if kaynak is not None else None
    if kare is None:
        raise HTTPException(503, "Kameradan görüntü alınamıyor.")
    _, jpg = cv2.imencode(".jpg", kare, [cv2.IMWRITE_JPEG_QUALITY, 90])
    # Ham kare de saklanır: fotoğraftan öğretme sıkıştırılmamış görüntüyle yapılır.
    foto = {"jpg": jpg.tobytes(), "kare": kare.copy(), "kaynak": kaynak.ad, "zaman": time.time()}
    tespitler = _fotografi_tani(foto)
    fotograf_id = uuid.uuid4().hex[:12]
    with fotograf_kilidi:
        fotograflar[fotograf_id] = foto
        while len(fotograflar) > FOTOGRAF_SAKLAMA:
            fotograflar.pop(next(iter(fotograflar)))
    return _fotograf_yaniti(fotograf_id, foto, tespitler)


@app.post("/fotograf/{fotograf_id}/tani")
def fotografi_yeniden_tani(fotograf_id: str):
    """Fotoğrafı güncel profillerle yeniden tanır (ör. bir öğretim geri alındıktan sonra)."""
    with fotograf_kilidi:
        foto = fotograflar.get(fotograf_id)
    if foto is None:
        raise HTTPException(404, "Bu fotoğraf bulunamadı ya da süresi doldu: yeniden fotoğraf çekin.")
    return _fotograf_yaniti(fotograf_id, foto, _fotografi_tani(foto))


class FotograftanOgretIstek(BaseModel):
    urunId: int
    ad: str
    # Fotoğraftaki nesnenin kutusu (x, y, genişlik, yükseklik; piksel)
    kutu: list[int]


OGRETME_KUTU_PAYI = 0.12   # nesne kutusunun çevresine eklenen pay (kutu kenarına oranla)


@app.post("/fotograf/{fotograf_id}/ogret")
def fotograftan_ogret(fotograf_id: str, istek: FotograftanOgretIstek):
    """
    Fotoğraftaki TEK bir nesneyi seçilen ürünün örneği olarak öğretir (tanınmadıysa ya da yanlış tanındıysa).
    Nesnenin kutusu dışı boş zemin sayılır; yanındaki diğer ürünler örneğe karışmaz. Öğretimden sonra
    fotoğraf yeni profillerle yeniden tanınır.
    """
    if len(istek.kutu) != 4 or istek.kutu[2] <= 0 or istek.kutu[3] <= 0:
        raise HTTPException(422, "Nesne kutusu geçersiz.")
    ad = istek.ad.strip()
    if not ad:
        raise HTTPException(422, "Ürün adı boş olamaz.")
    with fotograf_kilidi:
        foto = fotograflar.get(fotograf_id)
    if foto is None:
        raise HTTPException(404, "Bu fotoğraf bulunamadı ya da süresi doldu: yeniden fotoğraf çekin.")

    kare = foto["kare"]
    yuk, gen = kare.shape[:2]
    x, y, g, h = istek.kutu
    pay = OGRETME_KUTU_PAYI * max(g, h) + 4
    x0, y0 = max(0.0, x - pay), max(0.0, y - pay)
    x1, y1 = min(float(gen), x + g + pay), min(float(yuk), y + h + pay)
    alan = {"x": x0 / gen, "y": y0 / yuk, "g": (x1 - x0) / gen, "h": (y1 - y0) / yuk}

    zemin, _ = tanima.zemin_uyarla(kare, _aktif_zemin(foto["kaynak"]))
    yalniz_nesne = tanima.alan_disini_sil(kare, [alan], zemin)
    ogretim = _ogret(istek.urunId, ad, yalniz_nesne, zemin_bgr=zemin, gorsel=kare)

    with durum_kilidi:
        durum["analizler"].clear()   # canlı sayım yeni profille hemen tazelensin
    tespitler = _fotografi_tani(foto)
    return {"ogretim": ogretim, "fotograf": _fotograf_yaniti(fotograf_id, foto, tespitler)}


# ───────────────────────────── Fotoğraf kaydı ─────────────────────────────

class KayitUrunu(BaseModel):
    urunId: int
    adet: int


class FotografKaydi(BaseModel):
    fotografId: str
    # Kullanıcı "ürün ve adetler doğru" diye onaylamadan kayıt oluşmaz.
    onaylandi: bool
    onaylayan: str | None = None
    # Boşsa tespit edilen ürün/adetler onaylanmış sayılır; doluysa kullanıcının düzelttiği değerler yazılır.
    urunler: list[KayitUrunu] | None = None


def _kayitlari_oku() -> list[dict]:
    dosya = KAYIT_DIZINI / "kayitlar.json"
    try:
        return json.loads(dosya.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _ozet(urunler: list[dict]) -> str:
    return ", ".join(f"{u['adet']} × {u['urunAdi']}" for u in urunler) or "ürün yok"


@app.post("/fotograf/kaydet")
def fotograf_kaydet(istek: FotografKaydi):
    """Çekilen fotoğrafı, kullanıcının doğruladığı ürün ve adetlerle kaydeder (görüntü + kayıt satırı)."""
    if not istek.onaylandi:
        raise HTTPException(422, "Kayıt için ürün ve adetlerin doğru olduğunu onaylamalısınız.")
    with fotograf_kilidi:
        foto = fotograflar.get(istek.fotografId)
    if foto is None:
        raise HTTPException(404, "Bu fotoğraf bulunamadı ya da süresi doldu: yeniden fotoğraf çekin.")

    tespit = foto["urunler"]
    if istek.urunler is None:
        onayli = [dict(u) for u in tespit]
    else:
        adlar = {u["urunId"]: u["urunAdi"] for u in tespit} | {p["urunId"]: p["ad"] for p in depo.liste()}
        if any(u.adet < 0 for u in istek.urunler):
            raise HTTPException(422, "Adet negatif olamaz.")
        onayli = [{"urunId": u.urunId, "urunAdi": adlar.get(u.urunId, str(u.urunId)), "adet": u.adet}
                  for u in istek.urunler if u.adet > 0]
    if not onayli:
        raise HTTPException(422, "Kaydedilecek ürün yok: fotoğrafta ürün bulunamadı ya da adet 0.")

    with kayit_kilidi:
        KAYIT_DIZINI.mkdir(parents=True, exist_ok=True)
        kayitlar = _kayitlari_oku()
        kayit_id = (max((k["id"] for k in kayitlar), default=0)) + 1
        (KAYIT_DIZINI / f"{kayit_id}.jpg").write_bytes(foto["jpg"])
        kayit = {
            "id": kayit_id, "zaman": time.time(), "kaynak": foto["kaynak"],
            "onaylayan": (istek.onaylayan or "").strip() or None,
            "urunler": onayli, "tespitEdilen": tespit, "bilinmeyen": foto["bilinmeyen"],
            "duzeltildi": onayli != tespit, "ozet": _ozet(onayli),
        }
        kayitlar.append(kayit)
        (KAYIT_DIZINI / "kayitlar.json").write_text(json.dumps(kayitlar, ensure_ascii=False), encoding="utf-8")
    return kayit


@app.get("/fotograf/kayitlar")
def fotograf_kayitlari(limit: int = 10):
    """Kaydedilen fotoğraflar, en yeni üstte."""
    return list(reversed(_kayitlari_oku()))[: max(1, min(limit, 100))]


@app.get("/fotograf/kayitlar/{kayit_id}.jpg")
def fotograf_kaydi_goruntusu(kayit_id: int):
    dosya = KAYIT_DIZINI / f"{kayit_id}.jpg"
    if not dosya.is_file():
        raise HTTPException(404, "Kayıt görüntüsü bulunamadı.")
    return Response(dosya.read_bytes(), media_type="image/jpeg")


# ───────────────────────────── Gerçek Kamera YOLO Veri Toplama ─────────────────────────────

VERI_SETI_DIZINI = Path(os.environ.get("VISION_YOLO_VERI_DIZINI", Path(__file__).parent / "yolo" / "dataset_gercek"))
_VERI_SINIF_AD = {"civata": 0, "somun": 1, "vida": 2, "rondela": 3}


def _urun_adi_yolo_sinifi(urun_adi: str | None) -> int | None:
    if not urun_adi:
        return None
    k = urun_adi.strip().lower()
    for anahtar, cid in _VERI_SINIF_AD.items():
        if anahtar in k:
            return cid
    return None


class VeriKayitIstek(BaseModel):
    bolum: str = "train"   # train | val | test
    etiketNotu: str | None = None
    samKullan: bool = True


_onay_kilidi = threading.Lock()


def _onay_dosyasi() -> Path:
    return VERI_SETI_DIZINI / "onaylar.json"


def _onaylari_oku() -> dict[str, bool]:
    with _onay_kilidi:
        try:
            if _onay_dosyasi().is_file():
                v = json.loads(_onay_dosyasi().read_text(encoding="utf-8"))
                if isinstance(v, dict):
                    return {str(k): bool(val) for k, val in v.items()}
        except (OSError, ValueError):
            pass
        return {}


def _onay_yaz(bolum: str, dosya: str, onayli: bool) -> None:
    with _onay_kilidi:
        VERI_SETI_DIZINI.mkdir(parents=True, exist_ok=True)
        mevcut: dict[str, bool] = {}
        try:
            if _onay_dosyasi().is_file():
                v = json.loads(_onay_dosyasi().read_text(encoding="utf-8"))
                if isinstance(v, dict):
                    mevcut = {str(k): bool(val) for k, val in v.items()}
        except (OSError, ValueError):
            pass
        mevcut[f"{bolum}/{dosya}"] = bool(onayli)
        _onay_dosyasi().write_text(json.dumps(mevcut, ensure_ascii=False, indent=1), encoding="utf-8")


def _onay_sil(bolum: str, dosya: str) -> None:
    with _onay_kilidi:
        if not _onay_dosyasi().is_file():
            return
        try:
            v = json.loads(_onay_dosyasi().read_text(encoding="utf-8"))
            if isinstance(v, dict) and v.pop(f"{bolum}/{dosya}", None) is not None:
                _onay_dosyasi().write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            pass


def _poligonlari_txt_yaz(lbl: Path, poligonlar: list[dict]) -> int:
    lbl.parent.mkdir(parents=True, exist_ok=True)
    satirlar: list[str] = []
    for pol in poligonlar:
        cid = int(pol.get("sinifId", -1))
        noktalar = pol.get("noktalar", [])
        if cid not in (0, 1, 2, 3) or len(noktalar) < 3:
            continue
        koord = " ".join(
            f"{min(max(float(pt[0]), 0.0), 1.0):.6f} {min(max(float(pt[1]), 0.0), 1.0):.6f}"
            for pt in noktalar if len(pt) >= 2
        )
        satirlar.append(f"{cid} {koord}")
    lbl.write_text("\n".join(satirlar), encoding="utf-8")
    return len(satirlar)


def _veri_yaml_hazirla() -> None:
    VERI_SETI_DIZINI.mkdir(parents=True, exist_ok=True)
    yaml_yol = VERI_SETI_DIZINI / "dataset.yaml"
    if not yaml_yol.exists():
        yaml_yol.write_text(
            f"path: {VERI_SETI_DIZINI.resolve().as_posix()}\n"
            "train: images/train\nval: images/val\ntest: images/test\n\n"
            "names:\n  0: civata\n  1: somun\n  2: vida\n  3: rondela\n",
            encoding="utf-8",
        )


@app.get("/veri/ozet")
def veri_ozeti():
    """Gerçek kameradan toplanmış YOLO veri seti fotoğraf ve onay sayılarını döndürür."""
    onaylar = _onaylari_oku()
    sayim = {}
    onayli_say = 0
    for bolum in ("train", "val", "test"):
        d = VERI_SETI_DIZINI / "images" / bolum
        dosyalar = list(d.glob("*.jpg")) + list(d.glob("*.png")) if d.is_dir() else []
        sayim[bolum] = len(dosyalar)
        onayli_say += sum(1 for p in dosyalar if onaylar.get(f"{bolum}/{p.name}", False))
    return {
        "dizin": str(VERI_SETI_DIZINI),
        "toplam": sum(sayim.values()),
        "onayli": onayli_say,
        "bolumler": sayim,
        "sam": sam_etiketleyici.etiketleyici.durum(),
    }


def _kamera_gecerli_kare(kaynak) -> np.ndarray:
    """Veri kaydı öncesi kameranın bağlı, canlı ve geçerli (siyah/donuk olmayan) kare verdiğini doğrular."""
    if kaynak is None:
        raise HTTPException(503, "Aktif kamera kaynağı bulunamadı.")
    sorun = kaynak.sorun
    if sorun == "kopuk":
        raise HTTPException(503, "Kamera bağlantısı kesildi; otomatik yeniden bağlanma bekleniyor.")
    if sorun == "bekliyor":
        raise HTTPException(503, "Kameradan henüz canlı görüntü alınmadı.")
    if sorun == "donuk":
        raise HTTPException(422, "Kamera görüntüsü donuk; Camo / USB bağlantısını kontrol edin. Fotoğraf kaydedilmedi.")
    if sorun == "siyah_kare":
        raise HTTPException(422, "Kamera tamamen siyah veya geçersiz kare gönderiyor; fotoğraf kaydedilmedi.")
    kare = kaynak.son_kare()
    if kare is None:
        raise HTTPException(503, "Kameradan görüntü alınamıyor; bağlantı kesilmiş olabilir.")
    if kaynak_modulu.kare_gecersiz_siyah_mi(kare):
        raise HTTPException(422, "Kamera tamamen siyah veya geçersiz kare gönderiyor; fotoğraf kaydedilmedi.")
    return kare


@app.post("/veri/kaydet")
def veri_kaydet(istek: VeriKayitIstek | None = None):
    """
    Aktif kameradan ham fotoğrafı ve FastSAM-s / OpenCV ile otomatik taslak YOLO-seg poligon
    etiketini kaydeder (kullanıcı onaylayana kadar 'taslak' olarak işaretlenir).
    """
    bolum = (istek.bolum if istek else "train").strip().lower()
    if bolum not in ("train", "val", "test"):
        raise HTTPException(422, "Bölüm 'train', 'val' veya 'test' olmalıdır.")
    kaynak = _aktif_kaynak()
    kare = _kamera_gecerli_kare(kaynak)

    img_dir = VERI_SETI_DIZINI / "images" / bolum
    lbl_dir = VERI_SETI_DIZINI / "labels" / bolum
    img_dir.mkdir(parents=True, exist_ok=True)
    lbl_dir.mkdir(parents=True, exist_ok=True)
    _veri_yaml_hazirla()

    ad = f"gercek_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    cv2.imwrite(str(img_dir / f"{ad}.jpg"), kare, [cv2.IMWRITE_JPEG_QUALITY, 95])

    sam_kullan = True if istek is None else bool(istek.samKullan)
    poligonlar: list[dict] = []
    uyari: str | None = None
    if sam_kullan and sam_etiketleyici.FASTSAM_YOL.is_file():
        try:
            poligonlar = sam_etiketleyici.etiketleyici.otomatik_etiketle(kare, depo)
        except Exception as hata:
            log.warning("FastSAM taslak etiketleme başarısız (%s); OpenCV taslağına düşülüyor.", hata)
            uyari = f"FastSAM otomatik etiketleme başarısız oldu ({hata}); OpenCV taslağı denendi."
    elif sam_kullan and not sam_etiketleyici.FASTSAM_YOL.is_file():
        uyari = "FastSAM-s model dosyası bulunamadı; OpenCV taslağı kullanıldı."
    if not poligonlar:
        zemin, _ = tanima.zemin_uyarla(kare, _aktif_zemin(kaynak.ad))
        hazir = tanima.alan_disini_sil(kare, _aktif_alanlar(kaynak.ad), zemin)
        yuk, gen = kare.shape[:2]
        for n in tanima.nesneleri_bul(hazir, depo.siniflandir, MIN_GUVEN, zemin_bgr=zemin):
            uid, urun_adi, g, _, _ = depo.siniflandir_ayrintili(n.ozellik)
            cid = _urun_adi_yolo_sinifi(urun_adi) if (uid is not None and g >= MIN_GUVEN) else None
            if cid is None or n.kontur is None or len(n.kontur) < 3:
                continue
            eps = 0.01 * cv2.arcLength(n.kontur, True)
            yak = cv2.approxPolyDP(n.kontur, eps, True).reshape(-1, 2)
            if len(yak) >= 3:
                poligonlar.append({
                    "sinifId": cid,
                    "noktalar": [[x / gen, y / yuk] for x, y in yak],
                })

    etiket_n = _poligonlari_txt_yaz(lbl_dir / f"{ad}.txt", poligonlar)
    _onay_yaz(bolum, f"{ad}.jpg", False)
    return {
        "dosya": f"{ad}.jpg",
        "bolum": bolum,
        "taslakEtiketSayisi": etiket_n,
        "onayli": False,
        "uyari": uyari,
        "ozet": veri_ozeti(),
    }


@app.post("/veri/yukle")
async def veri_toplu_yukle(
    dosyalar: list[UploadFile] = File(...),
    bolum: str = Form("train"),
    otoEtiketle: bool = Form(True),
):
    """Bilgisayardan toplu fotoğraf yükler ve isteğe bağlı olarak FastSAM-s ile taslak etiketler."""
    b = bolum.strip().lower()
    if b not in ("train", "val", "test"):
        raise HTTPException(422, "Geçersiz bölüm.")
    img_dir = VERI_SETI_DIZINI / "images" / b
    lbl_dir = VERI_SETI_DIZINI / "labels" / b
    img_dir.mkdir(parents=True, exist_ok=True)
    lbl_dir.mkdir(parents=True, exist_ok=True)
    _veri_yaml_hazirla()

    yuklenen: list[dict] = []
    for f in dosyalar:
        ham = await f.read()
        kare = cv2.imdecode(np.frombuffer(ham, np.uint8), cv2.IMREAD_COLOR)
        if kare is None:
            continue
        ad = f"yukle_{int(time.time())}_{uuid.uuid4().hex[:6]}.jpg"
        cv2.imwrite(str(img_dir / ad), kare, [cv2.IMWRITE_JPEG_QUALITY, 95])
        etiket_n = 0
        if otoEtiketle and sam_etiketleyici.FASTSAM_YOL.is_file():
            try:
                pol = sam_etiketleyici.etiketleyici.otomatik_etiketle(kare, depo)
                etiket_n = _poligonlari_txt_yaz(lbl_dir / f"{Path(ad).stem}.txt", pol)
            except Exception as hata:
                log.warning("Toplu yükleme SAM hatası (%s): %s", ad, hata)
                (lbl_dir / f"{Path(ad).stem}.txt").write_text("", encoding="utf-8")
        else:
            (lbl_dir / f"{Path(ad).stem}.txt").write_text("", encoding="utf-8")
        _onay_yaz(b, ad, False)
        yuklenen.append({"dosya": ad, "etiketSayisi": etiket_n})
    return {"yuklenenSayisi": len(yuklenen), "dosyalar": yuklenen, "ozet": veri_ozeti()}


@app.post("/veri/oto-etiketle/{bolum}/{dosya}")
def veri_oto_etiketle(bolum: str, dosya: str):
    """Tek bir fotoğrafı FastSAM-s ile otomatik segmente eder ve taslak poligonları döndürür."""
    img, lbl = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    kare = cv2.imread(str(img), cv2.IMREAD_COLOR)
    if kare is None:
        raise HTTPException(422, "Görüntü okunamadı.")
    try:
        poligonlar = sam_etiketleyici.etiketleyici.otomatik_etiketle(kare, depo)
    except Exception as hata:
        raise HTTPException(500, f"FastSAM otomatik etiketleme hatası: {hata}")
    _poligonlari_txt_yaz(lbl, poligonlar)
    _onay_yaz(bolum, dosya, False)
    return {"bolum": bolum, "dosya": dosya, "poligonlar": poligonlar, "onayli": False}


class SamNoktaIstek(BaseModel):
    x: float
    y: float
    sinifId: int | None = None


@app.post("/veri/sam-nokta/{bolum}/{dosya}")
def veri_sam_nokta(bolum: str, dosya: str, istek: SamNoktaIstek):
    """Tek tıkla (x, y) SAM 2.1 Tiny kullanarak tıklanan nesnenin segmentasyon poligonunu üretir."""
    img, _ = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    kare = cv2.imread(str(img), cv2.IMREAD_COLOR)
    if kare is None:
        raise HTTPException(422, "Görüntü okunamadı.")
    try:
        pol = sam_etiketleyici.etiketleyici.noktadan_maske(
            kare, istek.x, istek.y, sinif_id=istek.sinifId, depo=depo,
        )
    except Exception as hata:
        raise HTTPException(500, f"SAM 2.1 maske hatası: {hata}")
    if pol is None:
        raise HTTPException(422, "Bu noktada geçerli bir nesne maskesi bulunamadı.")
    return pol


_toplu_kilidi = threading.Lock()
_toplu_durum: dict = {"durum": "bosta", "toplam": 0, "islenen": 0, "hata": None}


def _toplu_etiketle_gorev() -> None:
    try:
        onaylar = _onaylari_oku()
        hedefler: list[tuple[str, Path, Path]] = []
        for bolum in ("train", "val", "test"):
            img_d = VERI_SETI_DIZINI / "images" / bolum
            lbl_d = VERI_SETI_DIZINI / "labels" / bolum
            if not img_d.is_dir():
                continue
            for img in sorted(list(img_d.glob("*.jpg")) + list(img_d.glob("*.png"))):
                if onaylar.get(f"{bolum}/{img.name}", False):
                    continue   # Onaylı etiketlere dokunma!
                hedefler.append((bolum, img, lbl_d / f"{img.stem}.txt"))
        with _toplu_kilidi:
            _toplu_durum.update({"toplam": len(hedefler), "islenen": 0})
        for bolum, img, lbl in hedefler:
            kare = cv2.imread(str(img), cv2.IMREAD_COLOR)
            if kare is not None:
                pol = sam_etiketleyici.etiketleyici.otomatik_etiketle(kare, depo)
                _poligonlari_txt_yaz(lbl, pol)
                _onay_yaz(bolum, img.name, False)
            with _toplu_kilidi:
                _toplu_durum["islenen"] += 1
        with _toplu_kilidi:
            _toplu_durum["durum"] = "tamamlandi"
    except Exception as hata:
        with _toplu_kilidi:
            _toplu_durum.update({"durum": "hata", "hata": str(hata)})


@app.get("/veri/toplu-etiketle/durum")
def toplu_etiketle_durum():
    with _toplu_kilidi:
        return dict(_toplu_durum)


@app.post("/veri/toplu-etiketle")
def toplu_etiketle_baslat():
    """Onaylanmamış tüm fotoğrafları arka planda FastSAM-s ile toplu otomatik etiketler."""
    with _toplu_kilidi:
        if _toplu_durum["durum"] == "calisiyor":
            raise HTTPException(409, "Toplu otomatik etiketleme zaten çalışıyor.")
        _toplu_durum.update({"durum": "calisiyor", "toplam": 0, "islenen": 0, "hata": None})
    threading.Thread(target=_toplu_etiketle_gorev, daemon=True).start()
    return toplu_etiketle_durum()


def _guvenli_veri_yolu(bolum: str, dosya: str) -> tuple[Path, Path]:
    if bolum not in ("train", "val", "test"):
        raise HTTPException(422, "Geçersiz bölüm.")
    temiz = Path(dosya).name
    if temiz != dosya or not re.fullmatch(r"[a-zA-Z0-9_.-]+\.(jpg|png)", temiz):
        raise HTTPException(422, "Geçersiz dosya adı.")
    img = VERI_SETI_DIZINI / "images" / bolum / temiz
    lbl = VERI_SETI_DIZINI / "labels" / bolum / f"{Path(temiz).stem}.txt"
    return img, lbl


def _etiket_satirlari_oku(lbl: Path) -> list[dict]:
    if not lbl.is_file():
        return []
    poligonlar: list[dict] = []
    for satir in lbl.read_text(encoding="utf-8").splitlines():
        p = satir.strip().split()
        if len(p) < 7:
            continue
        try:
            cid = int(p[0])
            koord = [float(v) for v in p[1:]]
        except ValueError:
            continue
        noktalar = [[round(koord[i], 5), round(koord[i + 1], 5)] for i in range(0, len(koord) - 1, 2)]
        if len(noktalar) >= 3:
            poligonlar.append({"sinifId": cid, "noktalar": noktalar})
    return poligonlar


@app.get("/veri/liste")
def veri_listesi():
    """Gerçek kameradan toplanan tüm görüntüleri, poligon sayılarını ve onay durumunu listeler."""
    onaylar = _onaylari_oku()
    sonuc = []
    for bolum in ("train", "val", "test"):
        img_d = VERI_SETI_DIZINI / "images" / bolum
        lbl_d = VERI_SETI_DIZINI / "labels" / bolum
        if not img_d.is_dir():
            continue
        dosyalar = list(img_d.glob("*.jpg")) + list(img_d.glob("*.png"))
        for img in sorted(dosyalar, key=lambda p: p.stat().st_mtime, reverse=True):
            pol = _etiket_satirlari_oku(lbl_d / f"{img.stem}.txt")
            sonuc.append({
                "bolum": bolum,
                "dosya": img.name,
                "etiketSayisi": len(pol),
                "siniflar": sorted({p["sinifId"] for p in pol}),
                "onayli": bool(onaylar.get(f"{bolum}/{img.name}", False)),
                "zaman": img.stat().st_mtime,
            })
    return sonuc


@app.get("/veri/goruntu/{bolum}/{dosya}")
def veri_goruntusu(bolum: str, dosya: str):
    img, _ = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    return Response(img.read_bytes(), media_type="image/jpeg")


@app.get("/veri/etiket/{bolum}/{dosya}")
def veri_etiketi_oku(bolum: str, dosya: str):
    img, lbl = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    return {"bolum": bolum, "dosya": dosya, "poligonlar": _etiket_satirlari_oku(lbl)}


class PoligonKayit(BaseModel):
    sinifId: int
    noktalar: list[list[float]]


class EtiketGuncelleIstek(BaseModel):
    poligonlar: list[PoligonKayit]
    onayla: bool = True


@app.put("/veri/etiket/{bolum}/{dosya}")
def veri_etiketi_kaydet(bolum: str, dosya: str, istek: EtiketGuncelleIstek):
    """Kullanıcının onayladığı/düzelttiği poligonları YOLO-seg .txt formatında kaydeder ve onaylar."""
    img, lbl = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    sayi = _poligonlari_txt_yaz(lbl, [p.model_dump() for p in istek.poligonlar])
    _onay_yaz(bolum, dosya, bool(istek.onayla))
    return {"bolum": bolum, "dosya": dosya, "etiketSayisi": sayi, "onayli": bool(istek.onayla)}


@app.delete("/veri/{bolum}/{dosya}")
def veri_sil(bolum: str, dosya: str):
    img, lbl = _guvenli_veri_yolu(bolum, dosya)
    if not img.is_file():
        raise HTTPException(404, "Görüntü bulunamadı.")
    img.unlink(missing_ok=True)
    lbl.unlink(missing_ok=True)
    _onay_sil(bolum, dosya)
    return {"silindi": dosya, "ozet": veri_ozeti()}


@app.post("/veri/bolumle")
def veri_bolumle():
    """Benzer kareleri gruplayarak sızıntısız %70 train / %15 val / %15 test bölümlemesi yapar."""
    import sys
    yolo_dizin = str(Path(__file__).parent / "yolo")
    if yolo_dizin not in sys.path:
        sys.path.insert(0, yolo_dizin)
    import bolumle as bolumle_modulu

    cikti = VERI_SETI_DIZINI.with_name("dataset_bolunmus")
    try:
        sonuc = bolumle_modulu.bolumle(VERI_SETI_DIZINI, cikti)
    except FileNotFoundError as hata:
        raise HTTPException(422, str(hata))
    return {"cikti": str(cikti), "yaml": str(cikti / "dataset.yaml"), **sonuc}


class YoloModelIstek(BaseModel):
    modelYolu: str | None = None


class YoloAyarIstek(BaseModel):
    guvenEsik: float


@app.post("/yolo/ayar")
def yolo_ayar_guncelle(istek: YoloAyarIstek):
    """YOLO güven eşiğini (0.25–0.98) canlı olarak günceller ve diske kaydeder."""
    if not (0.25 <= istek.guvenEsik <= 0.98):
        raise HTTPException(422, "Güven eşiği 0.25 ile 0.98 arasında olmalıdır.")
    hibrit.guven_esigi_ayarla(istek.guvenEsik)
    _yolo_ayar_kaydet()
    _canli_sayimi_tazele()
    return hibrit.durum()


@app.post("/yolo/model")
def yolo_model_yukle(istek: YoloModelIstek):
    """Eğitilmiş YOLO11-seg (.onnx / .pt) modelini servisi yeniden başlatmadan canlı yükler."""
    yol = (istek.modelYolu or "").strip() or None
    if yol is not None and not Path(yol).is_file():
        # Göreli yol vision/ klasörüne göre de denenir.
        aday = Path(__file__).parent / yol
        if aday.is_file():
            yol = str(aday)
        else:
            raise HTTPException(404, f"Model dosyası bulunamadı: {yol}")
    durum_y = hibrit.yeniden_yukle(yol)
    _yolo_ayar_kaydet()
    _canli_sayimi_tazele()
    return durum_y


_egitim_kilidi = threading.Lock()
_egitim_durumu: dict = {
    "durum": "bosta",   # bosta | calisiyor | tamamlandi | hata
    "baslangic": None,
    "bitis": None,
    "ciktiOnnx": None,
    "hata": None,
    "loglar": [],
}


class YoloEgitIstek(BaseModel):
    epochs: int = 60
    imgsz: int = 640
    temelModel: str = "yolo11n-seg.pt"
    otomatikBolumle: bool = True


def _egitim_calistir(epochs: int, imgsz: int, temel_model: str, otomatik_bolumle: bool) -> None:
    kok = Path(__file__).parent
    try:
        veri_yaml = VERI_SETI_DIZINI.with_name("dataset_bolunmus") / "dataset.yaml"
        if otomatik_bolumle:
            yolo_d = str(kok / "yolo")
            if yolo_d not in sys.path:
                sys.path.insert(0, yolo_d)
            import bolumle as bolumle_modulu
            b_sonuc = bolumle_modulu.bolumle(VERI_SETI_DIZINI, veri_yaml.parent)
            with _egitim_kilidi:
                _egitim_durumu["loglar"].append(
                    f"Sızıntısız bölümleme: train={b_sonuc['train']}, val={b_sonuc['val']}, test={b_sonuc['test']} ({b_sonuc['grupSayisi']} grup)"
                )
        if not veri_yaml.is_file():
            raise RuntimeError(f"Veri seti bulunamadı: {veri_yaml}. Önce gerçek fotoğraf toplayıp etiketleyin.")

        komut = [
            sys.executable, str(kok / "yolo" / "egit.py"),
            "--veri", str(veri_yaml),
            "--temel-model", temel_model,
            "--epochs", str(max(1, min(epochs, 300))),
            "--imgsz", str(imgsz),
            "--onnx",
        ]
        surec = subprocess.Popen(
            komut, cwd=str(kok), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        assert surec.stdout is not None
        for satir in surec.stdout:
            s = satir.strip()
            if s:
                with _egitim_kilidi:
                    _egitim_durumu["loglar"] = (_egitim_durumu["loglar"] + [s])[-30:]
        kod = surec.wait()
        onnx_aday = kok / "yolo" / "runs" / "pick_to_light" / "weights" / "best.onnx"
        with _egitim_kilidi:
            _egitim_durumu["bitis"] = time.time()
            if kod == 0:
                _egitim_durumu["durum"] = "tamamlandi"
                _egitim_durumu["ciktiOnnx"] = str(onnx_aday) if onnx_aday.is_file() else None
            else:
                _egitim_durumu["durum"] = "hata"
                _egitim_durumu["hata"] = f"Eğitim süreci hata koduyla sonlandı ({kod})."
    except Exception as hata:
        with _egitim_kilidi:
            _egitim_durumu["durum"] = "hata"
            _egitim_durumu["bitis"] = time.time()
            _egitim_durumu["hata"] = str(hata)


@app.get("/yolo/egit/durum")
def yolo_egitim_durumu():
    with _egitim_kilidi:
        return dict(_egitim_durumu)


@app.post("/yolo/egit")
def yolo_egitim_baslat(istek: YoloEgitIstek):
    """Gerçek etiketli veri setiyle arka planda YOLO11n-seg eğitimi başlatır."""
    with _egitim_kilidi:
        if _egitim_durumu["durum"] == "calisiyor":
            raise HTTPException(409, "Bir YOLO eğitimi zaten çalışıyor.")
        _egitim_durumu.update({
            "durum": "calisiyor", "baslangic": time.time(), "bitis": None,
            "ciktiOnnx": None, "hata": None, "loglar": ["YOLO11n-seg eğitimi başlatılıyor…"],
        })
    threading.Thread(
        target=_egitim_calistir,
        args=(istek.epochs, istek.imgsz, istek.temelModel, istek.otomatikBolumle),
        daemon=True,
    ).start()
    return yolo_egitim_durumu()


class YoloDogrulaIstek(BaseModel):
    bolum: str = "test"
    modelYolu: str | None = None


@app.post("/yolo/dogrula")
def yolo_dogrula(istek: YoloDogrulaIstek):
    """Gerçek kamera test kümesi üzerinde mAP50, Precision, Recall, F1, Adet Doğruluğu ve FPS ölçer."""
    kok = Path(__file__).parent
    yolo_d = str(kok / "yolo")
    if yolo_d not in sys.path:
        sys.path.insert(0, yolo_d)
    import dogrula as dogrula_modulu

    veri_d = VERI_SETI_DIZINI.with_name("dataset_bolunmus")
    if not (veri_d / "images" / istek.bolum).is_dir():
        veri_d = VERI_SETI_DIZINI
    yol = (istek.modelYolu or "").strip() or (str(hibrit.model_yolu) if hibrit.model_yolu else None)
    try:
        return dogrula_modulu.degerlendir(
            veri_d, istek.bolum, model_yolu=yol, depo=depo, min_guven=MIN_GUVEN, kaynak_tipi="GERCEK",
        )
    except FileNotFoundError as hata:
        raise HTTPException(422, str(hata))


@app.post("/tani/goruntu")
async def tani_goruntu(dosya: UploadFile = File(...)):
    """Yüklenen bir fotoğrafı analiz eder (kamerasız deneme ve testler için)."""
    kare = cv2.imdecode(np.frombuffer(await dosya.read(), np.uint8), cv2.IMREAD_COLOR)
    if kare is None:
        raise HTTPException(422, "Görüntü çözülemedi.")
    t = tanima.tani(kare, depo, min_guven=MIN_GUVEN)
    return _yanit(t, tanima.baskin_urun(t, MIN_GUVEN))


# ───────────────────────────── Öğretme ─────────────────────────────

class OgretIstek(BaseModel):
    ad: str


def _goruntu_yolu(kimlik: str) -> Path | None:
    # Kimlik dosya adına girer: yalnızca depodaki bilinen kimlikler kullanılır (yol geçişi olmasın).
    dizin = depo.goruntu_dizini
    return dizin / f"{kimlik}.jpg" if dizin is not None and kimlik in depo.kimlikler() else None


def _goruntu_kaydet(kimlik: str, kare: np.ndarray, nesneler: list) -> None:
    """Öğretilen nesnelerin fotoğrafı: ne öğrenildiği kutu içine alınarak görülsün."""
    yol = _goruntu_yolu(kimlik)
    if yol is None or not nesneler:
        return
    cizim = kare.copy()
    for n in nesneler:
        x, y, g, h = n.kutu
        cv2.rectangle(cizim, (x - 3, y - 3), (x + g + 3, y + h + 3), (60, 180, 60), 2)
    xs = [n.kutu[0] for n in nesneler] + [n.kutu[0] + n.kutu[2] for n in nesneler]
    ys = [n.kutu[1] for n in nesneler] + [n.kutu[1] + n.kutu[3] for n in nesneler]
    merkez_x, merkez_y = (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2
    yari = max(max(xs) - min(xs), max(ys) - min(ys), 100) // 2 + 30
    kirpim = cizim[max(merkez_y - yari, 0):merkez_y + yari, max(merkez_x - yari, 0):merkez_x + yari]
    ok, jpg = cv2.imencode(".jpg", kirpim, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if ok:
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_bytes(jpg.tobytes())


def _silinen_goruntuleri_temizle(onceki: set[str]) -> None:
    """Az önceki işlemle profilden çıkan çekimlerin fotoğraflarını siler."""
    dizin = depo.goruntu_dizini
    if dizin is None:
        return
    for kimlik in onceki - depo.kimlikler():
        (dizin / f"{kimlik}.jpg").unlink(missing_ok=True)


def _ogret(urun_id: int, ad: str, kare: np.ndarray, zemin_bgr: np.ndarray | None = None,
           gorsel: np.ndarray | None = None) -> dict:
    nesneler = tanima.nesneleri_bul(kare, zemin_bgr=zemin_bgr)
    if not nesneler:
        raise HTTPException(422, "Kamerada nesne bulunamadı. Ürünü düz zemine, kameranın önüne koyun.")
    netlik = tanima.kare_netligi(kare, nesneler)
    if netlik is not None and netlik < tanima.OGRETME_MIN_NETLIK:
        raise HTTPException(422, "Görüntü fazla bulanık; kamera odağını netleştirip tekrar deneyin.")
    # Öğretirken kare yalnızca öğretilen ürünü içermelidir. Odak/uzaklık/açı varyantlarından da örnek alınır.
    ornekler = tanima.ogretme_ornekleri(kare, zemin_bgr=zemin_bgr)
    onceki = depo.kimlikler()
    kimlik = uuid.uuid4().hex
    toplam = depo.ekle(urun_id, ad, ornekler, kimlik=kimlik)
    _goruntu_kaydet(kimlik, kare if gorsel is None else gorsel, nesneler)
    _silinen_goruntuleri_temizle(onceki)
    cekim = next((p["cekimSayisi"] for p in depo.liste() if p["urunId"] == urun_id), 1)
    return {"urunId": urun_id, "ad": ad, "eklenenOrnek": len(ornekler), "toplamOrnek": toplam, "cekimSayisi": cekim}


@app.get("/profiller")
def profiller():
    return depo.liste()


@app.post("/ogret/{urun_id}")
def ogret(urun_id: int, istek: OgretIstek):
    """Kameranın şu anki karesindeki nesne(ler)i bu ürünün örneği olarak kaydeder."""
    kaynak = _aktif_kaynak()
    kare = kaynak.son_kare() if kaynak is not None else None
    if kare is None:
        raise HTTPException(503, "Kameradan görüntü alınamıyor.")
    zemin, _ = tanima.zemin_uyarla(kare, _aktif_zemin(kaynak.ad))
    # Öğretirken de yalnızca sayım alanları görülür: kabın kenarı ya da masadaki eşya örneğe karışmaz.
    return _ogret(urun_id, istek.ad, tanima.alan_disini_sil(kare, _aktif_alanlar(kaynak.ad), zemin),
                  zemin_bgr=zemin, gorsel=kare)


@app.post("/ogret/{urun_id}/goruntu")
async def ogret_goruntu(urun_id: int, ad: str = Form(...), dosya: UploadFile = File(...)):
    kare = cv2.imdecode(np.frombuffer(await dosya.read(), np.uint8), cv2.IMREAD_COLOR)
    if kare is None:
        raise HTTPException(422, "Görüntü çözülemedi.")
    return _ogret(urun_id, ad, kare)


@app.delete("/ogret/{urun_id}/son")
def son_cekimi_geri_al(urun_id: int):
    """Son öğretme çekimini geri alır (yanlış ürün ya da bulanık kare öğretildiyse)."""
    onceki = depo.kimlikler()
    sonuc = depo.son_cekimi_sil(urun_id)
    _silinen_goruntuleri_temizle(onceki)
    if sonuc is None:
        raise HTTPException(404, "Geri alınacak öğretme çekimi yok.")
    return {"urunId": urun_id, **sonuc}


@app.delete("/ogret/{urun_id}")
def ogretileni_sil(urun_id: int):
    onceki = depo.kimlikler()
    if not depo.sil(urun_id):
        raise HTTPException(404, "Bu ürün için öğretilmiş örnek yok.")
    _silinen_goruntuleri_temizle(onceki)
    return {"silindi": urun_id}


# ───────────────────────────── Öğretim galerisi ─────────────────────────────

class TasiIstek(BaseModel):
    urunId: int
    ad: str


@app.get("/ogretim")
def ogretim_listesi():
    """Ürün başına yapılan çekimler; fotoğrafı olanlar `goruntuVar` ile işaretlenir."""
    urunler = depo.cekimler()
    dizin = depo.goruntu_dizini
    for u in urunler:
        for c in u["cekimler"]:
            c["goruntuVar"] = dizin is not None and (dizin / f"{c['id']}.jpg").is_file()
    return urunler


@app.get("/ogretim/{kimlik}.jpg")
def ogretim_goruntusu(kimlik: str):
    yol = _goruntu_yolu(kimlik)
    if yol is None or not yol.is_file():
        raise HTTPException(404, "Bu çekimin fotoğrafı yok.")
    return Response(yol.read_bytes(), media_type="image/jpeg")


def _canli_sayimi_tazele() -> None:
    with durum_kilidi:
        durum["analizler"].clear()
        takipci.sifirla()


@app.delete("/ogretim/{urun_id}/{kimlik}")
def cekim_sil(urun_id: int, kimlik: str):
    onceki = depo.kimlikler()
    if not depo.cekim_sil(urun_id, kimlik):
        raise HTTPException(404, "Bu çekim bulunamadı.")
    _silinen_goruntuleri_temizle(onceki)
    _canli_sayimi_tazele()
    return {"silindi": kimlik}


@app.post("/ogretim/{urun_id}/{kimlik}/tasi")
def cekim_tasi(urun_id: int, kimlik: str, istek: TasiIstek):
    """Yanlış ürüne öğretilmiş çekimi doğru ürüne taşır (fotoğrafı da onunla gider)."""
    if not depo.cekim_tasi(urun_id, kimlik, istek.urunId, istek.ad):
        raise HTTPException(404, "Bu çekim bulunamadı.")
    _canli_sayimi_tazele()
    return {"tasindi": kimlik, "urunId": istek.urunId}


# ───────────────────────────── Sanal sahne ─────────────────────────────

class SahneIstek(BaseModel):
    nesneler: list[dict]


@app.post("/sim/sahne")
def sim_sahne(istek: SahneIstek):
    """Yalnızca sanal kaynakta: masaya hangi parçaların kaç adet konulduğunu belirler."""
    with durum_kilidi:
        kaynak = durum["kaynak"]
        if kaynak is None or kaynak.ad != "sim":
            raise HTTPException(409, "Gerçek kamera kullanılıyor; sanal sahne ayarlanamaz.")
        kaynak.sahne(istek.nesneler)
        durum["analizler"].clear()
        takipci.sifirla()
    return {"nesneler": istek.nesneler}
