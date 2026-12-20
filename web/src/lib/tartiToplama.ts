/**
 * Tartıyla (ESP32 v3 kartı) toplama kuralı: siparişteki ürün kartta seçiliyken ekranında tam
 * "-N" görünürse (N = istenen adet) kalem onaylanır. Kart işlemi kendi belleğine kaydederse gelen
 * işlem satırı da aynı kuralla onaylar.
 *
 * Tek okumaya güvenilmez: "-N" art arda TARTI_ONAY_OKUMA farklı rapor boyunca görünmelidir. Onaydan
 * sonra aynı alım ikinci bir siparişi onaylamasın diye o ürün kilitlenir; kart ekranı "-N"den çıkınca
 * (kaydedildi ya da iptal edildi) kilit açılır, kaydedildiyse o işlem satırı da yok sayılır.
 */
import type { DonanimDurumu, TartiStokKalemi } from "@/lib/vision";

/** "-N" kaç farklı kart raporunda (≈0,55 sn arayla) görünmeli. */
export const TARTI_ONAY_OKUMA = 2;

export interface TartiToplamaDurumu {
  /** Bu ekran açılmadan önceki işlemler yok sayılır. */
  tabanIslemNo: number | null;
  /** Kart malzemesi başına art arda "-N" okuması. */
  eslesme: Record<string, { seq: number | null; tekrar: number }>;
  /** Canlı "-N" ile onaylanmış, kartta henüz kaydedilmemiş malzemeler. */
  kilit: Record<string, true>;
}

export const tartiBosDurum = (): TartiToplamaDurumu => ({ tabanIslemNo: null, eslesme: {}, kilit: {} });

export interface TartiIstegi { urunId: number; urunAdi: string; istenen: number }

export type TartiSatirDurumu = "bekle" | "tanimsiz" | "sec" | "ac" | "al" | "eksik" | "fazla" | "onay";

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

export function tartiIsle(onceki: TartiToplamaDurumu, d: DonanimDurumu | null,
  istekler: TartiIstegi[]): TartiSonucu {
  const kart = d?.bagli ? d.kart ?? null : null;
  if (!d || !kart || !kart.taze) {
    return {
      durum: { ...onceki, eslesme: {} }, hazir: false, onaylanacak: [],
      satirlar: istekler.map((i) => ({ ...i, kartAdi: null, durum: "bekle", mesaj: "Tartıdan veri bekleniyor" })),
    };
  }

  const durum: TartiToplamaDurumu = { ...onceki, eslesme: { ...onceki.eslesme }, kilit: { ...onceki.kilit } };
  const taban = durum.tabanIslemNo ?? d.sonIslemNo ?? 0;
  const yeniIslemler = (d.islemler ?? []).filter((i) => i.no > taban);
  durum.tabanIslemNo = Math.max(taban, d.sonIslemNo ?? 0);

  // Kartta kaydedilen işlem: canlı okumayla zaten onaylandıysa yalnızca kilidi kapatır.
  const islemOnayi = new Map<string, number>();
  for (const islem of yeniIslemler) {
    if (durum.kilit[islem.malzeme]) delete durum.kilit[islem.malzeme];
    else islemOnayi.set(islem.malzeme, islem.adet);
  }
  // Kart ekranı onay bekleyen değişimden çıktıysa (iptal) kilit açılır.
  for (const malzeme of Object.keys(durum.kilit))
    if (kart.secili !== malzeme || kart.durum !== "pending") delete durum.kilit[malzeme];

  const onaylanacak: number[] = [];
  const satirlar = istekler.map((i): TartiSatiri => {
    const k = kartUrunu(i.urunAdi, kart.stok);
    if (!k) return { ...i, kartAdi: null, durum: "tanimsiz", mesaj: "Bu ürün tartıda tanımlı değil" };
    const satir = (s: TartiSatirDurumu, mesaj: string): TartiSatiri => ({ ...i, kartAdi: k.ad, durum: s, mesaj });

    const kayitli = islemOnayi.get(k.id);
    if (kayitli !== undefined) {
      if (kayitli === -i.istenen) {
        onaylanacak.push(i.urunId);
        return satir("onay", `Tartı ${kayitli} kaydetti`);
      }
      if (kayitli < 0) return satir(-kayitli > i.istenen ? "fazla" : "eksik",
        `Tartı ${kayitli} kaydetti; ${i.istenen} adet istenmişti`);
    }

    if (kart.secili !== k.id) {
      delete durum.eslesme[k.id];
      return satir("sec", `Tartıda ${k.ad} seçin (kısa basın)`);
    }
    if (durum.kilit[k.id]) return satir("onay", "Onaylandı; tartıda uzun basıp kaydedin");
    if (kart.durum === "ready") return satir("ac", "1,8 sn basılı tutup bırakın: ölçüm açılsın");
    if (kart.durum === "armed") return satir("al", `${i.istenen} adet ${i.urunAdi} alın`);

    const okunan = kart.durum === "pending" && kart.kararli ? kart.bekleyenAdet : null;
    if (okunan === -i.istenen) {
      const e = durum.eslesme[k.id];
      const tekrar = !e ? 1 : e.seq === kart.seq ? e.tekrar : e.tekrar + 1;
      durum.eslesme[k.id] = { seq: kart.seq, tekrar };
      if (tekrar >= TARTI_ONAY_OKUMA) {
        onaylanacak.push(i.urunId);
        durum.kilit[k.id] = true;
        delete durum.eslesme[k.id];
      }
      return satir("onay", `Tartı ${okunan} gösteriyor`);
    }
    delete durum.eslesme[k.id];
    if (okunan !== null && okunan < -i.istenen)
      return satir("fazla", `Tartı ${okunan} gösteriyor: ${-okunan - i.istenen} adet geri koyun`);
    if (okunan !== null && okunan < 0)
      return satir("eksik", `Tartı ${okunan} gösteriyor: ${i.istenen + okunan} adet daha alın`);
    if (okunan !== null && okunan > 0) return satir("fazla", `Tartıya ${okunan} adet kondu; ürün alınmalı`);
    return satir("bekle", "Tartı ölçümü bekleniyor");
  });

  return { durum, hazir: true, satirlar, onaylanacak: [...new Set(onaylanacak)] };
}
