"""
Hibrit OpenCV + YOLO Instance Segmentation tanıma katmanı (CPU uyumlu).

Çalışma mantığı:
- `VISION_YOLO_MODEL` ortam değişkeniyle geçerli bir `.onnx` veya `.pt` YOLO-seg modeli
  verilirse yüklenir ve CPU üzerinde çalıştırılır (`onnxruntime` veya `ultralytics`).
- Model dosyası yoksa, ortam değişkeni boşsa veya yükleme başarısız olursa sistem
  otomatik ve kesintisiz olarak mevcut OpenCV (`tanima.tani`) hattıyla devam eder.
- Eğitilmemiş model asla varsayılan olarak etkinleştirilmez veya başarılı gösterilmez.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np

import tanima

log = logging.getLogger(__name__)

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
                idx = int(k)
                uid = int(v["urunId"])
                ad = str(v["ad"])
                sonuc[idx] = (uid, ad)
            except (KeyError, TypeError, ValueError):
                continue
    return sonuc or dict(VARSAYILAN_SINIFLAR)


class HibritTanima:
    """
    OpenCV ve (varsa) YOLO Instance Segmentation modelini birleştiren hibrit tanıyıcı.

    Model bulunmadığında yalnızca OpenCV çalışır ve ek bellek/CPU yükü oluşturmaz.
    """

    def __init__(
        self,
        model_yolu: str | Path | None = None,
        *,
        sinif_haritasi: dict[int, tuple[int, str]] | None = None,
        giris_boyutu: int = 640,
        iou_esik: float = 0.55,
    ):
        yol_str = str(model_yolu) if model_yolu is not None else os.environ.get("VISION_YOLO_MODEL", "").strip()
        self.model_yolu: Path | None = Path(yol_str) if yol_str else None
        self.sinif_haritasi = sinif_haritasi if sinif_haritasi is not None else _sinif_haritasi_yukle()
        self.giris_boyutu = int(giris_boyutu)
        self.iou_esik = float(iou_esik)
        self._arka_uc: str = "opencv"
        self._model = None
        self._hata: str | None = None
        self._yukle()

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
                log.info("YOLO ONNX modeli CPU üzerinde yüklendi: %s", self.model_yolu)
            except Exception as hata:
                self._hata = f"ONNX yükleme hatası: {hata}"
                log.warning("YOLO ONNX yüklenemedi (%s); OpenCV kullanılacak.", hata)
        elif uzanti == ".pt":
            try:
                from ultralytics import YOLO
                self._model = YOLO(str(self.model_yolu))
                self._arka_uc = "ultralytics"
                log.info("YOLO PyTorch modeli yüklendi: %s", self.model_yolu)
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
            "yoloAktif": self.yolo_aktif,
            "arkaUc": self._arka_uc,
            "modelYolu": None if self.model_yolu is None else str(self.model_yolu),
            "egitimDurumu": "yuklu" if self.yolo_aktif else "model_yok",
            "hata": self._hata,
        }

    def _yolo_ultralytics_tani(self, kare_bgr: np.ndarray, min_guven: float) -> list[tanima.Tespit]:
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
        maskeler = r.masks.data.cpu().numpy() if getattr(r, "masks", None) is not None else None
        for i in range(len(xyxy)):
            x0, y0, x1, y1 = [int(round(v)) for v in xyxy[i]]
            w, h = max(x1 - x0, 1), max(y1 - y0, 1)
            guven = float(confs[i])
            alan = float(np.count_nonzero(maskeler[i] > 0.5)) if maskeler is not None and i < len(maskeler) else float(w * h)
            eslesen = self.sinif_haritasi.get(int(clss[i]))
            if eslesen is None or guven < min_guven:
                tespitler.append(tanima.Tespit(
                    None, None, guven, (x0, y0, w, h), alan,
                    durum="bilinmiyor", uyarilar=tanima._uyari_uret("bilinmiyor"),
                ))
            else:
                uid, ad = eslesen
                tespitler.append(tanima.Tespit(uid, ad, guven, (x0, y0, w, h), alan, durum="tanindi"))
        return tanima._tekrar_tespitleri_ele(tespitler)

    def _yolo_onnx_tani(self, kare_bgr: np.ndarray, min_guven: float) -> list[tanima.Tespit]:
        """Standart YOLOv8/YOLO11-seg ONNX (1, 4+C+32, N) CPU çıkarımı."""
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
        det = ciktilar[0][0]   # (4 + C [+ 32], N)
        if det.ndim != 2 or det.shape[0] < 5:
            return []
        det = det.T
        n_sinif = len(self.sinif_haritasi)
        sinif_skor = det[:, 4:4 + n_sinif]
        sinif_id = np.argmax(sinif_skor, axis=1)
        guvenler = sinif_skor[np.arange(len(det)), sinif_id]
        sec = guvenler >= max(min_guven, 0.25)
        if not np.any(sec):
            return []

        kutular_ham = det[sec, :4]
        sinif_id = sinif_id[sec]
        guvenler = guvenler[sec]
        tespitler: list[tanima.Tespit] = []
        for (cx, cy, bw, bh), cid, g in zip(kutular_ham, sinif_id, guvenler):
            x0 = int(round((cx - bw / 2.0 - pad_x) / olcek))
            y0 = int(round((cy - bh / 2.0 - pad_y) / olcek))
            w = max(int(round(bw / olcek)), 1)
            h = max(int(round(bh / olcek)), 1)
            x0, y0 = max(0, x0), max(0, y0)
            eslesen = self.sinif_haritasi.get(int(cid))
            if eslesen is None or float(g) < min_guven:
                tespitler.append(tanima.Tespit(
                    None, None, float(g), (x0, y0, w, h), float(w * h),
                    durum="bilinmiyor", uyarilar=tanima._uyari_uret("bilinmiyor"),
                ))
            else:
                uid, ad = eslesen
                tespitler.append(tanima.Tespit(uid, ad, float(g), (x0, y0, w, h), float(w * h), durum="tanindi"))
        return tanima._tekrar_tespitleri_ele(tespitler)

    def tani(
        self,
        kare_bgr: np.ndarray,
        depo: tanima.ProfilDeposu,
        min_guven: float = 0.5,
        zemin_bgr: np.ndarray | None = None,
    ) -> list[tanima.Tespit]:
        """
        Model yüklüyse YOLO-seg ile tanır; üst üste/belirsiz durumda veya model yoksa
        OpenCV (`tanima.tani`) hattına güvenli geri dönüş yapar.
        """
        if not self.yolo_aktif:
            return tanima.tani(kare_bgr, depo, min_guven=min_guven, zemin_bgr=zemin_bgr)
        try:
            if self._arka_uc == "ultralytics":
                yolo_t = self._yolo_ultralytics_tani(kare_bgr, min_guven)
            else:
                yolo_t = self._yolo_onnx_tani(kare_bgr, min_guven)
            if yolo_t:
                return yolo_t
        except Exception as hata:
            log.warning("YOLO çıkarımı başarısız (%s); OpenCV geri dönüşü kullanılıyor.", hata)
        return tanima.tani(kare_bgr, depo, min_guven=min_guven, zemin_bgr=zemin_bgr)
