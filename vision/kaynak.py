"""
Görüntü kaynakları: gerçek kamera ve kamera yokken kullanılan sanal sahne.

Sanal sahne (SimKaynak) donanım olmadan tüm akışı (öğretme, tanıma, baskül birlikte çalışma)
göstermek içindir: düz zemin üstüne civata, somun ve rondela çizer. Gerçek kamerada aynı kod
yolu kullanılır, yalnızca kare farklı yerden gelir.
"""
from __future__ import annotations

import json
import logging
import math
import subprocess
import threading
import time

import cv2
import numpy as np

log = logging.getLogger(__name__)

KARE_GEN, KARE_YUK = 640, 480
DONUK_KARE_SAYISI = 8   # üst üste bu kadar özdeş kare gelirse görüntü "donuk" sayılır
SIYAH_KARE_ESIGI = 3    # üst üste bu kadar geçersiz tamamen siyah kare gelirse "siyah_kare" sayılır
DONUK_YENIDEN_BAGLAN_SN = 4.0   # Camo/sanal kamera bu kadar süre donuk kalırsa otomatik yeniden bağlanılır
SIYAH_YENIDEN_BAGLAN_SN = 3.0   # Camo/sanal kamera bu kadar süre siyah kare gönderirse yeniden bağlanılır
KAMERA_KOPMA_ESIGI = 5  # ardışık bu kadar başarısız okuma sonrası kamera yeniden açılır
AZAMI_KAMERA_INDEKSI = 64


def kamera_indeksi_coz(tip: str) -> int:
    """'kamera:0' biçimindeki kaynak adını doğrular ve negatif olmayan kamera indeksini döndürür."""
    parca = tip.strip().lower()
    if not parca.startswith("kamera:"):
        raise ValueError("Kamera kaynağı 'kamera:<indeks>' biçiminde olmalıdır.")
    ek = parca[len("kamera:"):]
    if not ek or not ek.isascii() or not ek.isdigit():
        raise ValueError("Geçersiz kamera indeksi: negatif olmayan tam sayı bekleniyor (örn. kamera:0).")
    indeks = int(ek)
    if indeks > AZAMI_KAMERA_INDEKSI:
        raise ValueError(f"Kamera indeksi 0–{AZAMI_KAMERA_INDEKSI} aralığında olmalıdır.")
    return indeks


def kareler_donuk(ozetler: list[int], pencere: int = DONUK_KARE_SAYISI) -> bool:
    """
    Gerçek bir kamera sensör gürültüsü yüzünden iki karesi asla birebir aynı vermez. Üst üste özdeş
    kareler, görüntünün gerçek olmadığını gösterir: Windows gizlilik izni kapalıyken ya da kamera başka
    uygulamada açıkken sürücü sabit bir "kamera yok" karesi döndürür.
    """
    return len(ozetler) >= pencere and len(set(ozetler[-pencere:])) == 1


def kare_gecersiz_siyah_mi(kare_bgr: np.ndarray | None) -> bool:
    """
    Bağlantı hatasından/Camo kopmasından kaynaklanan tamamen siyah geçersiz kareleri,
    üzerinde metal parçalar bulunan geçerli siyah zemin görüntülerinden ayırır.

    Geçerli siyah zemin üzerinde parlak metal parçalar (civata, somun vb.) yüksek tepe parlaklığı
    (max >= 60, p999 >= 40) ve belirgin kontrast (std >= 5) üretir; bağlantı hatası/kapalı akış ise
    tüm iç bölgede neredeyse sıfır sinyal (max <= 14 ve std <= 2.5) verir.
    """
    if kare_bgr is None or not isinstance(kare_bgr, np.ndarray) or kare_bgr.size == 0:
        return True
    gri = cv2.cvtColor(kare_bgr, cv2.COLOR_BGR2GRAY) if kare_bgr.ndim == 3 else kare_bgr
    yuk, gen = gri.shape[:2]
    # Köşelerdeki Camo filigranı veya kenar artefaktları sonucu etkilemesin diye %8 kenar payı bırakılır.
    dy, dx = yuk // 12, gen // 12
    ic = gri[dy : yuk - dy, dx : gen - dx] if (yuk >= 48 and gen >= 48) else gri
    ornek = ic[::2, ::2] if ic.size > 16000 else ic
    tepe = float(ornek.max())
    std = float(ornek.std())
    if tepe <= 14.0 and std <= 2.5:
        return True
    p999 = float(np.percentile(ornek, 99.9))
    return p999 <= 16.0 and std <= 2.5


ZEMIN = (225, 225, 225)   # açık gri masa


# ───────────────────────────── Sanal nesneler ─────────────────────────────

def _altigen(kare, merkez, yaricap, aci, renk):
    noktalar = np.array([
        (merkez[0] + yaricap * math.cos(math.radians(aci + 60 * i)),
         merkez[1] + yaricap * math.sin(math.radians(aci + 60 * i)))
        for i in range(6)
    ], np.int32)
    cv2.fillPoly(kare, [noktalar], renk)
    cv2.polylines(kare, [noktalar], True, tuple(int(c * 0.7) for c in renk), 1, cv2.LINE_AA)


def civata(kare, x, y, aci):
    """Çelik gri: altıgen başlı uzun gövde. Deliksiz, uzun."""
    renk = (150, 150, 150)
    r = math.radians(aci)
    ux, uy = math.cos(r), math.sin(r)
    gov_uzun, gov_kal = 56, 11
    # gövde
    p1 = (x - uy * gov_kal / 2, y + ux * gov_kal / 2)
    p2 = (x + uy * gov_kal / 2, y - ux * gov_kal / 2)
    p3 = (p2[0] + ux * gov_uzun, p2[1] + uy * gov_uzun)
    p4 = (p1[0] + ux * gov_uzun, p1[1] + uy * gov_uzun)
    cv2.fillPoly(kare, [np.array([p1, p2, p3, p4], np.int32)], renk)
    # baş
    _altigen(kare, (x, y), 17, aci, (130, 130, 135))


def somun(kare, x, y, aci):
    """Altın sarısı: altıgen, ortası delik. Kısa ve yuvarlağımsı."""
    renk = (70, 175, 215)   # BGR: sarımsı
    _altigen(kare, (x, y), 22, aci, renk)
    cv2.circle(kare, (int(x), int(y)), 9, ZEMIN, cv2.FILLED)


def rondela(kare, x, y, aci):
    """Gümüş: düz yuvarlak halka."""
    cv2.circle(kare, (int(x), int(y)), 20, (185, 185, 190), cv2.FILLED)
    cv2.circle(kare, (int(x), int(y)), 8, ZEMIN, cv2.FILLED)


def vida(kare, x, y, aci):
    """Koyu gümüş: küçük yuvarlak başlı, ince ve kısa gövde. Civatadan küçük ve ince."""
    r = math.radians(aci)
    ux, uy = math.cos(r), math.sin(r)
    gov_uzun, gov_kal = 34, 5
    p1 = (x - uy * gov_kal / 2, y + ux * gov_kal / 2)
    p2 = (x + uy * gov_kal / 2, y - ux * gov_kal / 2)
    p3 = (p2[0] + ux * gov_uzun, p2[1] + uy * gov_uzun)
    p4 = (p1[0] + ux * gov_uzun, p1[1] + uy * gov_uzun)
    cv2.fillPoly(kare, [np.array([p1, p2, p3, p4], np.int32)], (115, 115, 120))
    cv2.circle(kare, (int(x), int(y)), 8, (95, 95, 100), cv2.FILLED)
    # başın üstündeki tırnak yarığı
    cv2.line(kare, (int(x - uy * 6), int(y + ux * 6)), (int(x + uy * 6), int(y - ux * 6)), (200, 200, 205), 1, cv2.LINE_AA)


NESNE_CIZICILER = {"civata": civata, "somun": somun, "rondela": rondela, "vida": vida}


def sahne_ciz(nesneler: list[dict], tohum: int | None = None, gurultu: float = 3.0) -> np.ndarray:
    """nesneler: [{"tip": "civata", "adet": 3}] — yerleşim tohumdan deterministik türetilir."""
    rastgele = np.random.default_rng(tohum)
    kare = np.full((KARE_YUK, KARE_GEN, 3), ZEMIN, np.uint8)

    yerler: list[tuple[float, float]] = []
    for kayit in nesneler:
        cizici = NESNE_CIZICILER.get(kayit.get("tip", ""))
        if cizici is None:
            continue
        for _ in range(int(kayit.get("adet", 1))):
            # Parçalar birbirine değmesin: önce geniş aralıkla denenir, sahne kalabalıksa aralık daralır
            # (üst üste binen parçalar tek nesne gibi sayılırdı; gerçek masada da aynı sorun vardır).
            yerlesti = False
            for aralik in (90, 80, 70, 62, 55):
                for _deneme in range(150):
                    x = rastgele.uniform(60, KARE_GEN - 60)
                    y = rastgele.uniform(60, KARE_YUK - 60)
                    if all(math.hypot(x - a, y - b) > aralik for a, b in yerler):
                        yerlesti = True
                        break
                if yerlesti:
                    break
            yerler.append((x, y))
            cizici(kare, x, y, rastgele.uniform(0, 360))

    if gurultu > 0:
        kare = np.clip(kare.astype(np.float32) + rastgele.normal(0, gurultu, kare.shape), 0, 255).astype(np.uint8)
    return kare


# ───────────────────────────── Kaynaklar ─────────────────────────────

class SimKaynak:
    ad = "sim"
    sorun = None

    def __init__(self):
        self._nesneler: list[dict] = []
        self._kilit = threading.Lock()
        self._tohum = 7

    def sahne(self, nesneler: list[dict]) -> None:
        with self._kilit:
            self._nesneler = nesneler
            self._tohum += 1

    def son_kare(self) -> np.ndarray | None:
        with self._kilit:
            return sahne_ciz(self._nesneler, tohum=self._tohum)

    def kapat(self) -> None:
        pass


class PushKaynak:
    """
    Tarayıcı kamerası: kareleri tarayıcı gönderir (getUserMedia ile izin alınır, Windows'un masaüstü
    uygulamaları için kamera iznine takılmadan). Servis yalnızca en son gelen kareyi tutar.
    """
    ad = "tarayici"
    BAYAT_SN = 3.0   # bu süredir kare gelmediyse tarayıcı kamerası kapalı sayılır

    def __init__(self):
        self._kare: np.ndarray | None = None
        self._zaman = 0.0
        self._kilit = threading.Lock()

    def kare_ver(self, jpeg: bytes) -> bool:
        """Tarayıcıdan gelen JPEG'i çözer ve son kare olarak saklar."""
        kare = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if kare is None:
            return False
        with self._kilit:
            self._kare = kare
            self._zaman = time.time()
        return True

    @property
    def kare_yasi(self) -> float | None:
        with self._kilit:
            return None if self._kare is None else time.time() - self._zaman

    @property
    def sorun(self) -> str | None:
        yas = self.kare_yasi
        return "bekliyor" if yas is None or yas > self.BAYAT_SN else None

    def son_kare(self) -> np.ndarray | None:
        with self._kilit:
            if self._kare is None or time.time() - self._zaman > self.BAYAT_SN:
                return None
            return self._kare.copy()

    def kapat(self) -> None:
        pass


# Dahili laptop kamerası ve harici USB kamera ayrımı için üretici/isim ipuçları.
_DAHILI_IPUCLARI = (
    "integrated", "built-in", "internal", "facetime", "truevision", "chicony",
    "quanta", "usb hd webcam", "hd webcam", "vid_0408", "vid_13d3", "vid_04f2",
    "vid_5986", "vid_0bda", "vid_30c9",
)
_HARICI_IPUCLARI = (
    "usb2.0", "usb 2.0", "usb camera", "logitech", "c920", "c270", "c922", "brio",
    "lifecam", "elgato", "razer", "external", "harici", "vid_093a", "vid_046d",
    "vid_0c45", "vid_1bcf",
    # Telefon sanal kameraları (Camo, DroidCam, Iriun, EpocCam, OBS Virtual Camera)
    "camo", "reincubate", "droidcam", "iriun", "epoccam", "virtual", "obs", "phone", "telefon",
)


_SANAL_TELEFON_IPUCLARI = (
    "camo", "reincubate", "droidcam", "iriun", "epoccam", "virtual", "obs", "phone", "telefon",
)

_DSHOW_PS_KOMUT = r"""
$code = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public class PtlDShowEnum {
    [ComImport, Guid("29840822-5B84-11D0-BD3B-00A0C911CE86"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface ICreateDevEnum {
        [PreserveSig] int CreateClassEnumerator([In] ref Guid pType, out IEnumMoniker ppEnumMoniker, [In] int dwFlags);
    }
    [ComImport, Guid("55272A00-42CB-11CE-8135-00AA004BB851"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyBag {
        [PreserveSig] int Read([In, MarshalAs(UnmanagedType.LPWStr)] string pszPropName, out object pVar, IntPtr pErrorLog);
        [PreserveSig] int Write([In, MarshalAs(UnmanagedType.LPWStr)] string pszPropName, [In] ref object pVar);
    }
    public static List<string> ListVideoDevices() {
        var list = new List<string>();
        Guid clsidSysDevEnum = new Guid("62BE5D10-60EB-11d0-BD3B-00A0C911CE86");
        Guid clsidVideoInput = new Guid("860BB310-5D01-11D0-BD3B-00A0C911CE86");
        Guid iidPropBag = new Guid("55272A00-42CB-11CE-8135-00AA004BB851");
        Type t = Type.GetTypeFromCLSID(clsidSysDevEnum);
        var devEnum = (ICreateDevEnum)Activator.CreateInstance(t);
        IEnumMoniker enumMon;
        if (devEnum.CreateClassEnumerator(ref clsidVideoInput, out enumMon, 0) != 0 || enumMon == null) return list;
        IMoniker[] mon = new IMoniker[1];
        IntPtr fetched = IntPtr.Zero;
        while (enumMon.Next(1, mon, fetched) == 0) {
            object bagObj;
            mon[0].BindToStorage(null, null, ref iidPropBag, out bagObj);
            var bag = (IPropertyBag)bagObj;
            object val;
            string name = (bag.Read("FriendlyName", out val, IntPtr.Zero) == 0 && val != null) ? val.ToString() : "Unknown";
            list.Add(name);
            Marshal.ReleaseComObject(bag);
            Marshal.ReleaseComObject(mon[0]);
        }
        Marshal.ReleaseComObject(enumMon);
        Marshal.ReleaseComObject(devEnum);
        return list;
    }
}
'@
Add-Type -TypeDefinition $code
@([PtlDShowEnum]::ListVideoDevices()) | ConvertTo-Json -Compress
"""


def _windows_dshow_kameralari() -> list[str]:
    """
    Windows DirectShow CLSID_VideoInputDeviceCategory sırasıyla gerçek video cihaz adlarını döndürür.
    Bu sıra OpenCV cv2.VideoCapture(indeks, cv2.CAP_DSHOW) indeksleriyle birebir aynıdır.
    """
    if not _windows():
        return []
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _DSHOW_PS_KOMUT],
            capture_output=True, text=True, timeout=6.0, check=False,
        )
        ham = (r.stdout or "").strip()
        if not ham:
            return []
        veri = json.loads(ham)
        if isinstance(veri, str):
            return [veri.strip()] if veri.strip() else []
        if isinstance(veri, list):
            return [str(x).strip() for x in veri if str(x).strip()]
        return []
    except Exception:
        return []


def _windows_kamera_cihazlari() -> list[dict]:
    """Windows DirectShow öncelikli, olmazsa PnP üzerinden bağlı kamera adlarını okur."""
    dshow = _windows_dshow_kameralari()
    if dshow:
        return [{"ad": ad, "kimlik": f"dshow:{i}", "dshow": True} for i, ad in enumerate(dshow)]
    if not _windows():
        return []
    komut = (
        "$a = @(Get-PnpDevice -Class Camera,Image -Status OK -ErrorAction SilentlyContinue); "
        "$b = @(Get-PnpDevice -Class Media -Status OK -ErrorAction SilentlyContinue "
        "| Where-Object { $_.FriendlyName -match 'Camo|DroidCam|Iriun|EpocCam|Virtual.*Cam|Webcam' }); "
        "@($a + $b) | Select-Object FriendlyName,InstanceId -Unique | ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", komut],
            capture_output=True, text=True, timeout=4.0, check=False,
        )
        ham = (r.stdout or "").strip()
        if not ham:
            return []
        veri = json.loads(ham)
        if isinstance(veri, dict):
            veri = [veri]
        return [
            {"ad": str(d.get("FriendlyName") or "").strip(), "kimlik": str(d.get("InstanceId") or "").strip(), "dshow": False}
            for d in veri if isinstance(d, dict) and d.get("FriendlyName")
        ]
    except Exception:
        return []


def _harici_mi(ad: str, kimlik: str, indeks: int, toplam: int) -> bool:
    """Kamera adı, VID/PID kimliği ve indeksine göre harici USB kamera olup olmadığını tahmin eder."""
    metin = f"{ad} {kimlik}".lower()
    if any(k in metin for k in _HARICI_IPUCLARI):
        return True
    if any(k in metin for k in _DAHILI_IPUCLARI):
        return False
    # Birden fazla kamera varsa indeks 0 genellikle dahili laptop kamerası, 1+ harici USB kameradır.
    return toplam > 1 and indeks >= 1


def _windows_kamera_ac(indeks: int) -> tuple[cv2.VideoCapture | None, str]:
    """Windows'ta önce DirectShow, açılmazsa Media Foundation ile kamerayı açar."""
    denemeler: list[tuple[int, str]] = []
    if _windows():
        if hasattr(cv2, "CAP_DSHOW"):
            denemeler.append((cv2.CAP_DSHOW, "dshow"))
        if hasattr(cv2, "CAP_MSMF"):
            denemeler.append((cv2.CAP_MSMF, "msmf"))
    else:
        denemeler.append((cv2.CAP_ANY, "any"))

    for arka_uc, ad in denemeler:
        kap = cv2.VideoCapture(indeks, arka_uc)
        if kap is not None and kap.isOpened():
            return kap, ad
        if kap is not None:
            try:
                kap.release()
            except Exception:
                pass
    return None, "yok"


def kameralari_listele(
    en_fazla: int = 6,
    acik_indeksler: dict[int, str] | None = None,
) -> list[dict]:
    """
    Bilgisayara bağlı kullanılabilir kameraları gerçek DirectShow indeksleriyle birebir eşleyerek listeler.

    `acik_indeksler`: hâlihazırda servis tarafından açık tutulan kameralar ({indeks: arka_uc}) —
    tekrar açmaya çalışıp sürücü kilidine takılmamak için doğrudan kullanılabilir sayılır.
    """
    aciklar = acik_indeksler or {}
    cihazlar = _windows_kamera_cihazlari()
    dshow_var = bool(cihazlar and all(d.get("dshow") for d in cihazlar))

    bulunan: list[tuple[int, str]] = []
    ardisik_bos = 0
    ust_sinir = max(en_fazla, (max(aciklar) + 1) if aciklar else 0, len(cihazlar))

    for i in range(min(ust_sinir, AZAMI_KAMERA_INDEKSI)):
        if i in aciklar:
            bulunan.append((i, aciklar[i]))
            ardisik_bos = 0
            continue
        # DirectShow listesi varsa ve indeks o listedeyse, zaten Windows sürücüsü kayıtlıdır;
        # yine de açılabilirliğini doğrulamak için hızlıca kontrol edilir.
        kap, arka_uc = _windows_kamera_ac(i)
        if kap is not None:
            try:
                kap.release()
            except Exception:
                pass
            bulunan.append((i, arka_uc))
            ardisik_bos = 0
        else:
            ardisik_bos += 1
            if ardisik_bos >= 2 and i >= len(cihazlar):
                break

    toplam = len(bulunan)
    sonuc: list[dict] = []
    for sira, (indeks, arka_uc) in enumerate(bulunan):
        if dshow_var and indeks < len(cihazlar):
            # DirectShow COM sırası OpenCV CAP_DSHOW indeksleriyle birebir aynıdır!
            ham_ad = cihazlar[indeks]["ad"]
            kimlik = cihazlar[indeks]["kimlik"]
        elif not dshow_var and len(cihazlar) == toplam and sira < len(cihazlar):
            ham_ad = cihazlar[sira]["ad"]
            kimlik = cihazlar[sira]["kimlik"]
        else:
            ham_ad = f"Kamera {indeks}"
            kimlik = ""
        harici = _harici_mi(ham_ad, kimlik, indeks, toplam)
        sanal_cam = any(k in ham_ad.lower() for k in _SANAL_TELEFON_IPUCLARI)
        etiket = "Sanal / Telefon" if sanal_cam else ("Harici USB" if harici else "Dahili")
        sonuc.append({
            "indeks": indeks,
            "tip": f"kamera:{indeks}",
            "ad": f"{ham_ad} ({etiket})",
            "hamAd": ham_ad,
            "harici": harici,
            "sanalTelefon": sanal_cam,
            "arkaUc": arka_uc,
        })
    return sonuc


def cihaz_adina_gore_indeks(cihaz_adi: str | None, kameralar: list[dict] | None = None) -> int | None:
    """Seçilen kamera cihaz adını (ör. 'Camo') güncel DirectShow indeksine çözümler (sabit indeks varsaymaz)."""
    hedef = (cihaz_adi or "").strip().lower()
    if not hedef:
        return None
    if kameralar is not None:
        for k in kameralar:
            if str(k.get("hamAd") or "").strip().lower() == hedef:
                return int(k["indeks"])
        for k in kameralar:
            if hedef in str(k.get("hamAd") or "").strip().lower():
                return int(k["indeks"])
        return None
    dshow = _windows_dshow_kameralari()
    for i, ad in enumerate(dshow):
        if ad.strip().lower() == hedef:
            return i
    for i, ad in enumerate(dshow):
        if hedef in ad.strip().lower():
            return i
    return None


def varsayilan_kamera_indeksi(kameralar: list[dict] | None = None) -> int | None:
    """
    Varsayılan kamera seçimi: önce telefon/sanal kamera (Camo vb.), sonra harici USB kamera.
    Laptopun dahili ön kamerasını asla varsayılan olarak seçmez (yoksa None döner).
    """
    liste = kameralari_listele() if kameralar is None else kameralar
    for k in liste:
        if k.get("sanalTelefon") or any(p in str(k.get("hamAd") or "").lower() for p in _SANAL_TELEFON_IPUCLARI):
            return int(k["indeks"])
    for k in liste:
        if k.get("harici"):
            return int(k["indeks"])
    return None


class KameraKaynak:
    """Gerçek kamera: arka planda sürekli okur, bağlantı koparsa otomatik yeniden bağlanır."""

    def __init__(
        self,
        indeks: int = 0,
        *,
        cihaz_adi: str | None = None,
        kopma_esigi: int = KAMERA_KOPMA_ESIGI,
        yeniden_baglanma_sn: float = 2.0,
        okuma_hata_bekleme_sn: float = 0.2,
        donuk_yeniden_baglan_sn: float = DONUK_YENIDEN_BAGLAN_SN,
        siyah_yeniden_baglan_sn: float = SIYAH_YENIDEN_BAGLAN_SN,
    ):
        if isinstance(indeks, bool) or not isinstance(indeks, int) or indeks < 0 or indeks > AZAMI_KAMERA_INDEKSI:
            raise ValueError(f"Kamera indeksi 0–{AZAMI_KAMERA_INDEKSI} aralığında tam sayı olmalıdır.")
        self.ad = f"kamera:{indeks}"
        self.cihaz_adi = (cihaz_adi or "").strip() or None
        self._indeks = indeks
        self._kopma_esigi = max(1, int(kopma_esigi))
        self._yeniden_baglanma_sn = max(0.0, float(yeniden_baglanma_sn))
        self._okuma_hata_bekleme_sn = max(0.0, float(okuma_hata_bekleme_sn))
        self._donuk_yeniden_baglan_sn = max(0.0, float(donuk_yeniden_baglan_sn))
        self._siyah_yeniden_baglan_sn = max(0.0, float(siyah_yeniden_baglan_sn))
        self._kare: np.ndarray | None = None
        self._ozetler: list[int] = []
        self._ardisik_siyah = 0
        self._siyah_baslangic: float | None = None
        self._donuk_baslangic: float | None = None
        self._kilit = threading.Lock()
        self._dur_olayi = threading.Event()
        self._calisiyor = True
        self._acik = False
        self._kopuk = False
        self.arka_uc = "yok"
        self._kap = self._ac()
        self._is_parcacigi = threading.Thread(target=self._oku, daemon=True)
        self._is_parcacigi.start()

    @property
    def acik(self) -> bool:
        with self._kilit:
            return self._acik

    @property
    def sorun(self) -> str | None:
        """Bağlantı koptuysa 'kopuk', geçersiz siyah kare geliyorsa 'siyah_kare', donuksa 'donuk', sağlıklıysa None."""
        with self._kilit:
            if self._kopuk and not self._acik:
                return "kopuk"
            if self._ardisik_siyah >= SIYAH_KARE_ESIGI:
                return "siyah_kare"
            return "donuk" if kareler_donuk(self._ozetler) else None

    def _ac(self):
        # Windows'ta DirectShow öncelikli, açılmazsa Media Foundation geri dönüşü; diğer sistemlerde CAP_ANY.
        if _windows():
            kap, arka_uc = _windows_kamera_ac(self._indeks)
        else:
            kap = cv2.VideoCapture(self._indeks, cv2.CAP_ANY)
            arka_uc = "any" if (kap is not None and kap.isOpened()) else "yok"
        acik = bool(kap is not None and kap.isOpened())
        if acik:
            kap.set(cv2.CAP_PROP_FRAME_WIDTH, KARE_GEN)
            kap.set(cv2.CAP_PROP_FRAME_HEIGHT, KARE_YUK)
        with self._kilit:
            self._acik = acik
            if acik:
                self._kopuk = False
            self.arka_uc = arka_uc
        return kap

    def _yeniden_baglan(self) -> None:
        """Mevcut yakalama nesnesini serbest bırakır, bekler ve aynı cihaz adını koruyarak yeniden açar."""
        with self._kilit:
            self._acik = False
            self._kopuk = True
            self._kare = None
            self._ozetler.clear()
            self._ardisik_siyah = 0
            self._siyah_baslangic = None
            self._donuk_baslangic = None
        if self._kap is not None:
            try:
                self._kap.release()
            except Exception:
                pass
        if self._dur_olayi.wait(self._yeniden_baglanma_sn):
            return
        if not self._calisiyor:
            return
        # Cihaz adı biliniyorsa (ör. 'Camo') güncel DirectShow indeksini yeniden çöz;
        # cihaz geçici olarak kaybolduysa başka kameraya (özellikle dahili ön kameraya) geçme!
        if self.cihaz_adi and _windows():
            dshow = _windows_dshow_kameralari()
            if dshow:
                guncel = cihaz_adina_gore_indeks(
                    self.cihaz_adi,
                    [{"indeks": i, "hamAd": ad} for i, ad in enumerate(dshow)],
                )
                if guncel is None:
                    log.warning("Seçili kamera cihazı '%s' şu an bağlı değil; tekrar bekleniyor.", self.cihaz_adi)
                    self._kap = None
                    return
                if guncel != self._indeks:
                    log.info("Kamera '%s' yeni indekse taşındı: %d -> %d", self.cihaz_adi, self._indeks, guncel)
                    self._indeks = guncel
                    self.ad = f"kamera:{guncel}"
        self._kap = self._ac()

    def _oku(self):
        ardisik_hata = 0
        while self._calisiyor:
            if self._kap is None or not self._kap.isOpened():
                ardisik_hata = 0
                self._yeniden_baglan()
                continue
            try:
                ok, kare = self._kap.read()
            except Exception:
                ok, kare = False, None
            if ok and kare is not None:
                ardisik_hata = 0
                simdi = time.monotonic()
                siyah_mi = kare_gecersiz_siyah_mi(kare)
                # Seyrek örneklenmiş piksellerin özeti: donuk görüntü tespiti için yeterli ve ucuz.
                ozet = hash(kare[::16, ::16].tobytes())
                yeniden_baglan_nedeni: str | None = None
                with self._kilit:
                    self._acik = True
                    self._kare = kare
                    self._ozetler = (self._ozetler + [ozet])[-DONUK_KARE_SAYISI:]
                    if siyah_mi:
                        self._ardisik_siyah += 1
                        if self._siyah_baslangic is None:
                            self._siyah_baslangic = simdi
                        elif (
                            self._siyah_yeniden_baglan_sn > 0
                            and simdi - self._siyah_baslangic >= self._siyah_yeniden_baglan_sn
                        ):
                            yeniden_baglan_nedeni = "siyah_kare"
                    else:
                        self._ardisik_siyah = 0
                        self._siyah_baslangic = None

                    if kareler_donuk(self._ozetler):
                        if self._donuk_baslangic is None:
                            self._donuk_baslangic = simdi
                        elif (
                            yeniden_baglan_nedeni is None
                            and self._donuk_yeniden_baglan_sn > 0
                            and simdi - self._donuk_baslangic >= self._donuk_yeniden_baglan_sn
                        ):
                            yeniden_baglan_nedeni = "donuk"
                    else:
                        self._donuk_baslangic = None

                if yeniden_baglan_nedeni is not None:
                    log.warning(
                        "%s görüntüsü uzun süredir geçersiz (%s); Camo/USB bağlantısı yeniden kuruluyor.",
                        self.ad, yeniden_baglan_nedeni,
                    )
                    self._yeniden_baglan()
            else:
                ardisik_hata += 1
                with self._kilit:
                    self._acik = False
                if ardisik_hata >= self._kopma_esigi:
                    log.warning("%s bağlantısı koptu (%d başarısız okuma); yeniden bağlanılıyor.",
                                self.ad, ardisik_hata)
                    ardisik_hata = 0
                    self._yeniden_baglan()
                else:
                    self._dur_olayi.wait(self._okuma_hata_bekleme_sn)

    def son_kare(self) -> np.ndarray | None:
        with self._kilit:
            return None if self._kare is None else self._kare.copy()

    def kapat(self) -> None:
        self._calisiyor = False
        self._dur_olayi.set()
        if self._is_parcacigi.is_alive() and threading.current_thread() is not self._is_parcacigi:
            self._is_parcacigi.join(timeout=1.5)
        if self._kap is not None:
            try:
                self._kap.release()
            except Exception:
                pass


def _windows() -> bool:
    import sys
    return sys.platform.startswith("win")


def kaynak_sec(istek: str | None, cihaz_adi: str | None = None):
    """
    'kamera:N', 'sim', 'tarayici' veya boş.
    - Seçili cihaz adı varsa (ör. 'Camo') güncel DirectShow indeksine çözümlenir.
    - Camo / harici kamera koptuğunda asla laptopun dahili ön kamerasına (kamera:0) sessizce geçmez.
    - Varsayılan olarak Camo / harici USB tercih edilir; yoksa sanal sahneye düşülür.
    """
    istek = (istek or "").strip().lower()
    if istek == "sim":
        return SimKaynak()
    if istek == "tarayici":
        return PushKaynak()

    kameralar = kameralari_listele()
    cozulen_ad = (cihaz_adi or "").strip() or None
    indeks: int | None = None
    acik_secim = False

    if cozulen_ad:
        acik_secim = True
        indeks = cihaz_adina_gore_indeks(cozulen_ad, kameralar)
        if indeks is None and istek.startswith("kamera:"):
            try:
                indeks = kamera_indeksi_coz(istek)
            except ValueError:
                indeks = None
    elif istek.startswith("kamera:"):
        acik_secim = True
        try:
            indeks = kamera_indeksi_coz(istek)
        except ValueError as hata:
            log.warning("Geçersiz VISION_KAYNAK=%r (%s); sanal sahneye düşülüyor.", istek, hata)
            return SimKaynak()
        for k in kameralar:
            if int(k["indeks"]) == indeks:
                cozulen_ad = str(k.get("hamAd") or "").strip() or None
                break
    elif istek:
        log.warning("Bilinmeyen VISION_KAYNAK=%r; sanal sahneye düşülüyor.", istek)
        return SimKaynak()
    else:
        # Varsayılan: Camo / telefon sanal kamerası veya harici USB kamera; dahili laptop kamerası değil!
        indeks = varsayilan_kamera_indeksi(kameralar)
        if indeks is not None:
            for k in kameralar:
                if int(k["indeks"]) == indeks:
                    cozulen_ad = str(k.get("hamAd") or "").strip() or None
                    break

    if indeks is None:
        return SimKaynak()

    kamera = KameraKaynak(indeks, cihaz_adi=cozulen_ad)
    time.sleep(1.0)
    if kamera.acik or acik_secim:
        # Açıkça seçilen kamera (ör. Camo) geçici olarak kopuksa bile dahili ön kameraya geçme;
        # aynı cihaz adıyla otomatik yeniden bağlanmayı sürdür.
        return kamera

    kamera.kapat()
    return SimKaynak()
