import type { Kutu } from "@/types";
import type { Tespit } from "@/lib/vision";

/** Kameranın aynı sayımı bu kadar ardışık okumada görmesi gerekir; el geçişi gibi anlık değişimler yazılmaz. */
export const KAMERA_STOK_KARARLI_OKUMA = 3;

/** Tanınan tespitleri ürün kimliğine göre sayar. */
export function kameraSayimi(tespitler: Tespit[]): Record<number, number> {
  const sayim: Record<number, number> = {};
  for (const t of tespitler) {
    if (t.urunId == null || (t.durum && t.durum !== "tanindi")) continue;
    sayim[t.urunId] = (sayim[t.urunId] ?? 0) + 1;
  }
  return sayim;
}

export interface SayimYazimi { bolmeId: number; urunAdi: string; eski: number; yeni: number }

/**
 * Stok = kamerada görünen adet. Kamerada görünmeyen ürünün stoğu 0'dır.
 * Toplaması süren (rezerve edilmiş, henüz alınmamış) bölmeye dokunulmaz: o sırada stok siparişe ayrılmıştır,
 * alım teyit edilince kameradaki adet zaten stokla aynı olur.
 */
export function kameraSayimYazimlari(kutular: Kutu[], sayim: Record<number, number>): SayimYazimi[] {
  const yazimlar: SayimYazimi[] = [];
  const gorulenUrun = new Set<number>();
  for (const kutu of kutular) {
    for (const b of kutu.bolmeler ?? []) {
      if (b.urunId == null || b.rezerveAdet > 0) continue;
      // Aynı ürünün birden çok bölmesi varsa kameradaki adet ilkine yazılır, diğerleri 0 olur.
      const yeni = gorulenUrun.has(b.urunId) ? 0 : (sayim[b.urunId] ?? 0);
      gorulenUrun.add(b.urunId);
      if (b.adet !== yeni) yazimlar.push({ bolmeId: b.id, urunAdi: b.urunAdi ?? `Ürün ${b.urunId}`, eski: b.adet, yeni });
    }
  }
  return yazimlar;
}
