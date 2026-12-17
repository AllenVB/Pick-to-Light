# Pick-to-Light — YOLO Instance Segmentation Hibrit Modülü

Bu klasör, klasik OpenCV yöntemlerinin fiziksel olarak üst üste binmiş ve aynı metal rengindeki parçalarda (ör. çelik gri civata üstünde çelik gri somun, çapraz iki civata, vida üstünde rondela) sınırlarına ulaştığı senaryolar için **YOLO Instance Segmentation** entegrasyon altyapısını içerir.

> **Önemli:** Proje deposunda henüz gerçek kamera ile çekilmiş ve etiketlenmiş bir veri seti bulunmamaktadır. Bu nedenle eğitilmiş bir YOLO modeli depoya dahil edilmemiştir. Model dosyası sağlanmadığında sistem otomatik olarak gelişmiş OpenCV hattıyla (`vision/tanima.py`) kesintisiz çalışmaya devam eder.

## 1. Veri Seti Klasör Yapısı

```text
vision/yolo/dataset/
├── dataset.yaml
├── images/
│   ├── train/   # %75 eğitim görüntüleri (.jpg / .png)
│   ├── val/     # %15 doğrulama görüntüleri
│   └── test/    # %15 bağımsız test görüntüleri (eğitimde hiç görülmemiş)
└── labels/
    ├── train/   # Her görüntü için aynı isimli .txt poligon etiketi
    ├── val/
    └── test/
```

## 2. Etiketleme Formatı (YOLO-seg Poligon)

Her `.txt` dosyasında her nesne örneği (instance) bir satırdır:

```text
<sinif_id> <x1> <y1> <x2> <y2> <x3> <y3> ...
```

- Koordinatlar görüntü genişliğine (`x`) ve yüksekliğine (`y`) göre `0.0–1.0` aralığında normalize edilir.
- Sınıf eşlemesi (`dataset.yaml` ile birebir aynı):
  - `0`: `civata`
  - `1`: `somun`
  - `2`: `vida`
  - `3`: `rondela`
- Üst üste gelen parçalarda yalnızca kamerada **görünür** kısım (visible mask) etiketlenmelidir.
- Etiketleme araçları: **Roboflow**, **CVAT** veya **Label Studio** ("YOLOv8 Segmentation" dışa aktarımı).

## 3. Gerçek Kamera Veri Toplama Planı

Gerçek ortamda yüksek doğruluk için önerilen asgari veri seti (**toplam ~600–900 gerçek fotoğraf**):

| Senaryo | Parçalar | Açılar / Düzen | Önerilen Adet |
| --- | --- | --- | --- |
| Tekli parçalar | Civata, somun, vida, rondela (her biri ayrı) | 0°, 45°, 90°, 135°, yatay ve dik duruş, farklı boyutlar | 120 (tür başına 30) |
| Ayrı duran çoklu | 2–6 karışık parça | Farklı konumlar ve açılar | 100 |
| Civata + somun üst üste | Civata üstünde somun & somun üstünde civata | Kafa üstü, gövde ortası, uç kısım, %25–%70 örtüşme | 120 |
| Çapraz civatalar | 2–3 civata | X şekli, T şekli, paralel temas, uç-uca temas | 80 |
| Temas eden / üst üste somunlar | 2–5 somun | Yan yana temas, üçgen küme, kısmi üst üste | 80 |
| Vida + rondela üst üste | Vida üstünde rondela & rondela üstünde vida | Merkez, kenar, çapraz | 80 |
| Karışık yoğun yığın | 5–10 karışık parça | Gerçek paketleme kutusu / tepsi içi | 100 |
| Zorlu ışık / kamera | Tüm senaryolar | Düşük ışık, güçlü metal parlaması, yan gölge, hafif odak kaybı | 120 |

## 4. Eğitim, Doğrulama ve CPU Kullanımı

```powershell
# 1) (İsteğe bağlı) Sentetik boru hattı testi — GERÇEK VERİ YERİNE GEÇMEZ
cd vision
python yolo/veri_uret.py --cikti yolo/dataset_sentetik --train 60 --val 15 --test 15

# 2) Gerçek veri setiyle eğitim + CPU ONNX dışa aktarım (ultralytics gerekir)
pip install ultralytics
python yolo/egit.py --veri yolo/dataset/dataset.yaml --epochs 80 --device cpu --onnx

# 3) Doğrulama ve metrikler (Accuracy, Precision, Recall, F1, Adet Doğruluğu, FPS)
python yolo/dogrula.py --veri-dizini yolo/dataset/ --bolum test --kaynak-tipi GERCEK --model yolo/runs/pick_to_light/weights/best.onnx

# 4) Canlı serviste etkinleştirme (CPU üzerinde onnxruntime ile)
$env:VISION_YOLO_MODEL = "yolo/runs/pick_to_light/weights/best.onnx"
uvicorn app:app --port 5100
```
