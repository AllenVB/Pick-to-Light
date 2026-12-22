"use client";

/**
 * Görüntü işleme servisi (Python/OpenCV) istemcisi.
 *
 * Servis ayrı bir süreçtir ve kapalı olabilir; bu yüzden tüm çağrılar hata yerine `null`
 * döner. Sistem kamera olmadan da (yalnızca baskülle) çalışmaya devam eder.
 */
export const VISION_URL = process.env.NEXT_PUBLIC_VISION_URL ?? "http://localhost:5100";

export interface Tespit {
  urunId: number | null;
  urunAdi: string | null;
  guven: number;
  kutu: [number, number, number, number];
  alan: number;
  durum?: "tanindi" | "bilinmiyor" | "belirsiz" | "temas" | "ust_uste" | string;
  uyarilar?: string[];
}

export interface BaskinUrun {
  urunId: number;
  urunAdi: string;
  guven: number;
  adet: number;
}

export interface TaniYaniti {
  kaynak: string;
  tespitler: Tespit[];
  baskin: BaskinUrun | null;
  toplamAdet: number;
  uyarilar?: string[];
}

export interface VisionSaglik {
  durum: string;
  kaynak: string;
  kameraAdi?: string | null;
  sanal: boolean;
  kareVar: boolean;
  /** Kamera bağlı, canlı ve siyah/donuk değilse true. */
  kameraHazir?: boolean;
  profilSayisi: number;
  /** "donuk", "kopuk", "siyah_kare" veya "bekliyor": canlı görüntü geçerli değil. */
  kameraSorunu?: "donuk" | "bekliyor" | "kopuk" | "siyah_kare" | null;
  /** Kurulum uyarıları (boş = sağlıklı): karanlik, patlak, duzensiz_isik, bulanik. */
  goruntuUyarilari?: string[];
  /** Referans boş zemin kalibrasyonu etkin mi (diske kaydedilir, servis yeniden başlayınca korunur). */
  zeminKalibreli?: boolean;
  /** Tanımlı sayım alanı sayısı: 0 ise kare tamamen sayılır, değilse yalnızca alanların içi. */
  sayimAlanlari?: number;
  /** Kalibrasyondan sonra kamera ya da kaplar yer değiştirdi: referans kullanılmıyor, yeniden kalibre edilmeli. */
  zeminUyumsuz?: boolean;
  /** Kamera değiştirildiğinde önceki zemin kalibrasyonunun geçersiz olduğunu bildirir. */
  kalibrasyonUyarisi?: string | null;
  /** True ise görüntü öğretme için yeterince net değil (servis öğretmeyi reddeder). */
  netlikDusuk?: boolean;
  /** Seçilebilir görüntü kaynakları: sim, tarayici, kamera:0 ... */
  kaynaklar?: string[];
  /** Hibrit YOLO11-seg arka uç durumu ve güven eşiği. */
  hibrit?: {
    mod: string;
    hibritStrateji?: string;
    yoloAktif: boolean;
    arkaUc: string;
    modelYolu: string | null;
    guvenEsik?: number;
    egitimDurumu: string;
    hata: string | null;
  };
}

/** Kameradaki sayım alanı (ör. bir kabın içi). Koordinatlar kareye oranla 0–1 arasıdır. */
export interface SayimAlani {
  ad: string;
  x: number;
  y: number;
  /** genişlik */
  g: number;
  /** yükseklik */
  h: number;
}

/** "Fotoğraf çek" sonucu: çekilen kare ve karedeki ürünlerin tespiti (aynı kareden). */
export interface FotografSonucu {
  /** Kaydet bu kimlikle çağrılır (sunucu son fotoğrafları kısa süre saklar). */
  fotografId: string;
  kaynak: string;
  /** data:image/jpeg;base64,... */
  goruntu: string;
  genislik: number;
  yukseklik: number;
  tespitler: Tespit[];
  urunler: { urunId: number; urunAdi: string; adet: number }[];
  bilinmeyen: number;
  nesneSayisi: number;
}

/** Kullanıcının doğruladığı, kaydedilmiş fotoğraf. */
export interface FotografKaydi {
  id: number;
  zaman: number;
  onaylayan: string | null;
  urunler: { urunId: number; urunAdi: string; adet: number }[];
  /** Kullanıcı tespit edilen adetleri düzelttiyse true. */
  duzeltildi: boolean;
  ozet: string;
}

/** Birkaç karenin medyanıyla oturmuş sahne sayımı. */
export interface SahneSayimi {
  /** `gizli`: adedin kamerada görünmeyen (altta kalan), tartıdan bulunan kısmı. */
  urunler: { urunId: number; urunAdi: string; adet: number; gizli?: number }[];
  bilinmeyen: number;
  nesneSayisi: number;
  kararli: boolean;
  tartiDurumu?: "uyumlu" | "tamamlandi" | "belirsiz" | "tutarsiz" | "tartisiz";
  uyarilar?: string[];
}

/** USB'deki ESP32 tartısının durumu. */
export interface DonanimDurumu {
  kutuphaneVar: boolean;
  bagli: boolean;
  port: string | null;
  baglantiHatasi: string | null;
  portlar: { ad: string; aciklama: string; kartOlabilir: boolean }[];
  simulasyon: boolean;
  somun: number | null;
  civata: number | null;
  gram: number | null;
  /** true yalnızca kart taze ve doğrulanmış bir ölçüm bildiriyorsa. */
  gecerli: boolean;
  sonVeriSn: number | null;
  mesaj: string | null;
  /** "json": v3 kartı (durum + işlem satırları); "metin": eski kart. */
  protokol?: "json" | "metin" | null;
  kart?: TartiKarti | null;
  /** Kartın belleğine kaydettiği son işlemler (en yenisi sonda). */
  islemler?: TartiIslemi[];
  sonIslemNo?: number;
}

export interface TartiStokKalemi { id: string; ad: string; adet: number | null; birimG: number | null }

export interface TartiKarti {
  /** ready | armed | pending | unstable | blocked | sensor_fault … */
  durum: string;
  secili: string | null;
  kararli: boolean;
  fark: number | null;
  /** Kart ekranında onay bekleyen değişim: 2 civata alınınca -2. */
  bekleyenAdet: number | null;
  mod: string | null;
  seq: number | null;
  stok: TartiStokKalemi[];
  taze: boolean;
}

export interface TartiIslemi {
  no: number;
  malzeme: string;
  ad: string;
  adet: number;
  eskiAdet: number | null;
  yeniAdet: number | null;
}

export type DogrulamaDurumu = "dogru" | "yanlis" | "taninmadi" | "bekliyor" | "belirsiz" | "ogretilmemis";

export interface DogrulamaYaniti {
  durum: DogrulamaDurumu;
  beklenenId: number;
  algilanan: { urunId: number; urunAdi: string | null; guven: number } | null;
  nesneSayisi: number;
  guven: number;
}

export interface OgretilenProfil {
  urunId: number;
  ad: string;
  ornekSayisi: number;
  /** Kaç kez "Örnek ekle"ye basıldı (her çekim birkaç örnek üretir). */
  cekimSayisi: number;
}

/** Bir ürüne yapılan tek öğretme çekimi. */
export interface OgretimCekimi {
  id: string;
  /** Unix saniyesi; eski kayıtlarda bilinmiyor. */
  zaman: number | null;
  ornekSayisi: number;
  goruntuVar: boolean;
}

export interface OgretimUrunu {
  urunId: number;
  ad: string;
  ornekSayisi: number;
  /** En yeni çekim önce. */
  cekimler: OgretimCekimi[];
}

export interface SahneNesnesi {
  tip: "civata" | "somun" | "rondela" | "vida";
  adet: number;
}

async function cagir<T>(yol: string, secenek: RequestInit = {}, zamanAsimiMs = 3000): Promise<T | null> {
  const iptal = new AbortController();
  const sayac = setTimeout(() => iptal.abort(), zamanAsimiMs);
  try {
    const yanit = await fetch(`${VISION_URL}${yol}`, {
      ...secenek,
      headers: { "Content-Type": "application/json", ...secenek.headers },
      signal: iptal.signal,
      cache: "no-store",
    });
    if (!yanit.ok) {
      const govde = await yanit.json().catch(() => ({}));
      throw new Error((govde as { detail?: string }).detail ?? `İstek başarısız (${yanit.status})`);
    }
    return (await yanit.json()) as T;
  } catch (hata) {
    if (hata instanceof Error && hata.name !== "AbortError" && !(hata instanceof TypeError)) throw hata;
    return null;   // servis kapalı / zaman aşımı
  } finally {
    clearTimeout(sayac);
  }
}

/** Tarayıcı kamerasının karesini (JPEG) servise gönderir; başarısızsa sessizce false döner. */
async function kareGonder(kare: Blob): Promise<boolean> {
  const iptal = new AbortController();
  const sayac = setTimeout(() => iptal.abort(), 2000);
  try {
    const yanit = await fetch(`${VISION_URL}/kare`, {
      method: "POST", headers: { "Content-Type": "image/jpeg" }, body: kare, signal: iptal.signal,
    });
    return yanit.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(sayac);
  }
}

export interface KameraCihazi {
  indeks: number;
  tip: string;
  ad: string;
  hamAd: string;
  harici: boolean;
  arkaUc: string;
}

export const vision = {
  kareGonder,
  kameralar: () => cagir<{ aktif: string; aktifAd?: string | null; kameralar: KameraCihazi[] }>("/kameralar", {}, 6000),
  kaynakSec: (tip: string, cihazAdi?: string | null) =>
    cagir<{ kaynak: string; kameraAdi?: string | null; kaynaklar: string[]; kalibrasyonGecersiz?: boolean }>("/kaynak", {
      method: "POST", body: JSON.stringify({ tip, cihazAdi: cihazAdi ?? null }),
    }),
  onizlemeUrl: `${VISION_URL}/onizleme`,
  saglik: () => cagir<VisionSaglik>("/saglik", {}, 1500),
  tani: () => cagir<TaniYaniti>("/tani", {}, 2000),
  fotografCek: () => cagir<FotografSonucu>("/fotograf", { method: "POST" }, 8000),
  /** Kullanıcı ürün ve adetleri doğruladıktan sonra çağrılır; onaysız kayıt oluşmaz. */
  fotografKaydet: (govde: { fotografId: string; onaylayan?: string | null; urunler?: { urunId: number; adet: number }[] }) =>
    cagir<FotografKaydi>("/fotograf/kaydet", { method: "POST", body: JSON.stringify({ ...govde, onaylandi: true }) }, 8000),
  fotografKayitlari: (limit = 5) => cagir<FotografKaydi[]>(`/fotograf/kayitlar?limit=${limit}`),
  fotografKaydiUrl: (id: number) => `${VISION_URL}/fotograf/kayitlar/${id}.jpg`,
  veriOzeti: () =>
    cagir<{ dizin: string; toplam: number; onayli?: number; bolumler: Record<string, number> }>("/veri/ozet"),
  veriKaydet: (bolum: "train" | "val" | "test" = "train", samKullan = true) =>
    cagir<{ dosya: string; bolum: string; taslakEtiketSayisi: number; onayli: boolean; uyari?: string | null; ozet: { toplam: number; onayli?: number } }>(
      "/veri/kaydet", { method: "POST", body: JSON.stringify({ bolum, samKullan }) }, 20000),
  veriListesi: () =>
    cagir<{ bolum: string; dosya: string; etiketSayisi: number; siniflar: number[]; onayli?: boolean; zaman: number }[]>("/veri/liste"),
  veriGoruntuUrl: (bolum: string, dosya: string) =>
    `${VISION_URL}/veri/goruntu/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`,
  veriEtiketOku: (bolum: string, dosya: string) =>
    cagir<{ bolum: string; dosya: string; poligonlar: { sinifId: number; noktalar: [number, number][] }[] }>(
      `/veri/etiket/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`),
  veriEtiketKaydet: (bolum: string, dosya: string, poligonlar: { sinifId: number; noktalar: [number, number][] }[], onayla = true) =>
    cagir<{ etiketSayisi: number; onayli: boolean }>(
      `/veri/etiket/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`,
      { method: "PUT", body: JSON.stringify({ poligonlar, onayla }) }, 8000),
  veriOtoEtiketle: (bolum: string, dosya: string) =>
    cagir<{ poligonlar: { sinifId: number; guven?: number; noktalar: [number, number][] }[] }>(
      `/veri/oto-etiketle/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`,
      { method: "POST" }, 30000),
  veriSamNokta: (bolum: string, dosya: string, x: number, y: number, sinifId: number | null) =>
    cagir<{ sinifId: number; guven: number; noktalar: [number, number][] }>(
      `/veri/sam-nokta/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`,
      { method: "POST", body: JSON.stringify({ x, y, sinifId }) }, 30000),
  veriTopluEtiketleBaslat: () =>
    cagir<{ durum: string; toplam: number; islenen: number; hata: string | null }>("/veri/toplu-etiketle", { method: "POST" }),
  veriTopluEtiketleDurum: () =>
    cagir<{ durum: string; toplam: number; islenen: number; hata: string | null }>("/veri/toplu-etiketle/durum"),
  veriTopluYukle: async (dosyalar: FileList | File[], otoEtiketle = true) => {
    const form = new FormData();
    Array.from(dosyalar).forEach((f) => form.append("dosyalar", f));
    form.append("bolum", "train");
    form.append("otoEtiketle", String(otoEtiketle));
    const yanit = await fetch(`${VISION_URL}/veri/yukle`, { method: "POST", body: form });
    if (!yanit.ok) throw new Error(`Yükleme başarısız (${yanit.status})`);
    return (await yanit.json()) as { yuklenenSayisi: number; ozet: { toplam: number; onayli?: number } };
  },
  veriSil: (bolum: string, dosya: string) =>
    cagir<{ silindi: string }>(`/veri/${encodeURIComponent(bolum)}/${encodeURIComponent(dosya)}`, { method: "DELETE" }),
  veriBolumle: () =>
    cagir<{ cikti: string; yaml: string; train: number; val: number; test: number; grupSayisi: number; negatifSayisi?: number }>(
      "/veri/bolumle", { method: "POST" }, 15000),
  yoloModelYukle: (modelYolu: string | null) =>
    cagir<{ mod: string; yoloAktif: boolean; arkaUc: string; modelYolu: string | null; guvenEsik?: number; egitimDurumu: string; hata: string | null }>(
      "/yolo/model", { method: "POST", body: JSON.stringify({ modelYolu }) }, 15000),
  yoloAyar: (guvenEsik: number) =>
    cagir<{ mod: string; yoloAktif: boolean; arkaUc: string; modelYolu: string | null; guvenEsik: number; egitimDurumu: string; hata: string | null }>(
      "/yolo/ayar", { method: "POST", body: JSON.stringify({ guvenEsik }) }, 5000),
  yoloEgitBaslat: (epochs = 60) =>
    cagir<{ durum: string; loglar: string[]; hata: string | null; ciktiOnnx: string | null }>(
      "/yolo/egit", { method: "POST", body: JSON.stringify({ epochs, otomatikBolumle: true }) }, 10000),
  yoloEgitDurum: () =>
    cagir<{ durum: string; loglar: string[]; hata: string | null; ciktiOnnx: string | null }>("/yolo/egit/durum"),
  yoloDogrula: (bolum = "test", modelYolu?: string | null) =>
    cagir<{
      kaynakTipi: string; goruntuSayisi: number; mAP50: number; precision: number; recall: number;
      f1: number; adetDogrulugu: number; fps: number; ortIslemMs: number; sinifAP50?: Record<string, number>;
    }>("/yolo/dogrula", { method: "POST", body: JSON.stringify({ bolum, modelYolu: modelYolu ?? null }) }, 60000),
  dogrula: (urunId: number) => cagir<DogrulamaYaniti>(`/dogrula/${urunId}`, {}, 2000),
  zeminKalibreEt: (zorla = false) =>
    cagir<{ kalibreli: boolean }>(`/kalibrasyon/zemin${zorla ? "?zorla=true" : ""}`, { method: "POST" }, 8000),
  sahneSayimi: () => cagir<SahneSayimi>("/sahne", {}, 4000),
  donanim: () => cagir<DonanimDurumu>("/donanim", {}, 3000),
  donanimBaglan: (port: string) =>
    cagir<DonanimDurumu>("/donanim/baglan", { method: "POST", body: JSON.stringify({ port }) }, 8000),
  donanimKes: () => cagir<DonanimDurumu>("/donanim/baglan", { method: "DELETE" }),
  donanimDara: () => cagir<{ gonderildi: string }>("/donanim/dara", { method: "POST" }),
  zeminKalibrasyonuSil: () => cagir<{ kalibreli: boolean }>("/kalibrasyon/zemin", { method: "DELETE" }),
  sayimAlanlari: () => cagir<{ kaynak: string; alanlar: SayimAlani[] }>("/alanlar"),
  sayimAlanlariniKaydet: (alanlar: SayimAlani[]) =>
    cagir<{ kaynak: string; alanlar: SayimAlani[] }>("/alanlar", { method: "PUT", body: JSON.stringify({ alanlar }) }),
  profiller: () => cagir<OgretilenProfil[]>("/profiller"),
  ogret: (urunId: number, ad: string) =>
    cagir<{ eklenenOrnek: number; toplamOrnek: number; cekimSayisi: number }>(`/ogret/${urunId}`, {
      method: "POST", body: JSON.stringify({ ad }),
    }),
  /** Fotoğraftaki tek bir nesneyi (kutusuyla) seçilen ürünün örneği olarak öğretir; fotoğraf yeniden tanınır. */
  fotograftanOgret: (fotografId: string, urunId: number, ad: string, kutu: number[]) =>
    cagir<{ ogretim: { cekimSayisi: number; eklenenOrnek: number }; fotograf: FotografSonucu }>(
      `/fotograf/${fotografId}/ogret`, { method: "POST", body: JSON.stringify({ urunId, ad, kutu }) }, 15000),
  fotografiYenidenTani: (fotografId: string) =>
    cagir<FotografSonucu>(`/fotograf/${fotografId}/tani`, { method: "POST" }, 8000),
  ogretmeyiGeriAl: (urunId: number) =>
    cagir<{ toplamOrnek: number; cekimSayisi: number }>(`/ogret/${urunId}/son`, { method: "DELETE" }),
  ogretimListesi: () => cagir<OgretimUrunu[]>("/ogretim", {}, 5000),
  ogretimGoruntuUrl: (kimlik: string) => `${VISION_URL}/ogretim/${encodeURIComponent(kimlik)}.jpg`,
  cekimSil: (urunId: number, kimlik: string) =>
    cagir<{ silindi: string }>(`/ogretim/${urunId}/${encodeURIComponent(kimlik)}`, { method: "DELETE" }),
  cekimTasi: (urunId: number, kimlik: string, hedefId: number, hedefAd: string) =>
    cagir<{ tasindi: string }>(`/ogretim/${urunId}/${encodeURIComponent(kimlik)}/tasi`,
      { method: "POST", body: JSON.stringify({ urunId: hedefId, ad: hedefAd }) }),
  ogretileniSil: (urunId: number) => cagir<{ silindi: number }>(`/ogret/${urunId}`, { method: "DELETE" }),
  simSahne: (nesneler: SahneNesnesi[]) =>
    cagir<{ nesneler: SahneNesnesi[] }>("/sim/sahne", { method: "POST", body: JSON.stringify({ nesneler }) }),
};
