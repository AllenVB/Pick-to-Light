import type { Kutu } from "@/types";
import type { SahneSayimi } from "@/lib/vision";

/** Kameranın aynı sayımı bu kadar ardışık okumada görmesi gerekir; el geçişi gibi anlık değişimler yazılmaz. */
export const KAMERA_STOK_KARARLI_OKUMA = 3;

/** Sahnedeki adetler: kameranın gördükleri ve altta kalıp tartıdan bulunanlar. */
export function kameraSayimi(sahne: SahneSayimi): Record<number, number> {
  return Object.fromEntries(sahne.urunler.map((u) => [u.urunId, u.adet]));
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
