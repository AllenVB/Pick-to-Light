"""
USB tartı köprüsü: ESP32'deki sayım programının seri porta yazdığı satırları okur.

ESP32 koduna dokunulmaz; programın zaten yazdığı satırlar (115200 baud) ayrıştırılır:

    STOK | SOMUN=3 | CIVATA=2 | NET=172.00 g | LED=MAVI       → doğrulanmış adetler
    HAM=123 | NET_YAKLASIK=172.00 g | SALINIM=0.40 g          → saniyelik rapor, ölçüm geçerli
    HAM=123 | ... | STOK HENUZ DOGRULANMADI                   → ölçüm şu an geçersiz
    HX711 VERI YOK ... / SINIR DEGER ...                      → donanım hatası

Karta yalnızca dara ("T") komutu gönderilir; tanıtım komutları (S/C) karttaki kalibrasyonu sildiği
için buradan bilerek gönderilmez.

v3 kartı (m4-k2-v3.x) her ~0,5 sn'de bir JSON satırı yazar:

    {"schema":1,"type":"status","state":"pending","selected":"civata","stable":true,
     "pending_units":-2,"stock":[{"id":"civata","name":"M8 Civata","count":5,...}],...}
    {"schema":1,"type":"transaction","material_id":"civata","units":-2,"old_count":5,"new_count":3,...}

"pending_units" kartın ekranında onay bekleyen değişimdir (ör. 2 civata alınınca -2); "transaction"
işlemin kartın belleğine kaydedildiğini bildirir. Bu kartta dara kurulum işidir (T EMPTY / REZERO EMPTY)
ve stok kaydını kilitleyebilir: buradan gönderilmez.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections import deque

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

try:
    import serial
    from serial.tools import list_ports
except ImportError:   # pyserial kurulu değilse görüntü servisi yine de çalışır
    serial = None
    list_ports = None

log = logging.getLogger(__name__)

BAUD = 115200
BAYAT_SN = 3.5   # kart saniyede bir rapor yazar; bu süre satır gelmezse veri bayattır
# ESP32 geliştirme kartlarındaki USB-seri çevirici adları
KART_IPUCLARI = ("cp210", "ch340", "ch910", "usb serial", "usb-serial", "usb-enhanced", "ftdi", "uart")

_STOK = re.compile(r"^STOK \| SOMUN=(\d+) \| CIVATA=(\d+) \| NET=(-?\d+(?:\.\d+)?) g")
_NET = re.compile(r"NET_YAKLASIK=(-?\d+(?:\.\d+)?) g")

# Kartın ölçümü ve stoğu doğru kabul ettiği durumlar (diğerleri: kararsız, kilitli, arıza, kurulum).
GECERLI_DURUMLAR = {"ready", "armed", "pending", "awaiting_detection"}
ISLEM_SAKLAMA = 20


def _ascii(metin: str) -> str:
    """Türkçe harfleri sadeleştirir: "Kancalı Vida" -> "kancali vida"."""
    metin = metin.replace("ı", "i").replace("İ", "i")
    return unicodedata.normalize("NFKD", metin).encode("ascii", "ignore").decode().lower()


def _sayi(deger) -> float | None:
    return float(deger) if isinstance(deger, (int, float)) and not isinstance(deger, bool) else None


def _tam(deger) -> int | None:
    return int(deger) if isinstance(deger, int) and not isinstance(deger, bool) else None


def _json_coz(s: str) -> dict | None:
    try:
        veri = json.loads(s)
    except ValueError:
        return None
    if not isinstance(veri, dict) or veri.get("schema") != 1:
        return None
    if veri.get("type") == "status":
        stok = []
        for u in veri.get("stock") or []:
            if isinstance(u, dict) and isinstance(u.get("id"), str):
                stok.append({"id": u["id"], "ad": str(u.get("name") or u["id"]),
                             "adet": _tam(u.get("count")), "birimG": _sayi(u.get("unit_g"))})
        return {
            "tip": "durum", "seq": _tam(veri.get("seq")), "durum": str(veri.get("state") or ""),
            "secili": veri.get("selected") if isinstance(veri.get("selected"), str) else None,
            "kararli": veri.get("stable") is True, "gram": _sayi(veri.get("weight_g")),
            "fark": _sayi(veri.get("delta_g")), "bekleyenAdet": _tam(veri.get("pending_units")),
            "mod": veri.get("control_mode") if isinstance(veri.get("control_mode"), str) else None,
            "stok": stok, "mesaj": veri.get("message") if isinstance(veri.get("message"), str) else None,
        }
    if veri.get("type") == "transaction" and isinstance(veri.get("material_id"), str) \
            and _tam(veri.get("units")) is not None:
        return {"tip": "islem", "malzeme": veri["material_id"], "adet": _tam(veri["units"]),
                "eskiAdet": _tam(veri.get("old_count")), "yeniAdet": _tam(veri.get("new_count"))}
    return None


def satir_coz(satir: str) -> dict | None:
    """Tek seri satırı yapılandırır; tanınmayan satır None döner."""
    s = satir.strip()
    if not s:
        return None
    if s.startswith("{"):
        return _json_coz(s) or {"tip": "bilgi", "mesaj": s[:200]}
    m = _STOK.match(s)
    if m:
        return {"tip": "stok", "somun": int(m[1]), "civata": int(m[2]), "gram": float(m[3])}
    if s.startswith("HAM="):
        net = _NET.search(s)
        return {"tip": "olcum", "gram": float(net[1]) if net else None,
                "gecerli": "STOK HENUZ DOGRULANMADI" not in s and net is not None}
    if s.startswith(("HX711 VERI YOK", "HX711 hazir degil", "SINIR DEGER")):
        return {"tip": "hata", "mesaj": s}
    # Dara / tanıtım başlayınca eski adetler geçersizdir.
    if s.startswith(("DARA:", "S: kutularda", "C: kutularda")):
        return {"tip": "sifirla", "mesaj": s}
    return {"tip": "bilgi", "mesaj": s}


class TartiDurumu:
    """Gelen satırlardan türeyen anlık tartı durumu (iş parçacığı güvenli)."""

    def __init__(self, saat=time.time):
        self._saat = saat
        self._kilit = threading.Lock()
        self._islem_no = 0   # kart yeniden başlasa da artmaya devam eder: arayüz yeni işlemi buradan anlar
        self.sifirla()

    def sifirla(self) -> None:
        with self._kilit:
            self._somun = self._civata = self._gram = None
            self._gecerli = False
            self._son_veri = None
            self._mesaj = None
            self._kart: dict | None = None
            self._islemler: deque[dict] = deque(maxlen=ISLEM_SAKLAMA)

    @property
    def protokol(self) -> str | None:
        with self._kilit:
            return "json" if self._kart is not None else ("metin" if self._son_veri is not None else None)

    def _stok_adedi(self, anahtar: str) -> int | None:
        for u in self._kart["stok"]:
            if anahtar in _ascii(u["ad"]) or anahtar in _ascii(u["id"]):
                return u["adet"]
        return None

    def isle(self, satir: str) -> None:
        coz = satir_coz(satir)
        if coz is None:
            return
        with self._kilit:
            self._son_veri = self._saat()
            tip = coz["tip"]
            if tip == "durum":
                self._kart = coz
                self._gram = coz["gram"]
                self._gecerli = coz["kararli"] and coz["durum"] in GECERLI_DURUMLAR
                self._somun, self._civata = self._stok_adedi("somun"), self._stok_adedi("civata")
                self._mesaj = coz["mesaj"]
            elif tip == "islem":
                self._islem_no += 1
                ad = next((u["ad"] for u in (self._kart or {}).get("stok", []) if u["id"] == coz["malzeme"]),
                          coz["malzeme"])
                self._islemler.append({"no": self._islem_no, "malzeme": coz["malzeme"], "ad": ad,
                                       "adet": coz["adet"], "eskiAdet": coz["eskiAdet"],
                                       "yeniAdet": coz["yeniAdet"], "zaman": self._saat()})
            elif tip == "stok":
                self._somun, self._civata, self._gram = coz["somun"], coz["civata"], coz["gram"]
                self._gecerli, self._mesaj = True, None
            elif tip == "olcum":
                if coz["gram"] is not None:
                    self._gram = coz["gram"]
                # Kart adet değişmedikçe STOK satırını tekrarlamaz: geçerli rapor son adetleri onaylar.
                self._gecerli = coz["gecerli"] and self._somun is not None
                if self._gecerli:
                    self._mesaj = None
            elif tip == "hata":
                self._gecerli, self._mesaj = False, coz["mesaj"]
            elif tip == "sifirla":
                self._somun = self._civata = None
                self._gecerli, self._mesaj = False, coz["mesaj"]
            else:
                self._mesaj = coz["mesaj"]

    def ozet(self) -> dict:
        with self._kilit:
            yas = None if self._son_veri is None else self._saat() - self._son_veri
            taze = yas is not None and yas <= BAYAT_SN
            kart = None
            if self._kart is not None:
                kart = {k: self._kart[k] for k in ("durum", "secili", "kararli", "fark", "bekleyenAdet", "mod",
                                                   "seq")}
                kart["stok"] = [dict(u) for u in self._kart["stok"]]
                kart["taze"] = taze
            return {
                "protokol": "json" if self._kart is not None else ("metin" if self._son_veri is not None else None),
                "kart": kart,
                "islemler": [dict(i) for i in self._islemler],
                "sonIslemNo": self._islem_no,
                "somun": self._somun, "civata": self._civata, "gram": self._gram,
                "gecerli": self._gecerli and taze,
                "sonVeriSn": None if yas is None else round(yas, 1),
                "mesaj": self._mesaj,
            }


class SeriBaglanti:
    """Seri portu arka planda okur; port koparsa durumu hata olarak bildirir."""

    def __init__(self, durum: TartiDurumu):
        self.durum = durum
        self.port: str | None = None
        self.hata: str | None = None
        self._seri = None
        self._dur = threading.Event()
        self._kilit = threading.Lock()

    @property
    def bagli(self) -> bool:
        return self._seri is not None

    def baglan(self, port: str) -> None:
        self.kes()
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, BAUD, 1
        # DTR/RTS kapalı açılır: çoğu ESP32 kartında port açılırken yeniden başlama önlenir.
        s.dtr = False
        s.rts = False
        s.open()
        with self._kilit:
            self._seri, self.port, self.hata = s, port, None
            self._dur = threading.Event()
        self.durum.sifirla()
        threading.Thread(target=self._oku, args=(s, self._dur), daemon=True).start()

    def _oku(self, s, dur: threading.Event) -> None:
        while not dur.is_set():
            try:
                ham = s.readline()
            except Exception as hata:   # kablo çekildi, port kapandı
                if not dur.is_set():
                    log.warning("Tartı portu koptu: %s", hata)
                    self.kes()
                    self.hata = "Kart bağlantısı koptu. USB kablosunu kontrol edip yeniden bağlanın."
                return
            if ham:
                self.durum.isle(ham.decode("utf-8", errors="replace"))

    def gonder(self, veri: bytes) -> None:
        with self._kilit:
            if self._seri is None:
                raise RuntimeError("Karta bağlı değil.")
            self._seri.write(veri)

    def kes(self) -> None:
        with self._kilit:
            s, self._seri, self.port = self._seri, None, None
            self._dur.set()
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


tarti = TartiDurumu()
baglanti = SeriBaglanti(tarti)
router = APIRouter(prefix="/donanim", tags=["donanim"])


def _simulasyon_acik() -> bool:
    """Donanımsız deneme: yalnızca VISION_DONANIM_SIM=1 iken elle satır beslenebilir."""
    return os.environ.get("VISION_DONANIM_SIM") == "1"


def _portlar() -> list[dict]:
    if list_ports is None:
        return []
    sonuc = []
    for p in list_ports.comports():
        aciklama = p.description or p.device
        sonuc.append({"ad": p.device, "aciklama": aciklama,
                      "kartOlabilir": any(i in aciklama.lower() for i in KART_IPUCLARI)})
    return sorted(sonuc, key=lambda x: (not x["kartOlabilir"], x["ad"]))


@router.get("")
def donanim_durumu():
    return {
        "kutuphaneVar": serial is not None,
        "bagli": baglanti.bagli,
        "port": baglanti.port,
        "baglantiHatasi": baglanti.hata,
        "portlar": _portlar(),
        "simulasyon": _simulasyon_acik(),
        **tarti.ozet(),
    }


class BaglanIstek(BaseModel):
    port: str


@router.post("/baglan")
def donanim_baglan(istek: BaglanIstek):
    if serial is None:
        raise HTTPException(503, "pyserial kurulu değil: pip install -r vision/requirements.txt")
    if istek.port not in {p["ad"] for p in _portlar()}:
        raise HTTPException(404, f"{istek.port} portu bulunamadı. USB kablosunu kontrol edin.")
    try:
        baglanti.baglan(istek.port)
    except Exception as hata:
        raise HTTPException(409, f"{istek.port} açılamadı. Arduino Seri Monitör açıksa kapatın. ({hata})")
    return donanim_durumu()


@router.delete("/baglan")
def donanim_kes():
    baglanti.kes()
    baglanti.hata = None
    tarti.sifirla()
    return donanim_durumu()


@router.post("/dara")
def donanim_dara():
    if tarti.protokol == "json":
        raise HTTPException(409, "Bu kartta dara kurulum işidir: boş kaplarla seri monitörden T EMPTY "
                                 "(ilk kurulum) ya da REZERO EMPTY + RECONCILE kullanın.")
    try:
        baglanti.gonder(b"T")
    except Exception as hata:
        raise HTTPException(409, f"Dara komutu gönderilemedi: {hata}")
    return {"gonderildi": "T"}


class SatirIstek(BaseModel):
    satirlar: list[str]


@router.post("/satir")
def donanim_satir(istek: SatirIstek):
    if not _simulasyon_acik():
        raise HTTPException(404, "Simülasyon kapalı.")
    if istek.satirlar:
        for satir in istek.satirlar:
            tarti.isle(satir)
    else:
        tarti.sifirla()
    return donanim_durumu()
