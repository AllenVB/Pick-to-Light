/**
 * Tartıyla (ESP32 v3 kartı) toplama kuralı: alınan ürün, toplam ağırlığın düşüşünden anlaşılır.
 *
 * Kartın kendi "seç / ölçümü aç / onayla" adımları kullanılmaz: civata–somun düzeninde ölçümü bilgisayarın,
 * pil–kanca düzeninde düğmenin başlatması gerekir ve sipariş bu adımları bekleyip takılıyordu. Kart her
 * durumda toplam ağırlığı ve birim ağırlıkları gönderir; düzen ne olursa olsun bu ikisi yeterlidir.
 *
 * - Ekran açılınca oturmuş ilk ağırlık taban alınır.
 * - Düşüş siparişin tamamına uyuyorsa hepsi, yalnızca tek bir ürün bileşimine uyuyorsa o ürünler onaylanır.
 *   Birden çok bileşim uyuyorsa (ör. 1 pil 11 g, 1 kanca 10 g) kalan ürünlerin alınması beklenir.
 * - Tek okumaya güvenilmez: art arda TARTI_ONAY_OKUMA farklı kararlı raporun aynı ağırlığı göstermesi gerekir.
 */
import type { DonanimDurumu, TartiStokKalemi } from "@/lib/vision";

/** Ağırlık kaç farklı kart raporunda (≈0,55 sn arayla) aynı kalmalı. */
export const TARTI_ONAY_OKUMA = 2;
/** Art arda raporlar bu kadar gram içinde kalırsa ağırlık oturmuştur. */
const OTURMA_G = 1.5;
const TOLERANS_ASGARI_G = 2.5;
/** En hafif iki ürün 10 g ve 11 g: tolerans yarım ürünü geçmemelidir. */
const TOLERANS_AZAMI_G = 4.5;
const TOLERANS_ORANI = 0.03;

export interface TartiToplamaDurumu {
  tabanG: number | null;
  aday: { gram: number; seq: number | null; tekrar: number } | null;
  /** Tartının onayladığı ürünler; ağırlıkları tabandan düşülmüştür. */
  onaylanan: Record<number, true>;
  /** Önceki yoklamada beklenen ağırlıklar: başka yolla onaylanıp listeden çıkan ürünü tabandan düşmek için. */
  beklenen: Record<number, number>;
}

export const tartiBosDurum = (): TartiToplamaDurumu => ({ tabanG: null, aday: null, onaylanan: {}, beklenen: {} });

export interface TartiIstegi { urunId: number; urunAdi: string; istenen: number }

export type TartiSatirDurumu = "bekle" | "tanimsiz" | "al" | "eksik" | "fazla" | "onay";

export interface TartiSatiri extends TartiIstegi {
  kartAdi: string | null;
  durum: TartiSatirDurumu;
  mesaj: string;
}

export interface TartiSonucu {
  durum: TartiToplamaDurumu;
  /** Karta ulaşılıyor ve güncel rapor var mı. */
  hazir: boolean;
  satirlar: TartiSatiri[];
  /** Onaylanacak ürünler (urunId). */
  onaylanacak: number[];
}

/** "Kancalı Vida" -> "kancali vida" */
export function sade(metin: string): string {
  return metin.replace(/ı/g, "i").replace(/İ/g, "i").normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}

/** Sistemdeki ürünün karttaki karşılığı: ürün adının ilk kelimesi kart adının bir kelimesidir. */
export function kartUrunu(urunAdi: string, stok: TartiStokKalemi[]): TartiStokKalemi | null {
  const anahtar = sade(urunAdi).split(/\s+/)[0];
  if (!anahtar) return null;
  return stok.find((u) => sade(u.ad).split(/\s+/).includes(anahtar) || sade(u.id) === anahtar) ?? null;
}

const tolerans = (gram: number) => Math.min(TOLERANS_AZAMI_G, Math.max(TOLERANS_ASGARI_G, gram * TOLERANS_ORANI));
const uyar = (olculen: number, beklenen: number) => Math.abs(olculen - beklenen) <= tolerans(beklenen);

interface Beklenen { urunId: number; gram: number }

/** Düşüşe uyan ürünler: önce siparişin tamamı, sonra tek anlamlı bir alt küme. Belirsizse boş. */
function uyanUrunler(dusus: number, bekleyen: Beklenen[]): Beklenen[] {
  const toplam = (l: Beklenen[]) => l.reduce((t, b) => t + b.gram, 0);
  if (!bekleyen.length) return [];
  if (uyar(dusus, toplam(bekleyen))) return bekleyen;
  if (bekleyen.length > 8) return [];
  const uyanlar: Beklenen[][] = [];
  for (let m = 1; m < (1 << bekleyen.length) - 1; m++) {
    const kume = bekleyen.filter((_, i) => m & (1 << i));
    if (uyar(dusus, toplam(kume))) uyanlar.push(kume);
  }
  return uyanlar.length === 1 ? uyanlar[0] : [];
}

export function tartiIsle(onceki: TartiToplamaDurumu, d: DonanimDurumu | null,
  istekler: TartiIstegi[]): TartiSonucu {
  const kart = d?.bagli ? d.kart ?? null : null;
  if (!d || !kart || !kart.taze || d.gram === null) {
    return {
      durum: { ...onceki, aday: null }, hazir: false, onaylanacak: [],
      satirlar: istekler.map((i) => ({ ...i, kartAdi: null, durum: "bekle", mesaj: "Tartıdan veri bekleniyor" })),
    };
  }

  const durum: TartiToplamaDurumu = { ...onceki, onaylanan: { ...onceki.onaylanan } };
  const urunler = istekler.map((i) => {
    const k = kartUrunu(i.urunAdi, kart.stok);
    return { ...i, kartAdi: k?.ad ?? null, birimG: k?.birimG && k.birimG > 0 ? k.birimG : null };
  });

  // Ağırlık oturdu mu: art arda farklı kararlı raporlar aynı değeri göstermeli.
  const gram = d.gram;
  if (!kart.kararli) durum.aday = null;
  else if (!durum.aday || Math.abs(durum.aday.gram - gram) > OTURMA_G) durum.aday = { gram, seq: kart.seq, tekrar: 1 };
  else if (durum.aday.seq !== kart.seq) durum.aday = { ...durum.aday, seq: kart.seq, tekrar: durum.aday.tekrar + 1 };
  const oturdu = (durum.aday?.tekrar ?? 0) >= TARTI_ONAY_OKUMA;

  // Taban, sipariş açıldıktan sonra ürün eklenirse yükselir; alınan ürünle asla düşmez.
  if (oturdu && (durum.tabanG === null || gram > durum.tabanG + TOLERANS_AZAMI_G)) durum.tabanG = gram;

  // Elle / başka yolla onaylanıp listeden çıkan ürün gerçekten alındıysa ağırlığı kalanlara yazılmaz.
  for (const [id, agirlik] of Object.entries(onceki.beklenen)) {
    if (urunler.some((u) => u.urunId === Number(id)) || durum.onaylanan[Number(id)] || durum.tabanG === null) continue;
    if (durum.tabanG - gram >= agirlik - tolerans(agirlik)) durum.tabanG -= agirlik;
  }

  const bekleyen = urunler
    .filter((u) => u.birimG !== null && !durum.onaylanan[u.urunId])
    .map((u) => ({ urunId: u.urunId, gram: u.istenen * u.birimG! }));
  const onaylanacak = oturdu && durum.tabanG !== null ? uyanUrunler(durum.tabanG - gram, bekleyen) : [];
  for (const b of onaylanacak) {
    durum.onaylanan[b.urunId] = true;
    durum.tabanG! -= b.gram;
  }
  const kalan = bekleyen.filter((b) => !durum.onaylanan[b.urunId]);
  durum.beklenen = Object.fromEntries(kalan.map((b) => [b.urunId, b.gram]));

  const dusus = durum.tabanG === null ? 0 : durum.tabanG - gram;
  const kalanG = kalan.reduce((t, b) => t + b.gram, 0);
  const satirlar = urunler.map((u): TartiSatiri => {
    const satir = (s: TartiSatirDurumu, mesaj: string): TartiSatiri =>
      ({ urunId: u.urunId, urunAdi: u.urunAdi, istenen: u.istenen, kartAdi: u.kartAdi, durum: s, mesaj });
    if (durum.onaylanan[u.urunId]) return satir("onay", `Tartı: ${u.istenen} adet alındı`);
    if (u.birimG === null) return satir("tanimsiz", "Bu ürün tartıda tanımlı değil");
    if (durum.tabanG === null) return satir("bekle", "Tartı başlangıç ağırlığını ölçüyor");
    if (!oturdu) return satir("bekle", "Tartının oturması bekleniyor");
    if (dusus <= TOLERANS_AZAMI_G) return satir("al", `${u.istenen} adet ${u.urunAdi} alın`);
    if (kalan.length === 1) {
      const adet = Math.round(dusus / u.birimG);
      if (adet > 0 && uyar(dusus, adet * u.birimG))
        return adet < u.istenen
          ? satir("eksik", `Tartı: ${adet} adet alındı; ${u.istenen - adet} adet daha alın`)
          : satir("fazla", `Tartı: ${adet} adet alındı; ${adet - u.istenen} adet geri koyun`);
    }
    return dusus > kalanG + tolerans(kalanG)
      ? satir("fazla", `Tartı: ${Math.round(dusus)} g alındı, ${Math.round(kalanG)} g bekleniyordu; fazlasını geri koyun`)
      : satir("eksik", `Tartı: ${Math.round(dusus)} g alındı, ${Math.round(kalanG)} g bekleniyor`);
  });

  return { durum, hazir: true, satirlar, onaylanacak: onaylanacak.map((b) => b.urunId) };
}
