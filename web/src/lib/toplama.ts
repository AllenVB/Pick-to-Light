/**
 * Kamerayla toplama kuralı: kutudaki ürünlerden istenen adet kadar eksildiğinde kalem onaylanır.
 *
 * Tek karedeki sayıma güvenilmez (el, gölge, titreşim): yalnızca art arda aynı kalan sayımlar
 * değerlendirilir. İlk oturan sayım "taban"dır; eksilme tabana göre ölçülür.
 */
import type { SahneSayimi } from "@/lib/vision";

/** Bir sayımın değerlendirilmesi için art arda kaç kez aynı gelmesi gerekir (≈1 sn aralıkla). */
export const ONAY_OKUMA = 3;
/** Tabanı YUKARI güncellemek için gereken okuma: kısa süreli hayalet tespit tabanı şişirmesin. */
export const ARTIS_OKUMA = 6;

export interface ToplamaDurumu {
  /** Ürün başına başlangıç adedi. */
  taban: Record<number, number>;
  /** Kare başına tanınmayan nesne sayısının tabanı (el ya da yabancı cisim bunu artırır). */
  tabanBilinmeyen: number | null;
  sonImza: string;
  tekrar: number;
}

export const bosDurum = (): ToplamaDurumu => ({ taban: {}, tabanBilinmeyen: null, sonImza: "", tekrar: 0 });

export interface UrunSatiri {
  urunId: number;
  istenen: number;
  /** Henüz taban alınmadıysa null. */
  alinan: number | null;
  /** Şu an kameranın gördüğü adet. */
  gorunen: number;
  /** Taban, istenen adetten az: kutuda yeterince ürün görünmüyor. */
  yetersiz: boolean;
}

export interface ToplamaSonucu {
  durum: ToplamaDurumu;
  /** Sayım oturdu mu; oturmadıysa hiçbir ürün onaylanmaz. */
  oturdu: boolean;
  satirlar: UrunSatiri[];
  /** Siparişte olmadığı halde eksilen ürünler. */
  yanlisEksilen: number[];
  /** Karede tabana göre fazladan tanınmayan nesne var (el, düşen parça). */
  engel: boolean;
  /** Bu okumada onaylanacak ürünler. */
  onaylanacak: number[];
}

/**
 * Yeni bir sahne sayımını işler. `istenenler` urunId → alınması gereken adet.
 * Girdi durumu değiştirilmez; yeni durum döner.
 */
export function sayimIsle(
  onceki: ToplamaDurumu,
  sahne: SahneSayimi,
  istenenler: Record<number, number>,
): ToplamaSonucu {
  const adet: Record<number, number> = {};
  for (const u of sahne.urunler) adet[u.urunId] = u.adet;

  const imza = JSON.stringify([Object.entries(adet).sort(), sahne.bilinmeyen]);
  const tekrar = !sahne.kararli ? 0 : imza === onceki.sonImza ? onceki.tekrar + 1 : 1;
  const oturdu = tekrar >= ONAY_OKUMA;

  const taban = { ...onceki.taban };
  let tabanBilinmeyen = onceki.tabanBilinmeyen;

  const idler = new Set<number>([
    ...Object.keys(taban).map(Number), ...Object.keys(adet).map(Number), ...Object.keys(istenenler).map(Number),
  ]);

  if (oturdu) {
    // İlk oturan sayım tanınmayanların da tabanıdır; sonradan azalırsa taban da azalır.
    tabanBilinmeyen = tabanBilinmeyen === null ? sahne.bilinmeyen : Math.min(tabanBilinmeyen, sahne.bilinmeyen);
    for (const id of idler) {
      const simdi = adet[id] ?? 0;
      if (taban[id] === undefined) {
        // Hiç görünmeyen ürün için taban yazılmaz: kutuya sonradan konunca hemen alınsın.
        if (simdi > 0) taban[id] = simdi;
      } else if (simdi > taban[id] && tekrar >= ARTIS_OKUMA) {
        taban[id] = simdi;
      }
    }
  }

  const engel = tabanBilinmeyen !== null && sahne.bilinmeyen > tabanBilinmeyen;

  const satirlar: UrunSatiri[] = Object.entries(istenenler).map(([id, istenen]) => {
    const urunId = Number(id);
    const gorunen = adet[urunId] ?? 0;
    const t = taban[urunId];
    return {
      urunId,
      istenen,
      gorunen,
      alinan: t === undefined ? null : Math.max(0, t - gorunen),
      yetersiz: (t ?? gorunen) < istenen,
    };
  });

  const yanlisEksilen = oturdu
    ? Object.keys(taban).map(Number).filter((id) => !(id in istenenler) && (adet[id] ?? 0) < taban[id])
    : [];

  const onaylanacak = oturdu && !engel && yanlisEksilen.length === 0
    ? satirlar.filter((s) => s.alinan === s.istenen).map((s) => s.urunId)
    : [];

  return { durum: { taban, tabanBilinmeyen, sonImza: imza, tekrar }, oturdu, satirlar, yanlisEksilen, engel, onaylanacak };
}

/** Onaylanan ürünün tabanı silinir: aynı üründen yeni kalem gelirse sayım baştan alınır. */
export function tabanSil(durum: ToplamaDurumu, urunId: number): ToplamaDurumu {
  const taban = { ...durum.taban };
  delete taban[urunId];
  return { ...durum, taban, sonImza: "", tekrar: 0 };
}
