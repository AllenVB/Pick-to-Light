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
import donanim
import kaynak as kaynak_modulu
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
               "zemin_uyum": deque(maxlen=8)}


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


def _kaynagi_al(tip: str):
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
        kanonik = f"kamera:{indeks}"
        with durum_kilidi:
            mevcut = durum["kaynaklar"].get(kanonik)
            if mevcut is not None:
                return mevcut
        kamera = kaynak_modulu.KameraKaynak(indeks)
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
    ilk = kaynak_modulu.kaynak_sec(os.environ.get("VISION_KAYNAK"))
    _kalibrasyonu_yukle()
    with durum_kilidi:
        durum["calisiyor"] = True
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
    return {
        "durum": "hazir", "kaynak": kaynak.ad, "sanal": kaynak.ad == "sim",
        "kareVar": kaynak.son_kare() is not None, "profilSayisi": len(depo.liste()),
        "kaynaklar": kaynak_adlari,
        # "donuk": kamera açık ama canlı görüntü yok (gizlilik izni / başka uygulama kullanıyor).
        "kameraSorunu": kaynak.sorun,
        # Kurulum uyarıları: karanlik, patlak, duzensiz_isik, bulanik (boş = görüntü sağlıklı).
        "goruntuUyarilari": kalite,
        "zeminKalibreli": zemin_kalibreli,
        # Yalnızca bu alanların (ör. kapların içi) içindeki nesneler sayılır; 0 ise kare tamamen.
        "sayimAlanlari": alan_sayisi,
        # Kalibrasyondan sonra kamera ya da kaplar yer değiştirmiş: referans kullanılmıyor, yeniden kalibre edilmeli.
        "zeminUyumsuz": zemin_kalibreli and len(uyum) >= 4 and uyum.count(False) * 2 > len(uyum),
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


@app.post("/kaynak")
def kaynak_sec(istek: KaynakIstek):
    """Aktif görüntü kaynağını değiştirir: sim (sanal sahne), tarayici (tarayıcı kamerası), kamera:0 (sunucu kamerası)."""
    yeni = _kaynagi_al(istek.tip.strip().lower())
    with durum_kilidi:
        durum["kaynak"] = yeni
        durum["analizler"].clear()
        durum["zemin_uyum"].clear()
        durum["kalite"] = []
        durum["netlik_dusuk"] = False
        takipci.sifirla()
        kaynak_adlari = sorted(durum["kaynaklar"])
    return {"kaynak": yeni.ad, "kaynaklar": kaynak_adlari}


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

    urunler = [{"urunId": u, "urunAdi": adlar[u], "adet": n} for u, n in medyanlar.items() if n > 0]
    return {
        "kaynak": kaynak.ad if kaynak is not None else "",
        "urunler": urunler,
        "bilinmeyen": medyan_bilinmeyen,
        "nesneSayisi": sum(u["adet"] for u in urunler) + medyan_bilinmeyen,
        "kararli": kararli,
        "kareSayisi": len(sayimlar),
        "uyarilar": tanima.sahne_uyarilari(taze[-1]["tespitler"]),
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
