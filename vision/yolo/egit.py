"""
YOLO11n-seg Instance Segmentation eğitim ve CPU ONNX dışa aktarım betiği.

Donanım uyumu (Intel i7-10750H + 16 GB RAM + GTX 1650 4 GB):
- CUDA sürücüsü PyTorch ile uyumluysa GPU'da (`batch=8, imgsz=640`), değilse otomatik
  olarak CPU'da (`batch=4, workers=2`) çalışır.
- Eğitim sonrası `best.onnx` (opset=12) üretilir; canlı serviste `onnxruntime` ile
  CPU üzerinde ~20–35 ms/kare hızında çalışır ve `POST /yolo/model` ile anında yüklenebilir.

Kullanım (vision klasöründe):
    pip install ultralytics
    python yolo/bolumle.py --kaynak yolo/dataset_gercek --cikti yolo/dataset_bolunmus
    python yolo/egit.py --veri yolo/dataset_bolunmus/dataset.yaml --epochs 80
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _otomatik_cihaz() -> tuple[str, int]:
    try:
        import torch
        if torch.cuda.is_available():
            return "0", 8
    except Exception:
        pass
    return "cpu", 4


def main() -> int:
    ap = argparse.ArgumentParser(description="Pick-to-Light YOLO11n-seg eğitim betiği")
    ap.add_argument("--veri", default="yolo/dataset_bolunmus/dataset.yaml", help="YOLO dataset.yaml yolu")
    ap.add_argument("--temel-model", default="yolo11n-seg.pt", help="Hafif YOLO11n-seg temel modeli")
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=0, help="0 = donanıma göre otomatik (GPU:8, CPU:4)")
    ap.add_argument("--device", default="auto", help="auto | cpu | 0")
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

    oto_cihaz, oto_batch = _otomatik_cihaz()
    cihaz = oto_cihaz if arg.device == "auto" else arg.device
    batch = oto_batch if arg.batch <= 0 else arg.batch
    print(f"Eğitim başlıyor: model={arg.temel_model}, cihaz={cihaz}, batch={batch}, imgsz={arg.imgsz}")

    model = YOLO(arg.temel_model)
    # Üst üste duran metal parçalar için özel veri artırma:
    # 360° dönüş (degrees=180), dikey/yatay çevirme, ışık/zemin parlaklık değişimi ve copy_paste=0.45.
    sonuc = model.train(
        data=str(veri_yolu),
        epochs=arg.epochs,
        imgsz=arg.imgsz,
        batch=batch,
        workers=2,
        device=cihaz,
        project="yolo/runs",
        name=arg.cikti_ad,
        degrees=180.0,
        translate=0.12,
        scale=0.40,
        fliplr=0.5,
        flipud=0.5,
        hsv_h=0.015,
        hsv_s=0.45,
        hsv_v=0.45,
        mosaic=0.85,
        copy_paste=0.45,
        patience=25,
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
