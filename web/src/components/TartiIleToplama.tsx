"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ApiHata, api } from "@/lib/api";
import { vision, type DonanimDurumu } from "@/lib/vision";
import { tartiBosDurum, tartiIsle, type TartiSonucu } from "@/lib/tartiToplama";
import { useToast } from "@/components/Toast";
import type { Kalem } from "@/types";

const YOKLAMA_MS = 700;

const RENK: Record<string, string> = {
  onay: "text-durum-yesil",
  fazla: "text-durum-kirmizi",
  eksik: "text-durum-sari",
  tanimsiz: "text-durum-kirmizi",
};

/**
 * Siparişin ışığı yanan kalemleri için tartıyla (ESP32) toplama: kart ekranında sipariş edilen
 * ürün seçiliyken tam "-N" görünürse ya da kart "-N" işlemini kaydederse kalem teyit edilir.
 */
export function TartiIleToplama({ kalemler, onTeyit, bildir }: {
  kalemler: Kalem[];
  onTeyit: () => Promise<void>;
  /** Verilirse kalem burada onaylanmaz: tartı adedi ölçtüğünde yalnızca bildirilir (çift teyit). */
  bildir?: (urunId: number) => void;
}) {
  const bildirRef = useRef(bildir);
  bildirRef.current = bildir;
  const toast = useToast();
  const [donanim, setDonanim] = useState<DonanimDurumu | null | undefined>(undefined);
  const [sonuc, setSonuc] = useState<TartiSonucu | null>(null);
  const durum = useRef(tartiBosDurum());
  const kalemRef = useRef(kalemler);
  kalemRef.current = kalemler;
  const gonderilen = useRef(new Set<number>());
  const mesgul = useRef(false);

  const yokla = useCallback(async () => {
    if (mesgul.current) return;
    mesgul.current = true;
    try {
      const d = await vision.donanim();
      setDonanim(d);
      const bekleyen = kalemRef.current.filter((k) => !gonderilen.current.has(k.kalemId));
      const istekler = [...new Set(bekleyen.map((k) => k.urunId))].map((urunId) => {
        const ilgili = bekleyen.filter((k) => k.urunId === urunId);
        return { urunId, urunAdi: ilgili[0].urunAdi, istenen: ilgili.reduce((t, k) => t + k.miktar, 0) };
      });
      const yeni = tartiIsle(durum.current, d, istekler);
      durum.current = yeni.durum;
      setSonuc(yeni);

      if (bildirRef.current) {
        for (const urunId of yeni.onaylanacak) bildirRef.current(urunId);
        return;
      }
      for (const urunId of yeni.onaylanacak) {
        const ilgili = bekleyen.filter((k) => k.urunId === urunId);
        ilgili.forEach((k) => gonderilen.current.add(k.kalemId));
        try {
          for (const k of ilgili) await api.kalemTeyit(k.kalemId, "Agirlik");
          toast(`${ilgili[0].urunAdi}: tartıyla onaylandı.`, "basari");
        } catch (h) {
          ilgili.forEach((k) => gonderilen.current.delete(k.kalemId));
          toast(h instanceof ApiHata ? h.message : "Teyit gönderilemedi.", "hata");
        }
        await onTeyit();
      }
    } finally {
      mesgul.current = false;
    }
  }, [onTeyit, toast]);

  useEffect(() => {
    void yokla();
    const t = setInterval(() => void yokla(), YOKLAMA_MS);
    return () => clearInterval(t);
  }, [yokla]);

  if (donanim === undefined) return null;
  // Kart bağlı değilse yalnızca kısa bir not gösterilir; kamera ve manuel teyit çalışmaya devam eder.
  if (!donanim?.bagli || donanim.protokol === "metin") {
    return (
      <p className="ipucu" data-test="tarti-bagli-degil">
        ⚖ {donanim?.protokol === "metin"
          ? "Bağlı tartı eski yazılımda; sipariş onayı için v3 yazılımı gerekir."
          : <>Tartı bağlı değil. Siparişi tartıyla onaylamak için <Link className="underline" href="/donanim">Donanım</Link> sayfasından kartı bağlayın.</>}
      </p>
    );
  }

  return (
    <section className="kart space-y-3" data-test="tarti-toplama" aria-live="polite">
      <h2 className="etiket">⚖ Tartıyla onay</h2>
      {sonuc?.satirlar.map((s) => (
        <div key={s.urunId} data-test="tarti-istegi">
          <p className="text-lg font-bold">{s.istenen} adet {s.urunAdi}
            {s.kartAdi && <span className="ml-2 text-sm font-normal text-slate-400">(tartıda: {s.kartAdi})</span>}
          </p>
          <p className={`text-sm ${RENK[s.durum] ?? "text-slate-400"}`} data-test="tarti-durumu" data-durum={s.durum}>
            {s.mesaj}
          </p>
        </div>
      ))}
      {donanim.mesaj && <p className="ipucu">Tartı: {donanim.mesaj}</p>}
      <p className="ipucu">
        Tartıda ürünü seçin, 1,8 sn basıp ölçümü açın ve istenen adedi alın. Ekranda tam “-adet” görününce
        sipariş onaylanır; sonra tartıda uzun basıp işlemi kaydedin.
      </p>
    </section>
  );
}
