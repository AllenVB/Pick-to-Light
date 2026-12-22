import type { PersonelRolu } from "@/types";

/**
 * Uygulamanın gezinme yapısı: her şey beş bölümde toplanır. Yan menüde yalnızca bu bölümler görünür;
 * bölümün sayfaları sayfa üstündeki sekme çubuğunda listelenir. Yönetici sayfaları operatöre gösterilmez
 * (backend yetkileriyle aynı çizgi: `[Authorize(Roles = "ADMIN")]`).
 */
export interface AltSayfa {
  yol: string;
  ad: string;
  /** true: yalnızca yönetici görür. */
  yonetici?: boolean;
}

export interface Bolum {
  id: "siparis" | "kamera";
  ad: string;
  aciklama: string;
  ikon: string;
  /** Yan menüde bölüme tıklanınca açılan sayfa. */
  giris: string;
  /** Bölüme ait dinamik/alt yollar (ör. /siparis/E2E-1 sipariş detayı). */
  onekler: string[];
  sayfalar: AltSayfa[];
}

export const BOLUMLER: Bolum[] = [
  {
    id: "siparis",
    ad: "Siparişler",
    aciklama: "Sipariş oluştur, başlat ve topla",
    ikon: "☰",
    giris: "/siparisler",
    onekler: ["/siparis"],
    sayfalar: [
      { yol: "/siparisler", ad: "Siparişler" },
      { yol: "/siparis/yeni", ad: "Yeni Sipariş" },
    ],
  },
  {
    id: "kamera",
    ad: "Kamera & Stok",
    aciklama: "Stok = kamerada görülen adet",
    ikon: "◉",
    giris: "/kamera",
    onekler: [],
    sayfalar: [
      { yol: "/kamera", ad: "Kamera & Tanıma", yonetici: true },
      { yol: "/ogretim", ad: "Ürün Öğretimi" },
      { yol: "/donanim", ad: "Tartı Bağlantısı", yonetici: true },
    ],
  },
];

function eslesir(yol: string, onek: string): boolean {
  return onek === "/" ? yol === "/" : yol === onek || yol.startsWith(onek + "/");
}

/** Yolun ait olduğu bölüm: en uzun eşleşen önek kazanır (/siparis/yeni → Sipariş, / → Canlı Pano). */
export function bolumBul(yol: string): Bolum | null {
  let en: { bolum: Bolum; uzunluk: number } | null = null;
  for (const b of BOLUMLER) {
    for (const onek of [...b.sayfalar.map((s) => s.yol), ...b.onekler]) {
      if (eslesir(yol, onek) && (!en || onek.length > en.uzunluk)) en = { bolum: b, uzunluk: onek.length };
    }
  }
  return en?.bolum ?? null;
}

export function gorunenSayfalar(bolum: Bolum, rol: PersonelRolu | null): AltSayfa[] {
  const yonetici = rol === "Admin";
  return bolum.sayfalar.filter((s) => !s.yonetici || yonetici);
}

/** Sekme çubuğunda hangi sayfa seçili: en uzun eşleşen sayfa yolu. */
export function seciliSayfa(bolum: Bolum, yol: string): string | null {
  let secili: string | null = null;
  for (const s of bolum.sayfalar) {
    if (eslesir(yol, s.yol) && (!secili || s.yol.length > secili.length)) secili = s.yol;
  }
  return secili;
}
