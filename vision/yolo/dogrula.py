"""
Model doğrulama ve metrik hesaplama betiği (mAP@0.50, Accuracy, Precision, Recall, F1, Adet Doğruluğu, FPS).

Hem mevcut OpenCV hattını hem de eğitilmiş bir YOLO11-seg (.onnx / .pt) modelini aynı
YOLO-seg etiketli veri seti üzerinde değerlendirir. Sentetik ve gerçek veri setleri
çıktıda açıkça etiketlenir ve birbirine karıştırılmaz.

Kullanım (vision klasöründe):
    python yolo/dogrula.py --veri-dizini yolo/dataset_bolunmus --bolum test --kaynak-tipi GERCEK --model yolo/runs/pick_to_light/weights/best.onnx
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import kaynak
import tanima
import yolo_hibrit

SINIF_TO_URUN_ID = {0: 1, 1: 2, 2: 4, 3: 3}
URUN_ID_TO_AD = {1: "civata", 2: "somun", 4: "vida", 3: "rondela"}


def _etiket_oku(txt_yolu: Path, gen: int, yuk: int) -> list[tuple[int, tuple[int, int, int, int]]]:
    if not txt_yolu.is_file():
        return []
    sonuc = []
    for satir in txt_yolu.read_text(encoding="utf-8").splitlines():
        parcalar = satir.strip().split()
        if len(parcalar) < 7:
            continue
        cid = int(parcalar[0])
        uid = SINIF_TO_URUN_ID.get(cid)
        if uid is None:
            continue
        koord = [float(v) for v in parcalar[1:]]
        xs = [koord[i] * gen for i in range(0, len(koord) - 1, 2)]
        ys = [koord[i + 1] * yuk for i in range(0, len(koord) - 1, 2)]
        x0, y0 = int(round(min(xs))), int(round(min(ys)))
        x1, y1 = int(round(max(xs))), int(round(max(ys)))
        sonuc.append((uid, (x0, y0, max(x1 - x0, 1), max(y1 - y0, 1))))
    return sonuc


def _ap_hesapla(tahminler: list[tuple[float, int]], toplam_gercek: int) -> float:
    """Güven sırasına göre 101-noktalı sürekli interpolasyonlu AP@IoU hesabı."""
    if toplam_gercek <= 0 or not tahminler:
        return 0.0
    sirali = sorted(tahminler, key=lambda x: x[0], reverse=True)
    tp_k = np.cumsum([t for _, t in sirali], dtype=np.float64)
    fp_k = np.cumsum([1 - t for _, t in sirali], dtype=np.float64)
    rec = tp_k / float(toplam_gercek)
    prec = tp_k / np.maximum(tp_k + fp_k, 1e-9)
    mrec = np.concatenate(([0.0], rec, [1.0]))
    mpre = np.concatenate(([0.0], prec, [0.0]))
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    idx = np.where(mrec[1:] != mrec[:-1])[0]
    return float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))


def degerlendir(
    veri_dizini: Path,
    bolum: str = "test",
    *,
    model_yolu: str | None = None,
    depo: tanima.ProfilDeposu | None = None,
    min_guven: float = 0.5,
    iou_esik: float = 0.50,
    kaynak_tipi: str = "SENTETIK",
) -> dict:
    img_dir = veri_dizini / "images" / bolum
    lbl_dir = veri_dizini / "labels" / bolum
    goruntuler = sorted(list(img_dir.glob("*.jpg")) + list(img_dir.glob("*.png")))
    if not goruntuler:
        raise FileNotFoundError(f"Görüntü bulunamadı: {img_dir}")

    hibrit = yolo_hibrit.HibritTanima(model_yolu)
    if depo is None:
        depo = tanima.ProfilDeposu(None)
        for uid, tip in ((1, "civata"), (2, "somun"), (3, "rondela"), (4, "vida")):
            for t in range(4):
                depo.ekle(uid, tip.capitalize(), tanima.ogretme_ornekleri(
                    kaynak.sahne_ciz([{"tip": tip, "adet": 2}], tohum=100 + t),
                ))

    tp = fp = fn = 0
    tam_adet_dogru = 0
    sureler_ms: list[float] = []
    sinif_tahmin: dict[int, list[tuple[float, int]]] = {}
    sinif_gercek: dict[int, int] = {}

    for yol in goruntuler:
        kare = cv2.imread(str(yol), cv2.IMREAD_COLOR)
        if kare is None:
            continue
        yuk, gen = kare.shape[:2]
        gercek = _etiket_oku(lbl_dir / f"{yol.stem}.txt", gen, yuk)
        for guid, _ in gercek:
            sinif_gercek[guid] = sinif_gercek.get(guid, 0) + 1

        t0 = time.perf_counter()
        tespitler = hibrit.tani(kare, depo, min_guven=min_guven)
        sureler_ms.append((time.perf_counter() - t0) * 1000.0)
        taninan = sorted(
            [t for t in tespitler if t.urun_id is not None and t.guven >= min_guven],
            key=lambda x: x.guven, reverse=True,
        )

        eslesen_g: set[int] = set()
        for t in taninan:
            en_iyi_i = -1
            en_iyi_iou = iou_esik
            for gi, (guid, gkutu) in enumerate(gercek):
                if gi in eslesen_g or guid != t.urun_id:
                    continue
                iou = tanima.kutu_iou(t.kutu, gkutu)
                if iou >= en_iyi_iou:
                    en_iyi_iou = iou
                    en_iyi_i = gi
            if en_iyi_i >= 0:
                eslesen_g.add(en_iyi_i)
                tp += 1
                sinif_tahmin.setdefault(int(t.urun_id), []).append((float(t.guven), 1))
            else:
                fp += 1
                sinif_tahmin.setdefault(int(t.urun_id), []).append((float(t.guven), 0))
        fn += len(gercek) - len(eslesen_g)

        g_say: dict[int, int] = {}
        for guid, _ in gercek:
            g_say[guid] = g_say.get(guid, 0) + 1
        t_say: dict[int, int] = {}
        for t in taninan:
            t_say[int(t.urun_id)] = t_say.get(int(t.urun_id), 0) + 1
        if g_say == t_say:
            tam_adet_dogru += 1

    ap_siniflar = {
        URUN_ID_TO_AD.get(uid, str(uid)): round(_ap_hesapla(sinif_tahmin.get(uid, []), adet), 4)
        for uid, adet in sorted(sinif_gercek.items()) if adet > 0
    }
    map50 = float(np.mean(list(ap_siniflar.values()))) if ap_siniflar else 0.0

    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
    accuracy = tp / (tp + fp + fn) if (tp + fp + fn) > 0 else 0.0
    adet_dogruluk = tam_adet_dogru / len(sureler_ms) if sureler_ms else 0.0
    ort_ms = float(np.mean(sureler_ms)) if sureler_ms else 0.0

    return {
        "kaynakTipi": kaynak_tipi,
        "hibritDurum": hibrit.durum(),
        "goruntuSayisi": len(sureler_ms),
        "tp": tp, "fp": fp, "fn": fn,
        "mAP50": round(map50, 4),
        "sinifAP50": ap_siniflar,
        "accuracy": round(accuracy, 4),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "adetDogrulugu": round(adet_dogruluk, 4),
        "ortIslemMs": round(ort_ms, 2),
        "fps": round(1000.0 / ort_ms, 1) if ort_ms > 0 else 0.0,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--veri-dizini", required=True)
    ap.add_argument("--bolum", default="test")
    ap.add_argument("--model", default=None)
    ap.add_argument("--kaynak-tipi", default="SENTETIK", choices=["SENTETIK", "GERCEK"])
    arg = ap.parse_args()
    r = degerlendir(Path(arg.veri_dizini), arg.bolum, model_yolu=arg.model, kaynak_tipi=arg.kaynak_tipi)
    print(json.dumps(r, ensure_ascii=False, indent=1))
