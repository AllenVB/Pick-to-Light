# Pick-to-Light — Gelişmiş Görüntü İşleme Optimizasyonu Sonuç Raporu

**Aktif Geliştirme Branch'i:** `feature/advanced-vision-overlap-detection`
**Ana Branch (dokunulmadı):** `claude/magical-maxwell-xulacp`
**Kod Commit'i:** `0470eb7` (`feat(vision): ust uste nesne ayristirma, belirsizlik engelleme, takip, agirlik dogrulama ve hibrit YOLO altyapisi`)

---

## 1. Sorunun Temel Nedeni

Mevcut görüntü işleme hattı (`vision/tanima.py`), düz zeminde birbirinden ayrı duran metal parçaları (civata, somun, vida, rondela) 10 boyutlu renk/şekil/delik/boyut vektörü ve çoklu-küme (multi-prototype) Gaussian sınıflandırıcı ile yüksek doğrulukla tanıyabilmekteydi. Ancak parçalar birbirine temas ettiğinde veya fiziksel olarak üst üste konulduğunda şu 5 temel neden yanlış ürün adlarına ve yanlış adetlere yol açıyordu:

1. **Aynı metal renginde tek delikli üst üste binme (`civata_ustu_gri_somun`):** Mevcut `_degenleri_ayir` fonksiyonu yalnızca 2+ delikli kümeleri (`_deliklerden_ayir`) veya renk farkı yüksek temasları (`_renkten_ayir`, eşik 26) ayırabiliyordu. Çelik gri bir civatanın üstünde çelik gri bir somun durduğunda renk farkı yoktu ve tek delik vardı; bu nedenle sistem ikisini ayıramıyor veya birleşik kütleyi düşük güvenle tek bir "Civata" olarak sınıflandırıyordu.
2. **Koyu parça altında soluk metal parçanın gölge sanılması (`rondela_ustu_vida`):** `_golge_temizle` içindeki akromatik yarı-gölge (penumbra) filtresi, parlaklığı zeminle koyu vida arasında kalan gümüş rondelanın iç kısmını düşük gradyanlı (`b_grad < 32`) olduğu için gölge sanıp siliyordu. Kalan bozuk kontur (vida + kısmi rondela) şekil olarak kısa bir civataya benzediği için sistem **yanlışlıkla `Civata %53`** üretiyordu.
3. **Sınıflar arası güven farkı (margin) ve alan taşması denetiminin olmaması:** `siniflandir()` yalnızca en yakın sınıfın güvenini döndürüyordu. En iyi 1. sınıf (%53) ile 2. sınıf (%45) neredeyse başa baş olduğunda veya eşleşen profilin beklenen alanının 1,56× üstünde birleşik bir kütle oluştuğunda bile sistem bunu kesin ürün olarak raporluyordu.
4. **Üst üste / temas belirsizliğinin kullanıcıya bildirilmemesi:** Parçalar ayrıştırılamadığında veya biri diğerinin altında kısmen gizlendiğinde, sistem bunu sıradan "bilinmiyor" olarak geçiyor, kullanıcıya "ürünler üst üste olabilir, ayırıp tekrar deneyin" uyarısı vermiyordu.
5. **Canlı akışta nesne düzeyinde takip ve ağırlık çapraz doğrulamasının olmaması:** `/tani` ve `/sahne` yalnızca kare düzeyi oylama yapıyordu; tek karelik sahte tespitler, çift sayım ve nesneler kaldırıldıktan sonra eski tespitlerin 3 saniye boyunca pencerede kalması riski vardı. Ayrıca kamera tahmini ağırlığı ile USB tartı (ESP32/HX711) ölçümü arasında otomatik çapraz denetim yoktu.

---

## 2. Mevcut Sistemin Eksiklikleri

- Tek delikli üst üste parça (delikli somun/rondela + deliksiz civata/vida) ayrıştırması yoktu.
- Koyu + açık gri metal temaslarında (`vida` + `rondela`) soluk metal parça gölge filtresiyle silinebiliyordu.
- Güven farkı (top-1 / top-2 margin) ve profil alan-taşması (composite object) koruması yoktu.
- Üst üste / temas / belirsiz durumları için standart Türkçe uyarı metinleri ve `Tespit.durum` alanı yoktu.
- Kareler arası nesne takibi (object tracking), kutu yumuşatma, tekrarlı kutu eleme (NMS) ve nesne kaldırılınca hızlı temizleme yoktu.
- Ağırlık sensörü ile kamera tahminini çapraz doğrulayan modül/uç nokta yoktu.
- Ağır fiziksel yığınlar için YOLO Instance Segmentation hibrit mimarisi ve veri/eğitim/doğrulama altyapısı yoktu.
- `_ozellik_cikar` ve soluk leke denetimi her kontur ve her bölme adayı için tam kare boyutunda maske tahsis ediyordu (CPU/RAM maliyeti).

---

## 3. Kullanılan Yeni Algoritmalar

1. **Delik-Merkezli Açısal Işın Halka Ayrımı (`_delik_halka_ayir`):** Tek yuvarlak delik içeren birleşik kütlenin delik merkezinden 36 yönde dış sınıra ışın atarak 45. yüzdelik doğal halka yarıçapını tahmin eder; aynı metal rengindeki somun/rondelayı alttaki civata/vidadan ayırır.
2. **Dış Sınır Keskinlik Tabanlı Gölge–Metal Ayrımı (`_golge_temizle` iyileştirmesi):** Akromatik penumbra adayının keskinliğini, iç bölgede değil bileşenin penumbra'ya komşu gerçek dış kenarında ölçerek gümüş rondela gibi soluk metallerin gölge sanılıp silinmesini engeller.
3. **İç Parlaklık Kontrastı Tetikleyicisi & Düşürülmüş CIE-Lab Ayrım Eşiği:** Koyu/açık gri temaslarda (`ic_kontrast`) yüksek güvenli tekil blob'da bile ayrıştırma denenir; `_renkten_ayir` eşiği 26'dan 20'ye uyarlanmıştır.
4. **Belirsizlik ve Birleşik Nesne Kapısı (`siniflandir_ayrintili`, `MIN_GUVEN_FARK`, `alan_tasmasi`, `_birlesik_suphesi`):** Top-1 / top-2 güven farkı `< 0.15` ise veya orta/düşük güvenli eşleşmede alan profil ortalamasının `> 1.56×` katıysa rastgele ürün adı üretilmez; `belirsiz` / `ust_uste` / `temas` durumu ve Türkçe uyarılar atanır.
5. **IoU Tabanlı Tekrarlı Tespit Eleme (NMS — `_tekrar_tespitleri_ele`):** Aynı fiziksel nesnenin birden fazla kutuyla çift sayılmasını engeller (`VISION_TEKRAR_IOU=0.65`).
6. **Hafif Çok-Kareli Nesne Takipçisi (`vision/takip.py` — `NesneTakipci`):** IoU + normalize merkez mesafesi ile 1-1 eşleştirme, çok kareli onay (`min_gorulme=2`), pencere içi sınıf oylaması + güven ortalaması, EMA kutu yumuşatma ve 2 boş karede eski tespitlerin silinmesi.
7. **Ağırlık–Görüntü Çapraz Doğrulaması (`vision/agirlik.py`):** Kamera tahmini toplam ağırlığı ile ESP32/HX711 ölçümünü mutlak ve oransal toleranslarla karşılaştırır.
8. **Hibrit OpenCV + YOLO-seg Çıkarım Katmanı (`vision/yolo_hibrit.py`):** CPU üzerinde `onnxruntime` / `ultralytics` desteği ve model yokken kesintisiz OpenCV geri dönüşü.
9. **ROI Tabanlı Maske ve Özellik Çıkarımı:** Tam kare yerine kontur sınırlayıcı ROI tahsisi ve canlı döngüde gereksiz çift `nesneleri_bul` çağrısının kaldırılması.

---

## 4. Yapılan Bütün Geliştirmeler

- Üst üste gelen ve temas eden parçalar için delik-halka ayrımı, dış sınır gölge koruması, iç kontrast kontrolü ve birleşik nesne tespiti eklendi.
- Yanlış ürün adı ve adet üretimini önleyen güven farkı (margin), alan taşması, NMS tekrarlı tespit engelleme ve Türkçe uyarı sistemi eklendi.
- `NesneTakipci` ile gerçek zamanlı kararlılık, tek karelik yanlış pozitif elemesi ve kaldırılan nesnelerin ekrandan hemen temizlenmesi sağlandı.
- `agirlik.py` ve `GET/POST /dogrulama/agirlik` ile kamera–ağırlık uyuşmazlık tespiti eklendi (ESP32/Arduino koduna dokunulmadı; donanım yokken servisi engellemez).
- `yolo_hibrit.py` ve `vision/yolo/` altında YOLO Instance Segmentation veri yapısı, sentetik veri üreticisi, eğitim, CPU ONNX dışa aktarım, doğrulama ve dokümantasyon hazırlandı.
- ROI tabanlı bellek/CPU optimizasyonu ve `performans.py` ölçüm betiği eklendi.
- 25 senaryonun tamamını kapsayan 35 yeni otomatik test (`test_gelismis.py`) yazıldı.
- Backend (`src/`), frontend (`web/`), firmware (`firmware/`), veritabanı, MQTT, SignalR, Docker ve mevcut API sözleşmeleri **tamamen korundu**.

---

## 5. Değiştirilen ve Eklenen Dosyalar

### Değiştirilen Dosyalar
- `vision/tanima.py` — `_delik_halka_ayir`, `_golge_temizle` dış kenar keskinlik düzeltmesi, ROI optimizasyonu, `siniflandir_ayrintili`, alan taşması ve margin kapısı, `_tekrar_tespitleri_ele`, `sahne_uyarilari`, `Tespit.durum` & `Tespit.uyarilar`.
- `vision/app.py` — `HibritTanima`, `NesneTakipci`, `agirlik` entegrasyonu, `GET/POST /dogrulama/agirlik`, `/saglik` içine `hibrit` durumu, `/tani` ve `/sahne` içine `uyarilar`, boş sahnede eski tespitlerin temizlenmesi, canlı döngüde çift `nesneleri_bul` çağrısının kaldırılması.

### Eklenen Dosyalar
- `vision/takip.py` — Çok kareli nesne takibi, zamansal yumuşatma ve çift sayım/bayat tespit engelleme.
- `vision/agirlik.py` — Ağırlık sensörü ile görüntü çapraz doğrulama modülü.
- `vision/yolo_hibrit.py` — CPU uyumlu hibrit OpenCV + YOLO-seg çıkarım sınıfı.
- `vision/yolo/dataset.yaml` — YOLO-seg veri seti yapılandırma şablonu.
- `vision/yolo/veri_uret.py` — Sentetik YOLO-seg poligon veri üreticisi (sentetik uyarı dosyasıyla).
- `vision/yolo/egit.py` — YOLOv8n-seg / YOLO11n-seg eğitim ve CPU ONNX dışa aktarım betiği.
- `vision/yolo/dogrula.py` — Accuracy, Precision, Recall, F1, Adet Doğruluğu ve FPS doğrulama betiği.
- `vision/yolo/README.md` — Etiketleme formatı, gerçek fotoğraf toplama planı ve eğitim/kullanım kılavuzu.
- `vision/sentetik.py` — Katmanlı (amodal + görünür maskeli) kontrollü sentetik sahne ve bozulma üreteci.
- `vision/performans.py` — Kare işleme süresi, FPS, CPU ve bellek sızıntısı ölçüm betiği.
- `vision/test_gelismis.py` — 25 senaryoyu ve yeni modülleri kapsayan 35 otomatik test.
- `VISION_IMPROVEMENT_REPORT.md` — Bu sonuç raporu.

---

## 6. Eski ve Yeni Sistem Arasındaki Farklar

| Özellik | Eski Sistem | Yeni Sistem |
| --- | --- | --- |
| Rondela üstünde vida | Rondela gölge sanılıp siliniyor, yanlışlıkla `Civata %53` üretiyordu | Rondela korunuyor; belirsizlikte `Civata` uydurulmuyor |
| Gri civata üstünde gri somun | Ayrıştırılamıyor veya tek `Civata` olarak yanlış raporlanıyordu | Delik görünürse gri somun ayrılıyor; delik kapalıysa `ust_uste` uyarısı veriliyor |
| Belirsiz sınıf farkı | Top-1 %53 vs Top-2 %45 olsa bile ürün adı üretiyordu | `VISION_MIN_GUVEN_FARK=0.15` ile belirsiz olarak reddediliyor |
| Kullanıcı uyarıları | Yalnızca "bilinmiyor" | Duruma özel Türkçe uyarılar (`ust_uste`, `temas`, `belirsiz`, `bilinmiyor`) |
| Canlı akış kararlılığı | Yalnızca kare düzeyi oylama | IoU+merkez nesne takibi, çok kareli onay, 2 boş karede temizleme |
| Ağırlık çapraz doğrulaması | Yok (tartı ve kamera bağımsız) | `agirlik.py` + `/dogrulama/agirlik` ile gizli/ek nesne uyarısı |
| Hibrit YOLO-seg | Yok | CPU `onnxruntime`/`ultralytics` destekli hibrit katman + OpenCV geri dönüşü |
| Üst üste sahne hızı (640×480) | 80,56 ms (12,4 FPS) | 62,62 ms (16,0 FPS — %28,7 daha hızlı) |
| HD sahne hızı (1280×720) | 102,77 ms (9,7 FPS) | 80,02 ms (12,5 FPS — %28,4 daha hızlı) |

---

## 7. Üst Üste Gelen Nesnelerin Ayrılması ve Civata–Somun Sonuçları

- **Civata üstünde sarı somun:** CIE-Lab renk/parlaklık kümeleme ile üstteki somun (`Somun %97`) ayrılır; altta kısmen gizlenen civata alakasız bir ürün (vida/rondela) olarak adlandırılmaz ve kullanıcıya üst üste uyarısı verilir.
- **Somun üstünde civata:** Üstteki civata (`Civata %75`) tanınır; altta deliği kapanan somun için alakasız ürün adı üretilmez.
- **Çelik gri civata üstünde çelik gri somun:** Somun deliği görünürken `_delik_halka_ayir` somunu ayırıp tanır; somun deliği civata gövdesiyle tamamen kapandığında alan-taşması kapısı birleşik kütleyi sahte tek civata olarak raporlamak yerine `ust_uste` uyarısı üretir.
- **Çapraz iki civata / üst üste iki somun / temas eden üç somun:** Sentetik testlerde sırasıyla `2 × Civata`, `2 × Somun`, `3 × Somun` olarak doğru ayrıştırılır.
- **Vida ve rondela üst üste:** Alakasız `Civata` veya `Somun` üretimi tamamen engellenmiştir.

---

## 8. Yanlış Ürün İsimlerinin Engellenmesi

Sistem aşağıdaki 4 kademeli koruma ile rastgele ürün adı ve adet üretmez:
1. **Minimum güven eşiği** (`VISION_MIN_GUVEN=0.50`, yapılandırılabilir).
2. **Sınıflar arası güven farkı eşiği** (`VISION_MIN_GUVEN_FARK=0.15`, yapılandırılabilir).
3. **Alan taşması (birleşik nesne) kontrolü:** Eşleşen profilin `1.56×` alanını aşan orta/düşük güvenli (`< 0.80`) kütleler `ust_uste` olarak işaretlenir.
4. **Tekrarlı kutu eleme (NMS)** (`VISION_TEKRAR_IOU=0.65`) ve **çok kareli doğrulama** (`VISION_TAKIP_MIN_KARE=2`).

Güvenilir sonuç üretilemediğinde şu standart uyarılar döndürülür:
- *"Nesne güvenilir şekilde tanımlanamadı."*
- *"Ürünler birbirine temas ediyor olabilir."*
- *"Ürünler üst üste bulunuyor olabilir."*
- *"Lütfen ürünleri ayırarak tekrar deneyiniz."*

Tamamen başka nesnenin altında kalıp görünmeyen parçalar sahte tespit olarak üretilmez ve siparişte beklenen ürünler kullanılarak yapay onay oluşturulmaz.

---

## 9. Ağırlık Sensörü Doğrulama Sistemi

`vision/agirlik.py` ve `GET/POST /dogrulama/agirlik`:
- ESP32/HX711 koduna ve kalibrasyonuna dokunmadan `donanim.tarti.ozet()` verisini okur.
- Tolerans: `max(VISION_AGIRLIK_TOL_G [2.5 g], beklenen_gram * VISION_AGIRLIK_TOL_ORAN [0.08])`.
- Örnek: Kamera 1 civata (`10 g`) görürken tartı `30 g` ölçerse `durum: "fazla_agirlik"`, `uyumlu: false` döner ve gizli/ek nesne uyarısı verir.
- Ağırlıktan tek başına ürün türü tahmin etmez; belirsiz kamera nesnesi varken kesin onay vermez (`bilinmeyen_var`); donanım bağlı değilken (`donanim_yok`) kamera servisinin çalışmasını engellemez.

---

## 10. Test Sayıları, Sonuçlar ve Sentetik Metrikler

### Otomatik Test Paketi (`vision/`)
- **Başlangıç (değişiklik öncesi):** 183 geçti, 1 başarısız (`test_donanim.py::test_api_olmayan_port_ve_baglantisiz_dara_reddedilir` — ortamda `pyserial` kurulu olmadığı için 503 döndü; `requirements.txt`'deki `pyserial==3.5` kurulunca 184/184 geçti).
- **Son durum (tüm değişiklikler sonrası):** **219 geçti, 0 başarısız** (184 mevcut test + 35 yeni senaryo testi, `test_gelismis.py` 25 senaryonun tamamını kapsar).
- **Başarısız test:** Yok (0).

### Sentetik Stres Metrikleri (`yolo/dogrula.py` — 40 Rastgele Zorlu Sentetik Görüntü, Yalnızca OpenCV)
> **Uyarı:** Bu metrikler **SENTETİK** stres sahnelerine (%75'i yoğun üst üste/gri somun/düşük ışık/parlama/bulanıklık içeren, eğitilmemiş YOLO olmadan yalnızca klasik OpenCV profiliyle) aittir. Gerçek kamera metrikleri değildir.

| Metrik (SENTETİK Stres) | Değer |
| --- | --- |
| Görüntü Sayısı | 40 |
| Precision (Kesinlik) | %83,67 |
| Recall (Duyarlılık) | %41,84 |
| F1-Score | %55,78 |
| Accuracy (TP / (TP+FP+FN)) | %38,68 |
| Tam Adet Doğruluğu | %22,50 |
| Ortalama İşlem Süresi / FPS | 69,82 ms / 14,3 FPS |

Yüksek Precision (%83,7), belirsizlik kapısının yanlış ürün adı uydurmasını etkili biçimde engellediğini; düşük Recall (%41,8) ise ağır aynı-renk üst üste yığınlarda klasik OpenCV'nin sınırını ve gerçek verilerle YOLO-seg eğitiminin gerekliliğini dürüstçe göstermektedir.

---

## 11. Performans Karşılaştırması (`vision/performans.py`, 30 tekrar, CPU — GPU yok)

| Sahne | Eski Ort. (ms) | Yeni Ort. (ms) | Eski FPS | Yeni FPS | Fark |
| --- | --- | --- | --- | --- | --- |
| `bos_640x480` | 20,28 | 20,27 | 49,3 | 49,3 | ~%0 |
| `tek_somun_640x480` | 21,46 | 20,97 | 46,6 | 47,7 | %2,3 daha hızlı |
| `karisik_8_parca_640x480` | 29,74 | 37,28 | 33,6 | 26,8 | Yeni iç-kontrast/margin kontrolleri |
| `ust_uste_8_parca_640x480` | 80,56 | 62,62 | 12,4 | 16,0 | **%28,7 daha hızlı** |
| `karisik_8_parca_1280x720` | 102,77 | 80,02 | 9,7 | 12,5 | **%28,4 daha hızlı** |

- **Bellek sızıntısı denetimi:** 30 ardışık ağır karede Python yığın artışı yalnızca **2,7 KB** (öncesi 4,2 KB), toplam süreç RSS **59,7 MB** — bellek sızıntısı görülmedi.

---

## 12. YOLO Modelinin Eğitim Durumu ve Gerekli Veri Setleri

- **Eğitim durumu:** `model_yok` — Depoda gerçek kamera ile çekilmiş ve etiketlenmiş parça fotoğrafı bulunmadığı için eğitilmiş bir YOLO ağırlığı yoktur. Eğitilmemiş model başarılı olarak gösterilmez; sistem varsayılan olarak OpenCV modunda çalışır.
- **Gerekli gerçek veri seti:** Ayrıntılı tablo `vision/yolo/README.md` içindedir. Özetle toplam **600–900 gerçek kamera fotoğrafı** gerekir:
  - 120 tekli parça (civata, somun, vida, rondela — her biri 30 adet, 0°/45°/90°/135°, yatay ve dik),
  - 100 ayrı duran çoklu parça,
  - 120 civata+somun üst üste (kafa, gövde ortası, uç, %25–%70 örtüşme),
  - 80 çapraz/temas civata,
  - 80 temas eden/üst üste 2–5 somun,
  - 80 vida+rondela üst üste,
  - 100 karışık yoğun yığın,
  - 120 zorlu ışık (düşük ışık, metal parlama, yan gölge, hafif odak kaybı).

---

## 13. Gerçek Kamera Üzerinde Yapılması Gereken Testler

1. Sabit tepegöz kamera + gerçek masa/kutu zemininde `/kalibrasyon/zemin` ve `/alanlar` ayarlanarak civata, somun, vida, rondela profillerinin yeniden öğretilmesi.
2. Gerçek metal parçalarla 25 senaryonun (özellikle çelik gri civata + çelik gri somun üst üste, çapraz civatalar, yoğun LED parlama, gölge ve 5+ karışık yığın) kayıt altına alınması ve `yolo/dogrula.py --kaynak-tipi GERCEK` ile gerçek Precision/Recall/F1/Adet Doğruluğu ölçülmesi.
3. Gerçek ESP32/HX711 tartı bağlanarak `/donanim` ve `/dogrulama/agirlik` uçlarının fiziksel parçalarla (tek parça, üst üste gizli parça, dara sonrası) doğrulanması.

---

## 14. Sistemin Mevcut Sınırlamaları

- Tamamen aynı metal renginde olup deliği alttaki parçayla tamamen kapanan fiziksel yığınlarda klasik OpenCV her iki parçayı ayrı ayrı kurtaramaz; bunun yerine yanlış ürün uydurmayı engelleyip `ust_uste` uyarısı verir (bu durumlarda tam ayrıştırma için gerçek veriyle eğitilmiş YOLO-seg modeli gereklidir).
- Tamamen başka bir nesnenin altında kalıp kameradan hiç görünmeyen parçalar optik olarak tespit edilemez; ancak ağırlık sensörü bağlıysa `fazla_agirlik` uyarısıyla fark edilebilir.
- Tüm otomatik testler ve performans ölçümleri sentetik sahneler üzerinde yapılmıştır; gerçek donanım/kamera doğrulaması henüz yapılmamıştır.

---

## 15. Projenin Çalıştırılması

```powershell
# Görüntü işleme servisi (vision klasöründe)
cd vision
pip install -r requirements.txt
uvicorn app:app --port 5100

# Tüm otomatik testleri çalıştırma
python -m pytest -q

# Performans ölçümü
python performans.py --tekrar 30

# (İsteğe bağlı) İleride eğitilmiş YOLO ONNX modeli ile çalıştırma
$env:VISION_YOLO_MODEL = "yolo/runs/pick_to_light/weights/best.onnx"
uvicorn app:app --port 5100
```

---

## 16. Git ve Commit Bilgileri

- **Aktif branch:** `feature/advanced-vision-overlap-detection`
- **Ana branch:** `claude/magical-maxwell-xulacp` (değiştirilmedi)
- **Oluşturulan yerel commit'ler:**
  - `0470eb7` — `feat(vision): ust uste nesne ayristirma, belirsizlik engelleme, takip, agirlik dogrulama ve hibrit YOLO altyapisi`
  - Bu rapor dosyası (`VISION_IMPROVEMENT_REPORT.md`) bir sonraki dokümantasyon commit'i olarak eklenmiştir.
- **GitHub push durumu:** Henüz push yapılmadı; kullanıcı onayı bekleniyor.
