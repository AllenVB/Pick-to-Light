"""
YOLO Instance Segmentation (YOLOv8n-seg / YOLO11n-seg) eğitim ve CPU ONNX dışa aktarım betiği.

Ön koşul:
    pip install ultralytics

Kullanım (vision klasöründe):
    python yolo/egit.py --veri yolo/dataset/dataset.yaml --epochs 80 --device cpu

Çıktı:
    Eğitilmiş `.pt` ağırlığı ve CPU üzerinde hızlı çalışan `.onnx` modeli üretilir.
    Canlı serviste etkinleştirmek için:
        VISION_YOLO_MODEL=yolo/runs/pick_to_light/weights/best.onnx
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description="Pick-to-Light YOLO-seg eğitim betiği")
    ap.add_argument("--veri", default="yolo/dataset.yaml", help="YOLO dataset.yaml yolu")
    ap.add_argument("--temel-model", default="yolov8n-seg.pt", help="Önceden eğitilmiş temel model")
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--device", default="cpu", help="cpu veya 0 (CUDA GPU)")
    ap.add_argument("--cikti-ad", default="pick_to_light")
    ap.add_argument("--onnx", action="store_true", default=True, help="Eğitim sonrası CPU ONNX dışa aktar")
    arg = ap.parse_args()

    veri_yolu = Path(arg.veri)
    if not veri_yolu.is_file():
        print(f"HATA: Veri seti yapılandırması bulunamadı: {veri_yolu}", file=sys.stderr)
        return 2

    try:
        from ultralytics import YOLO
    except ImportError:
        print("HATA: 'ultralytics' paketi kurulu değil. Kurulum: pip install ultralytics", file=sys.stderr)
        return 3

    model = YOLO(arg.temel_model)
    # Metal parça ve üst üste dizilim için uygun veri artırma ayarları:
    # 360° dönüş (degrees=180), yatay/dikey çevirme, ışık/parlaklık varyasyonu ve copy-paste (üst üste).
    sonuc = model.train(
        data=str(veri_yolu),
        epochs=arg.epochs,
        imgsz=arg.imgsz,
        batch=arg.batch,
        device=arg.device,
        project="yolo/runs",
        name=arg.cikti_ad,
        degrees=180.0,
        translate=0.1,
        scale=0.35,
        fliplr=0.5,
        flipud=0.5,
        hsv_h=0.015,
        hsv_s=0.45,
        hsv_v=0.45,
        mosaic=0.8,
        copy_paste=0.35,
        patience=20,
    )
    en_iyi = Path(sonuc.save_dir) / "weights" / "best.pt"
    print(f"Eğitim tamamlandı. En iyi ağırlık: {en_iyi}")

    if arg.onnx and en_iyi.is_file():
        export_model = YOLO(str(en_iyi))
        onnx_yolu = export_model.export(format="onnx", imgsz=arg.imgsz, opset=12, simplify=True)
        print(f"CPU ONNX modeli üretildi: {onnx_yolu}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
