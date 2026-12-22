# Akıllı Depo — Pick-to-Light ve Anlık Stok Yönetim Sistemi

> Elektrik Mühendisliği × Yazılım Mühendisliği ortak projesi

Sipariş numarasına göre doğru kutuyu **LED ile gösteren**, operatör teyidiyle **stoğu otomatik düşen**,
yetersiz stokta **alarm veren** depo toplama sistemi.

<p align="center">
  <img src="docs/gorseller/ekip.webp" alt="Proje ekibi, demo masasının önünde" width="820">
</p>

Depoda en sık yapılan hata, yanlış kutudan ya da yanlış adette ürün almaktır. Bu proje bu hatayı üç
katmanda yakalar: **ışık** doğru kutuyu gösterir, **kamera** alınan ürünü ve adedi sayar, **tartı**
eksilen ağırlıkla bunu teyit eder. Kamera ile tartı aynı sonucu verdiğinde sipariş kendiliğinden onaylanır
ve stok düşer; operatörün ekrana dokunması gerekmez.

### Öne çıkanlar

- **Kamera + tartı çift teyidi.** Ürün adedi telefon kamerasıyla (YOLO11n-seg) sayılır, ESP32 tartı
  aynı alımı ağırlık düşüşünden doğrular. Biri susarsa diğeriyle devam edilir.
- **Stok = kameranın gördüğü.** Kutuya ürün eklenince ya da çıkarılınca stok kendiliğinden güncellenir;
  sayım için kimse liste tutmaz.
- **Üst üste duran ürünler.** Kameranın göremediği alttaki parça, toplam ağırlık ve birim ağırlıklardan
  bulunur. Sistem emin değilse sayı uydurmaz, ürünleri ayırmanızı ister.
- **Yeni ürün öğretmek kolay.** Ürünü kameraya koyup fotoğraf çekmek ve doğru ürünü seçmek yeterli.
  Civata, somun, pil ve kancalı vida tanınıyor.
- **Paketleme doğrulaması.** Paket kapanmadan önce kamera içeriği siparişle karşılaştırır, eksik ve
  fazla ürünü satır satır gösterir.
- **Anlık ekranlar.** Işık, stok ve sipariş durumu SignalR ile sayfa yenilemeden güncellenir.

### Nasıl çalışır

| 1 · Sipariş girilir | 2 · Ürünler alınır |
|---|---|
| ![Sipariş girişi: kamerada görünen stok ve sipariş formu](docs/gorseller/1-siparis-girisi.png) | ![Toplama ekranı: ışığı yanan kalem ve sırada bekleyen kalem](docs/gorseller/2-toplama.png) |
| Kamerada o an kaç ürün görünüyorsa stok odur. Sipariş bu stoktan fazlasını isteyemez. | Kutunun ışığı yanar. Aynı cihazdaki diğer kalem sıraya girer, ışığı sırası gelince yanar. |
| **3 · Sipariş kendiliğinden onaylanır** | **4 · Paket doğrulanır** |
| ![Sipariş onaylandı ekranı: iki kalem alındı](docs/gorseller/3-siparis-onaylandi.png) | ![Paketleme: kamera fazla konan civata ve somunu yakalıyor](docs/gorseller/4-paket-dogrulama.webp) |
| Kamera ve tartı alınan adedi doğrulayınca kalemler “Alındı” olur, stok düşer. | Pakette fazla ya da eksik ürün varsa kamera bunu ürün bazında gösterir. |

### Mimari

```
Telefon kamerası ──► Görüntü servisi (Python · FastAPI · YOLO11n-seg) ──┐
ESP32 tartı (USB) ─┘                                                    │
                                                                        ▼
ESP32 kutular ◄── MQTT ──► API (ASP.NET Core · PostgreSQL) ◄──► Web arayüzü (Next.js · SignalR)
```

---

## Işık kuralı

```
Sipariş no  →  kutu eşleştirme  →  atomik stok rezervasyonu  →  LED yanar
            →  operatör ürünü alır  →  buton/sensör teyidi  →  stok düşer, LED söner
```

| Renk | Koşul | Davranış |
|---|---|---|
| 🟢 Yeşil | `s ≥ q + b` | Ürün verilir, stok otomatik düşer |
| 🟡 Sarı | `q ≤ s < q + b` | Sipariş karşılanır, uyarı + tedarik talebi |
| 🔴 Kırmızı | `s < q` | **LED yanmaz**, alarm, sipariş kilitlenir |

`s` = kutudaki mevcut stok · `q` = sipariş miktarı · `b` = ürünün güvenlik stoğu

---

## Teknoloji yığını

| Katman | Teknoloji |
|---|---|
| Arayüz | Next.js 16 (App Router) · React 19 · TypeScript · Tailwind CSS · SignalR istemcisi |
| Backend | C# · ASP.NET Core (net8.0) · EF Core 8 · SignalR · MQTTnet · FluentValidation · Serilog |
| Veritabanı | PostgreSQL 17 (snake_case şema, atomik stok işlemleri) |
| Haberleşme | MQTT (Eclipse Mosquitto) · QoS 1 · LWT · retained durum |
| Donanım | ESP32 · RGB/3'lü LED · onay sensörü (buton / IR / HX711) |

> Hedef çatı `net8.0` (LTS). .NET 9 ile derlemek için `TargetFramework` değerlerini `net9.0` yapmanız yeterli.

---

## Tek komutla çalıştırma

```bash
./baslat.sh                      # Linux / macOS
baslat.cmd                       # Windows (çift tıkla da olur)
```

Altyapıyı (PostgreSQL + Mosquitto, Docker varsa), API'yi, arayüzü ve kutu
simülatörünü başlatır; API hazır olunca tarayıcıyı açar. Zaten çalışan servisleri
tekrar başlatmaz. Durdurmak için `./baslat.sh durdur` veya `durdur.cmd`.

Giriş: `admin / admin123` (yönetici) · `operator / operator123` (operatör)

## Hızlı başlangıç

### 1. Altyapı (PostgreSQL + MQTT broker)

```bash
docker compose up -d postgres mosquitto
```

Docker yoksa yerel kurulum da olur: PostgreSQL 16+ ve Mosquitto 2.
Veritabanı: `picktolight`, kullanıcı `ptl`, parola `ptl_parola` (bkz. `appsettings.json`).

### 2. Backend

```bash
dotnet run --project src/PickToLight.Api
# http://localhost:5080  ·  Swagger: http://localhost:5080/swagger
```

Şema, uygulama açılışında otomatik migrate edilir ve demo verisi yüklenir
(Civata M6 ve Somun M6: K-01 kutusu + K-01-S bölmesi, 2 kullanıcı).

### 3. Arayüz

```bash
cd web
npm install
npm run dev          # http://localhost:3000
```

### 4. Kutu simülatörü (donanım olmadan test)

```bash
dotnet run --project tools/KutuSimulatoru -- --kutu 1,2,3,4,5
# Seçenekler: --gecikme 2000  --otomatik-teyit false  --kalp-atisi 20  --yontem AGIRLIK
```

Simülatör, gerçek ESP32 gibi davranır: komutu alır, rengi ekrana basar,
teyit mesajı döner ve periyodik kalp atışı yayınlar.

### Demo senaryosu

Dört senaryoyu (yeşil / sarı / kırmızı / eşzamanlılık) sırayla çalıştırır:

```bash
bash tools/demo.sh hepsi      # hazırlık + tüm senaryolar
bash tools/demo.sh kirmizi    # tek senaryo
bash tools/demo.sh durum      # kutuların anlık durumu
```

### Demo hesapları

| Kullanıcı | Parola | Rol |
|---|---|---|
| `operator` | `operator123` | Sipariş toplama, teyit, alarm okuma |
| `admin` | `admin123` | + ürün/kutu yönetimi, mal kabul, sayım, LED test |

### Roller: operatör ve yönetici

| | Operatör | Yönetici |
|---|---|---|
| Canlı pano, sipariş girişi/başlatma/iptal, siparişler, operatör ekranı, alarmlar | ✔ | ✔ |
| Stok durumunu görme | ✔ (salt okunur) | ✔ |
| Mal kabul, sayım, ağırlıktan sayım | ✘ | ✔ |
| Ürün, kutu & cihaz yönetimi, LED testi, baskül tare/kalibrasyon | ✘ | ✔ |
| Toplu aktarma, hareket defteri, raporlar, cihaz olayları, personel | ✘ | ✔ |

Kenar çubuğu role göre çizilir (yönetici ek olarak **Yönetim** bölümünü görür); yetkisiz bir
sayfa adresle açılmaya çalışılırsa panoya dönülür. Asıl denetim backend'dedir (`403`).

### Baskül (kutunun altında HX711 + yük hücresi)

Baskül kutu **içeriğinin** gramını ölçer; adet = gram ÷ ürünün birim ağırlığı.
Ürün tanımında *Birim ağırlık (g)* doldurulmalıdır.

- **Otomatik teyit:** LED komutu `birimAgirlikG` ve `beklenenGram` taşır. Düşüş beklenen grama
  ulaşıp ölçüm oturunca cihaz teyidi kendisi gönderir (`yontem: AGIRLIK`, `olculenFark`); buton yedektir.
- **Gerçek adet:** sunucu düşüşü birim ağırlığa böler (100 g ÷ 10 g = 10 adet). Sipariş miktarından
  farklıysa stok gerçek adede göre düzeltilir (fazla alınan ek düşülür, eksik olan iade edilir)
  ve `AgirlikUyusmazligi` alarmı üretilir.
- **Canlı sayım:** cihaz `depo/kutu/{id}/telemetri` üzerinden `{agirlikG, kararli}` yayınlar (QoS 0);
  panoda ağırlık ve ≈ adet görünür, sistem stoğuyla (rezerve dahil) fark olursa *sayım farkı* rozeti çıkar.
  Yönetici **Ağırlıktan say** ile baskül adedini stoka yazabilir.
- **Bakım:** Kutu & Cihaz ekranından *Sıfırla (tare)* (boş kapla) ve *Kalibre et* (bilinen gramla);
  ofset/ölçek ESP32'nin NVS'inde saklanır. Firmware: `pio run -t upload -e kutu-baskul`.
- **Simülatör:** her kutu bir içerik ağırlığı tutar. `--alinan-fark 2` fazla, `-1` eksik alımı dener.

### Kamera (görüntü işleme) ve karışık kutu

Kamera **hangi ürünün alındığını** tanır, baskül gram düşüşünü o ürünün birim ağırlığına böler:
civata 10 g, somun 5 g → 20 g düşüş = 2 civata **ya da** 4 somun.

- **Görüntü servisi** (`vision/`, Python + OpenCV, port 5100): düz zemindeki nesneleri ayırır; renk, delik, en-boy
  oranı ve boyutla tanır. Eğitim verisi gerekmez; ürün kameraya gösterilip **Kamera & Tanıma** sayfasından öğretilir
  (3–5 örnek). Kamera yoksa **sanal sahne** (civata/somun/rondela çizimi) aynı akışı gösterir.
- **Karışık kutu:** bir kutuya **bölme** eklenir (Kutu & Cihaz → *+ Bölme ekle*). Bölme kendi ürün ve stoğuna sahiptir;
  ESP32, LED, baskül ve kamera ana kutuyla ortaktır. Pano tek kart gösterir, içinde ürün başına satır vardır.
- **Tarayıcı kamerası:** Windows, masaüstü uygulamalarının (Python) kamerasını ayrı bir izinle kapatabilir. Bu yüzden
  kamera **tarayıcıdan** açılabilir: *Kamera & Tanıma* sayfasında **Tarayıcı kamerası**nı seçince tarayıcının izin penceresi
  çıkar, kareler görüntü servisine gönderilir (`POST /kare`) ve backend teyitte aynı kareyi kullanır. Kaynak `POST /kaynak`
  ile (sim · tarayici · kamera:0) çalışırken değiştirilir. Kamera yalnızca ilgili sayfa açıkken çalışır.
- **Tartı & Sayım** (yönetici): paketi tartıya koy → kamera ürünü tanır → gram ÷ birim ağırlık = adet (50 g ÷ 5 g somun = 10)
  → **Stoktan azalt** / **Stoğa ekle**. Tartı kaynağı bir kutunun baskülü (önce *Tartıyı sıfırla*) ya da elle girilen gramdır;
  kamera karede kaç parça saydığını da gösterir, tartıdaki adetle uyuşmazsa uyarır. API: `POST /api/stok/tarti/azalt|ekle`.
- **Teyit:** kamera sipariş edilen ürünü görürse adet o ürünün birim ağırlığından hesaplanır. **Başka bir ürün**
  görürse (yanlış bölmeden alma) sipariş edilenin rezervasyonu iade edilir, stok alınan ürünün bölmesinden düşer
  ve `YanlisUrun` alarmı çıkar. Kamera kapalı ya da emin değilse sistem yalnızca baskülle, eskisi gibi çalışır.
- **Kurulum:** `python -m venv vision\.venv` → `vision\.venv\Scripts\pip install -r vision/requirements.txt`.
  `sunum-baslat.cmd` servisi sanal sahneyle açar; gerçek kamera için önce `set VISION_KAYNAK=kamera:0`.
- **Demo:** `bash tools/kamera-demo.sh` (Civata/Somun ürünleri, K-01 kutusu ve K-01-S bölmesi, öğretme) →
  `bash tools/kamera-demo.sh senaryo` (somun siparişi) · `... tarti` (10 somun tartılır, stoktan düşer) · `... yanlis` (simülatör `--kamera-urun somun` ile).
- **Sunum öncesi kontrol:** `bash tools/sunum-kontrol.sh` servisleri, kamerayı, kutuları ve demo stoklarını denetler; `bash tools/sunum-kontrol.sh hazirla` demo durumunu düzeltir (açık siparişleri iptal eder, stokları ve alarmları sıfırlar).
- **Testler:** `cd vision && .venv\Scripts\python -m pytest` · doğruluk ölçümü: `.venv\Scripts\python olcum.py`.

> Sanal sahnede tanıma doğruluğu %100'dür (şekiller belirgin); gerçek kamerada ışık ve zemin etkiler, ürün
> öğretilirken sahnenin gerçek koşullarda olması gerekir.

### Gelişmiş Görüntü İşleme (YOLO11n-seg + FastSAM / SAM 2.1)

Temas eden, üst üste duran ve farklı zeminlerdeki metal parçaların (civata, somun, vida, rondela) tespiti için OpenCV sistemine ek olarak **YOLO11n-seg instance segmentation** hibrit katmanı ve web tabanlı **YOLO Etiketleme Stüdyosu (`/yolo`)** eklendi:

- **Taşınabilir eğitilmiş model:** `vision/yolo/modeller/best.onnx` (`pick_to_light-2` eğitim çıktısı, CPU üzerinde `onnxruntime` ile çalışır). Gerçek kamera ile açıldığında servis bu göreli model yolunu otomatik yükler; model bulunamazsa veya kapatılırsa OpenCV yedek modu çalışmaya devam eder.
- **Modeli canlı yükleme / güven eşiği:** `/kamera` ve `/yolo` ekranlarından YOLO güven eşiği (`%35–%95`, varsayılan `%65`, `POST /yolo/ayar`) canlı ayarlanabilir ve model yolu (`yolo/modeller/best.onnx`, `POST /yolo/model`) yeniden başlatma gerekmeden değiştirilebilir.
- **Yanlış pozitif (false positive) azaltma:** Boş zemin kalibrasyon görüntüsü (`zemin_bgr`) ile maske içi piksel farkı doğrulaması, maske boyut/geometri sınırları, düşük kenar enerjili gölge/düz zemin filtresi, Camo filigran köşesi elemesi ve çoklu kare tutarlılık doğrulaması (`vision/takip.py`).
- **Veri toplama ve yapay zekâ destekli etiketleme (`/yolo`):**
  - **FastSAM-s** ile tek tıkla otomatik poligon üretimi ve toplu otomatik etiketleme,
  - **SAM 2.1 Tiny** ile eksik nesnelerde tek tıkla poligon maskesi oluşturma,
  - Seçim modu, `#Numara ÜrünAdı` merkez rozetleri, fare vurgusu, `Delete` ile silme, `Ctrl+Z` ile geri alma,
  - 0 poligonlu onaylanmış negatif (boş tabak/kap/gölge) fotoğrafların `vision/yolo/bolumle.py` ile sızıntısız `train/val/test` kümelerine dahil edilmesi,
  - Kopuk, donuk veya geçersiz siyah kamera karelerinin veri setine kaydedilmesinin engellenmesi.
- **Kamera yönetimi:** Windows DirectShow cihaz adlarıyla birebir eşleme (`Camo`, harici USB, dahili kamera), Camo/USB koptuğunda dahili ön kameraya düşmeden aynı cihaz adıyla otomatik yeniden bağlanma.
- **İsteğe bağlı eğitim ve SAM kurulumu:** Çıkarım için `vision/requirements.txt` (`onnxruntime`) yeterlidir. Yeni model eğitmek veya FastSAM / SAM 2.1 otomatik etiketlemeyi çalıştırmak için ek olarak `pip install ultralytics torch` kurulmalıdır (`FastSAM-s.pt` ve `sam2.1_t.pt` ilk kullanımda otomatik indirilir).
- **Mevcut doğrulama durumu (önemli not):** Canlı kamera testlerinde civata ve somunlar tanınabilmekle birlikte, mevcut sızıntısız bölünmüş **test kümesinde yalnızca 2 fotoğraf** bulunduğu için otomatik doğrulama betiğinde ölçülen **mAP@50 değeri `%0`** çıkmıştır. Güvenilir nicel metrikler (mAP@50, Precision, Recall) için farklı ışık/zemin/açılarda daha fazla onaylı pozitif ve 0-poligonlu negatif fotoğrafla veri setinin genişletilmesi gerekmektedir.


### Paketleme ve doğrulama

Toplanan sipariş paketlenmeden önce içeriği **kamera + tartıyla** siparişle karşılaştırılır:

```
Toplandı (TAMAMLANDI) → paket kameraya ve tartıya konur → DOĞRULA
   ├─ her şey tutuyor  → ✓ ONAY → "Onayla ve paketle" → PAKETLENDİ
   └─ tutmuyor         → ✕ HATA mesajları (paketlenmez, alarm üretilir) → düzelt → yeniden doğrula
```

| Kontrol | Hata kodu | Örnek mesaj |
|---|---|---|
| Kamera ürün başına adet sayar | `EKSIK_URUN` / `FAZLA_URUN` | *Civata M6: 10 adet olmalı, kamera 8 adet görüyor (2 eksik).* |
| Siparişte olmayan ürün | `YANLIS_URUN` | *Siparişte olmayan ürün var: Civata M6 (2 adet).* |
| Tanınmayan nesne | `BILINMEYEN_NESNE` | *1 nesne tanınamadı: başka bir ürün ya da yabancı bir cisim olabilir.* |
| Tartı: Σ adet × birim ağırlık ± tolerans | `AGIRLIK_UYUSMAZLIGI` | *Ağırlık beklenenden 7 g fazla: beklenen 40 g, ölçülen 47 g (tolerans ±1,2 g).* |
| Sayım oturmadı (el kareden çıkmadı) | `KAMERA_KARARSIZ` | *Kamera sayımı oturmadı: elinizi paketten çekin…* |
| Kamera/tartı yok | `KAMERA_YOK` / `AGIRLIK_YOK` | *Kamera verisi alınamadı…* |

- **Karar tek yerde:** `PaketDogrulama` (saf kural, `src/PickToLight.Domain/Kurallar`). Arayüzün canlı önizlemesi, kayıtlı
  doğrulama ve testler aynı kodu çalıştırır. Onay için hiç hata kalmamalıdır; uyarılar (ör. birim ağırlığı tanımsız ürün) engellemez.
- **İki bağımsız kanal birbirini doğrular:** sayım tutup ağırlık tutmazsa kap/birim ağırlığı sorunludur; ağırlık tutup sayım
  tutmazsa aynı ağırlıkta başka bir parça girmiş olabilir.
- **Güvenlik:** son doğrulama başarılı ve taze (`PaketOnayGecerlilikDakika`, varsayılan 10 dk) değilse paketlenemez; onaydan
  sonra yeni başarısız doğrulama onayı geçersiz kılar. Kamera zorunludur (`PaketKameraZorunlu`); kamera yoksa onay verilmez.
- **Yönetici istisnası:** `zorla-paketle` doğrulamayı atlar; gerekçe zorunludur, siparişe yazılır ve alarm olarak görünür.
- **Kayıt:** her deneme (başarısız olanlar dahil) `siparis_dogrulama` tablosuna yazılır; sipariş detayında geçmiş görünür.
  Raporlarda paketlenen sipariş, doğrulama sayısı ve hata sayısı bulunur.
- **API:** `GET /api/siparisler/paketlenecek` · `POST /api/siparisler/{no}/dogrula?kaydet=false|true` ·
  `POST …/paketle` · `POST …/zorla-paketle` (yönetici) · `GET …/dogrulamalar`.
  Görüntü servisi: `GET /sahne` (ürün başına kararlı adet, tanınmayan nesne sayısı).
- **Ayarlar** (`PickToLight:` bölümü): `PaketAgirlikToleransOrani` (0.03), `PaketAgirlikToleransMinG` (1.0),
  `PaketKameraZorunlu` (true), `PaketOnayGecerlilikDakika` (10), `PaketKuyrukGun` (3).
- **Demo:** `bash tools/paketleme-demo.sh dogru` (onay + paketleme) · `hatali eksik|yanlis|agirlik` (hata mesajları) ·
  `hazirla` (siparişi toplayıp masaya doğru paketi koyar, ekrandan siz doğrulayın) · `temizle` (kuyruğu boşaltır).

### Yol haritası (öncelik sırasıyla)

1. **Gerçek kamerada ölçüm ve eşik ayarı:** gerçek parçalarla öğretme, `olcum.py` benzeri bir doğruluk testi; güven eşiği,
   ağırlık toleransı ve sayım penceresi buna göre ayarlanır. Sanal sahne %100'dür, gerçek ışık/zemin farklı olacaktır.
2. **Daha güçlü tanıma:** klasik özellikler yetmezse hafif bir sınıflandırma modeli (kendi fotoğraflarıyla eğitilmiş) ve
   üst üste duran parçalar için ağırlıkla çapraz sayım.
3. **Paket istasyonu donanımı:** paket için ayrı HX711 tartısı, tartı oturunca **otomatik doğrulama**, koli dara profilleri.
4. **Paketleme çıktıları:** barkod okutarak sipariş seçme, etiket/irsaliye yazdırma, doğrulama anının **kare görüntüsünü**
   kanıt olarak saklama, çok koli / kısmi sevkiyat.
5. **Raporlama:** hata türü dağılımı, operatör ve ürün bazlı doğrulama başarısı, "ilk seferde doğru paket" oranı.
6. **Operasyon ve güvenlik:** görüntü servisinde kimlik doğrulama, servislerin Docker/Windows servisi olarak açılışta başlaması,
   sağlık izleme; kutu başına kamera eşlemesi.

---

## Proje yapısı

```
├─ src/
│  ├─ PickToLight.Domain/          # Varlıklar, enum'lar, IsikKarari, durum makineleri
│  ├─ PickToLight.Application/     # Servisler, DTO'lar, doğrulayıcılar, sözleşmeler
│  ├─ PickToLight.Infrastructure/  # EF Core, atomik StokDeposu, MQTT, SignalR, JWT
│  └─ PickToLight.Api/             # REST uçları, hata sözleşmesi, Swagger, hub
├─ web/                            # Next.js arayüz
├─ tools/KutuSimulatoru/           # Sanal kutu (donanımsız test)
├─ tests/                          # 58 test (domain + servis)
├─ docs/plan/                      # Teknik planlama dokümanı (PDF + kaynak)
├─ docs/sunum/                     # Sunum (PDF + kaynak)
└─ docker-compose.yml
```

---

## Çekirdek karar: atomik stok düşme

Stok kontrolü ve düşme **tek bir koşullu UPDATE** ile yapılır; böylece iki operatör aynı
kutudan eşzamanlı toplama yaparken "ışık yeşil ama ürün yok" durumu (yarış koşulu) oluşamaz:

```sql
UPDATE stok
   SET adet = adet - @miktar, versiyon = versiyon + 1, guncelleme = now()
 WHERE kutu_id = @kutuId AND adet >= @miktar
RETURNING adet + @miktar AS onceki, adet AS sonraki;
-- etkilenen satır yoksa → stok yetersiz, hiçbir değişiklik yapılmadı
```

Üç savunma hattı: koşullu `UPDATE` · `CHECK (adet >= 0)` kısıtı · `versiyon` eşzamanlılık belirteci.
Hareket kaydı (`stok_hareketi`) aynı transaction'da yazılır — "düştü ama loglanmadı" durumu oluşamaz.

**Kalem bölme:** bir ürün birden çok kutuda olabilir. Tek kutu talebi karşılamıyorsa
toplam stok yeterliyse kalem bölünür (her pay kendi ışığı ve teyidiyle ayrı satır olur);
toplam da yetmiyorsa hiç rezervasyon yapılmaz — hep ya da hiç.

**Rezervasyon modeli:** stok, fiziksel teyitte değil **sipariş başlatılırken** düşülür.
Yanan yeşil ışık "bu ürün sana ayrıldı" garantisidir. İptal ve teyit zaman aşımında stok iade edilir.

---

## MQTT sözleşmesi

| Topic | Yön | QoS |
|---|---|---|
| `depo/kutu/{id}/komut` | Sunucu → Cihaz | 1 |
| `depo/kutu/{id}/olay` | Cihaz → Sunucu | 1 |
| `depo/kutu/{id}/durum` | Cihaz → Sunucu | 1 · retained (+ LWT) |
| `depo/kutu/{id}/telemetri` | Cihaz → Sunucu | 0 |

Üretimde broker kimlik doğrulamalı çalışır: `bash tools/mqtt-kimlik-olustur.sh 5`
her kutuya ayrı kullanıcı/parola ve ACL üretir (kutu yalnızca kendi topic'lerine yazabilir).

```jsonc
// LED yak (sunucu → cihaz)
{ "mesajId": "uuid", "tip": "LED_YAK", "renk": "YESIL", "miktar": 3, "kalemId": 101, "ttlSn": 300 }

// Teyit (cihaz → sunucu) — aynı mesajId geri döner (idempotenlik)
{ "mesajId": "uuid", "tip": "TEYIT", "yontem": "BUTON", "cihazMac": "A0:B1:C2:D3:E4:01" }
```

---

## Testler

```bash
dotnet test                     # 239 test: domain (53) + birim (93) + entegrasyon (93)
cd web && npm run test:e2e      # 10 uçtan uca tarayıcı testi (Playwright)
```

Entegrasyon testleri **gerçek PostgreSQL** üzerinde çalışır: her test sınıfı kendi geçici
veritabanını kurar, migration'ları uygular ve sonunda siler. Bağlantı `PTL_TEST_POSTGRES`
ortam değişkeninden alınır (varsayılan: yerel sunucu, `ptl` kullanıcısı).
Kullanıcının veritabanı oluşturma yetkisi olmalıdır:

```bash
sudo -u postgres psql -c 'ALTER ROLE ptl CREATEDB;'    # Docker kullanıyorsanız gerekmez
PTL_TEST_POSTGRES="Host=localhost;Port=5432;Database=postgres;Username=ptl;Password=ptl_parola" dotnet test
```

PostgreSQL erişilemezse entegrasyon testleri **atlanır** (sessizce geçmez).

### Sürekli entegrasyon (CI)

`.github/workflows/ci.yml` üç iş tanımlar: backend (derleme + 98 test), arayüz
(tip kontrolü + derleme) ve uçtan uca (API + simülatör + arayüz + Playwright).

> **Dikkat — iş akışı GitHub'da henüz hiç çalışmadı.** Depodaki tüm koşular
> (22/22) runner atanmadan, 2–5 saniyede ve günlük üretmeden başarısız oluyor.
> Bu bir iş akışı hatası değil, hesap düzeyinde bir GitHub Actions sorunudur
> (Actions'ın devre dışı olması veya faturalama/kullanım kısıtı). Depo sahibinin
> **Settings → Billing and plans → Actions** ve **Settings → Actions → General**
> ayarlarını kontrol etmesi gerekir. Testler bu nedenle yerelde doğrulanmaktadır.

Kapsanan senaryolar: yeşil/sarı/kırmızı kararları ve sınır değerleri, atomik rezervasyon,
çift teyidin yok sayılması (idempotenlik), teyit zaman aşımı ve iade, sipariş iptali,
çevrimdışı kutu, ağırlık uyuşmazlığı, mükerrer sipariş numarası, eşzamanlı rezervasyon.

Gerçek PostgreSQL üzerindeki eşzamanlılık testleri (otomatik): 20 paralel sipariş başlatma
(stok 7 → 1, tam 3 rezervasyon), 50 paralel düşme denemesi (tam 20 başarılı, stok 0),
CHECK kısıtının negatif stoğu reddetmesi, paralel tedarik talebinin tek kayıt bırakması.

---

## Performans

Uçtan uca gecikme (sipariş başlatma isteğinden LED komutunun broker'a ulaşmasına kadar):

```bash
python3 tools/olcum.py --tekrar 20
```

Yerel ağda ölçülen (15 tekrar): **p50 11,5 ms · p95 24,4 ms · en kötü 144 ms** —
NFR-01 hedefi 1000 ms. Sipariş başlatma API yanıtı: p95 33 ms (hedef 200 ms).
Ölçüm siparişleri sonunda otomatik iptal edilir, envanter bozulmaz.

## API özeti

| Metot | Yol | Açıklama |
|---|---|---|
| POST | `/api/auth/giris` | JWT alır |
| POST | `/api/siparisler/ice-aktar` | CSV ile toplu sipariş aktarma (ERP/Excel çıktısı) |
| POST | `/api/siparisler` | Sipariş oluşturur |
| POST | `/api/siparisler/{id}/baslat` | **Ana akış:** eşleştir → stok düş → LED yak |
| POST | `/api/siparisler/{id}/iptal` | İptal eder, rezerve stoğu iade eder |
| POST | `/api/kalemler/{id}/teyit` | Manuel teyit (sensör yedeği) |
| GET | `/api/stok` · `/api/kutular` | Kutu ve stok durumu + renk önizlemesi |
| POST · PUT | `/api/kutular` · `/api/kutular/{id}` | Kutu ekleme ve düzenleme (ürün ataması, raf, MAC) |
| POST | `/api/kutular/{id}/led-test` | Bakım testi (ADMIN) |
| POST | `/api/stok/{kutuId}/giris` · `/sayim` | Mal kabul / sayım (ADMIN) |
| GET | `/api/alarmlar` · `/api/tedarik-talepleri` | Alarm ve ikmal takibi |
| GET | `/api/hareketler` | Stok hareket defteri |
| GET | `/api/raporlar/ozet` · `/urunler` · `/kutular` · `/gunluk` | Toplama performansı raporları |
| WS | `/hubs/depo` | Canlı olaylar (SignalR) |
| GET | `/api/kutular/olaylar` | Cihazlardan gelen ham MQTT mesajları (hata ayıklama) |
| GET · POST · PUT | `/api/personeller` | Personel yönetimi: ekleme, rol/aktiflik, parola sıfırlama (ADMIN) |
| GET | `/health` | Veritabanı ve MQTT broker durumu (JSON) |

Her isteğe bir korelasyon kimliği verilir (`X-Correlation-Id`); kimlik log kayıtlarına
ve yayınlanan MQTT komutlarına taşınır, böylece bir toplama olayı arayüzden cihaza
kadar izlenebilir. Tüm uç noktalar Swagger'da Türkçe açıklamalarıyla belgelidir (`/swagger`);
hazır istek koleksiyonu için [`docs/api-ornekleri.http`](docs/api-ornekleri.http).
Hatalar RFC 7807 **Problem Details** biçiminde döner. Giriş uç noktası IP başına
hız sınırlıdır (varsayılan: dakikada 5 deneme); aşıldığında `429` döner.

---

## Dokümanlar

| Doküman | Açıklama |
|---|---|
| [`docs/plan/Pick-to-Light-Proje-Plani.pdf`](docs/plan/Pick-to-Light-Proje-Plani.pdf) | 34 sayfalık teknik planlama dokümanı |
| [`docs/sunum/Pick-to-Light-Sunum-v2.pdf`](docs/sunum/Pick-to-Light-Sunum-v2.pdf) | 14 slaytlık proje sunumu (tasarım) |
| [`docs/sunum/Pick-to-Light-Final-Sunum.pdf`](docs/sunum/Pick-to-Light-Final-Sunum.pdf) | 10 slaytlık final sunum (uygulama sonuçları, ekran görüntüleri, ölçümler) |
| [`docs/Operator-El-Kitabi.pdf`](docs/Operator-El-Kitabi.pdf) | Depo personeli için kullanım kılavuzu (ışık renkleri, toplama adımları, sorun giderme) |
| [`docs/Hafta2-ER-Diyagrami.pdf`](docs/Hafta2-ER-Diyagrami.pdf) | Veritabanı ER diyagramı |
| [`docs/GEREKSINIM-IZLEME.md`](docs/GEREKSINIM-IZLEME.md) · [PDF](docs/Gereksinim-Izleme-Matrisi.pdf) | Her gereksinimin kodda ve testte nerede karşılandığı |
| [`docs/KURULUM.md`](docs/KURULUM.md) | Kurulum, yapılandırma, MQTT güvenliği, testler, sorun giderme |

PDF'leri yeniden üretmek:

```bash
npm install -g playwright && npx playwright install chromium   # ilk sefer
node tools/render-pdf.js docs/plan/proje-plani.html docs/plan/Pick-to-Light-Proje-Plani.pdf
node tools/render-pdf.js docs/sunum/sunum.html docs/sunum/Pick-to-Light-Sunum-v2.pdf --slayt
```
