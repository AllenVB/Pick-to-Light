"""
Model doğrulama ve metrik hesaplama betiği (Accuracy, Precision, Recall, F1, Adet Doğruluğu, FPS).

Hem mevcut OpenCV hattını hem de eğitilmiş bir YOLO (.onnx / .pt) modelini aynı
YOLO-seg etiketli veri seti üzerinde değerlendirebilir. Sentetik ve gerçek veri setleri
çıktıda açıkça etiketlenir ve birbirine karıştırılmaz.

Kullanım (vision klasöründe):
    python yolo/dogrula.py --veri-dizini yolo/dataset_sentetik --bolum test --kaynak-tipi SENTETIK
    python yolo/dogrula.py --veri-dizini yolo/dataset_gercek --bolum test --kaynak-tipi GERCEK --model yolo/best.onnx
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


def degerlendir(
    veri_dizini: Path,
    bolum: str = "test",
    *,
    model_yolu: str | None = None,
    depo: tanima.ProfilDeposu | None = None,
    min_guven: float = 0.5,
    iou_esik: float = 0.35,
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

    for yol in goruntuler:
        kare = cv2.imread(str(yol), cv2.IMREAD_COLOR)
        if kare is None:
            continue
        yuk, gen = kare.shape[:2]
        gercek = _etiket_oku(lbl_dir / f"{yol.stem}.txt", gen, yuk)

        t0 = time.perf_counter()
        tespitler = hibrit.tani(kare, depo, min_guven=min_guven)
        sureler_ms.append((time.perf_counter() - t0) * 1000.0)
        taninan = [t for t in tespitler if t.urun_id is not None and t.guven >= min_guven]

        # IoU eşleştirme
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
            else:
                fp += 1
        fn += len(gercek) - len(eslesen_g)

        g_say = {}
        for guid, _ in gercek:
            g_say[guid] = g_say.get(guid, 0) + 1
        t_say = {}
        for t in taninan:
            t_say[t.urun_id] = t_say.get(t.urun_id, 0) + 1
        if g_say == t_say:
            tam_adet_dogru += 1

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
