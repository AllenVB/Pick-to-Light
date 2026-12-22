"use client";

import { useEffect, useRef } from "react";
import { usePathname } from "next/navigation";
import { api, oturumOku } from "@/lib/api";
import { vision } from "@/lib/vision";
import { KAMERA_STOK_KARARLI_OKUMA, kameraSayimYazimlari, kameraSayimi } from "@/lib/kameraStok";
import { useToast } from "@/components/Toast";

const ARALIK_MS = 1200;

/**
 * Arka planda çalışır: stok, kameranın gördüğü adettir. Kamera aynı sayımı birkaç kez üst üste gördüğünde
 * farklı olan bölmelerin stoğu sayımla kameradaki adede eşitlenir. Kamera görüntü vermiyorsa hiçbir şey yazılmaz.
 */
export function KameraStokEsitleyici() {
  const yol = usePathname();
  const toast = useToast();
  const son = useRef<{ anahtar: string; tekrar: number }>({ anahtar: "", tekrar: 0 });
  const mesgul = useRef(false);

  useEffect(() => {
    if (yol === "/giris") return;
    let iptal = false;

    async function tur() {
      if (mesgul.current || !oturumOku()) return;
      mesgul.current = true;
      try {
        const saglik = await vision.saglik();
        // Sanal sahne stoğa yazılmaz. Kamerada hiç ürün yoksa da yazılmaz: kaynak değişimi ya da boş/eski kare
        // bütün stoğu sıfırlamasın (stok tükenince son ürün siparişle alınır, sayım gerekmez).
        const sahne = saglik?.kareVar && saglik.kameraHazir !== false && !saglik.kameraSorunu && !saglik.sanal
          ? await vision.sahneSayimi()
          : null;
        if (!sahne || sahne.urunler.length === 0 || !sahne.kararli) {
          son.current = { anahtar: "", tekrar: 0 };
          return;
        }
        const sayim = kameraSayimi(sahne);
        const anahtar = JSON.stringify(Object.entries(sayim).sort());
        son.current = anahtar === son.current.anahtar
          ? { anahtar, tekrar: son.current.tekrar + 1 }
          : { anahtar, tekrar: 1 };
        if (son.current.tekrar < KAMERA_STOK_KARARLI_OKUMA) return;

        const yazimlar = kameraSayimYazimlari(await api.stokDurumu(), sayim);
        for (const y of yazimlar) {
          if (iptal) return;
          await api.stokSayim(y.bolmeId, y.yeni, "Kamera sayımı");
          toast(`${y.urunAdi}: stok kameraya göre ${y.eski} → ${y.yeni}`, "bilgi");
        }
      } catch {
        // Kamera ya da API geçici olarak yanıt vermedi; bir sonraki turda yeniden denenir.
      } finally {
        mesgul.current = false;
      }
    }

    const zamanlayici = setInterval(tur, ARALIK_MS);
    return () => { iptal = true; clearInterval(zamanlayici); };
  }, [yol, toast]);

  return null;
}
