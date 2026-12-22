"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiHata, api } from "@/lib/api";
import { vision } from "@/lib/vision";
import { KameraIleToplama } from "@/components/KameraIleToplama";
import { TartiIleToplama } from "@/components/TartiIleToplama";
import { useToast } from "@/components/Toast";
import type { Kalem } from "@/types";

const TARTI_YOKLAMA_MS = 2000;
/** Bağlı kart art arda bu kadar yoklamada ağırlık vermezse kamera tek başına onaylar (sipariş takılmaz). */
const TARTI_SESSIZ_YOKLAMA = 4;

/**
 * Çift teyitli toplama: ürünler kaplardan alınınca tartı (ESP32) "x adet alındı" der, kamera da kapta aynı
 * adedin eksildiğini görür; ikisi birlikte doğrulayınca kalem onaylanır ve kalemler bitince sipariş biter.
 * Tartı bağlı değilse kamera tek başına onaylar (ekranda yazılır).
 *
 * `kalemler` ışığı yanan ve sırada bekleyen kalemlerdir: hepsi baştan izlenir. Sıradaki kalemin ürünü önceden
 * alındıysa "tamam" işareti saklanır ve ışığı yandığı anda (önceki kalem onaylanınca) teyit gönderilir.
 */
export function CiftTeyitliToplama({ kalemler, onTeyit }: { kalemler: Kalem[]; onTeyit: () => Promise<void> }) {
  const toast = useToast();
  const [tartiBagli, setTartiBagli] = useState<boolean | null>(null);
  const [tartiTamam, setTartiTamam] = useState<Record<number, true>>({});
  const [kameraTamam, setKameraTamam] = useState<Record<number, true>>({});
  const gonderilen = useRef(new Set<number>());

  useEffect(() => {
    let iptal = false;
    let sessiz = 0;
    const yokla = () => vision.donanim()
      .then((d) => {
        if (iptal) return;
        const bagli = !!d?.bagli && d.protokol === "json";
        sessiz = bagli && !(d?.kart?.taze && d.gram !== null) ? sessiz + 1 : 0;
        setTartiBagli(bagli && sessiz < TARTI_SESSIZ_YOKLAMA);
      })
      .catch(() => { if (!iptal) setTartiBagli(false); });
    void yokla();
    const t = setInterval(yokla, TARTI_YOKLAMA_MS);
    return () => { iptal = true; clearInterval(t); };
  }, []);

  const tartiBildir = useCallback((id: number) => setTartiTamam((o) => (o[id] ? o : { ...o, [id]: true })), []);
  const kameraBildir = useCallback((id: number) => setKameraTamam((o) => (o[id] ? o : { ...o, [id]: true })), []);

  const urunler = [...new Set(kalemler.map((k) => k.urunId))].map((urunId) => {
    const ilgili = kalemler.filter((k) => k.urunId === urunId);
    return { urunId, urunAdi: ilgili[0].urunAdi, adet: ilgili.reduce((t, k) => t + k.miktar, 0), ilgili };
  });

  useEffect(() => {
    if (tartiBagli === null) return;
    for (const u of urunler) {
      const tamam = kameraTamam[u.urunId] && (tartiTamam[u.urunId] || !tartiBagli);
      // Yalnızca ışığı yanan kalem teyit edilebilir; sıradaki, ışığı yanınca bir sonraki çizimde gider.
      const gidecek = u.ilgili.filter((k) => k.durum === "IsikYandi" && !gonderilen.current.has(k.kalemId));
      if (!tamam || !gidecek.length) continue;
      gidecek.forEach((k) => gonderilen.current.add(k.kalemId));
      void (async () => {
        try {
          for (const k of gidecek) await api.kalemTeyit(k.kalemId, tartiBagli ? "Agirlik" : "Manuel");
          toast(`${u.urunAdi}: ${u.adet} adet ${tartiBagli ? "tartı ve kamerayla" : "kamerayla"} onaylandı.`, "basari");
        } catch (h) {
          gidecek.forEach((k) => gonderilen.current.delete(k.kalemId));
          toast(h instanceof ApiHata ? h.message : "Teyit gönderilemedi.", "hata");
        }
        await onTeyit();
      })();
    }
  });

  const isaret = (tamam: boolean | undefined) => (tamam ? "✓" : "…");

  return (
    <div className="space-y-4">
      <section className="kart space-y-2" data-test="cift-teyit" aria-live="polite">
        <h2 className="etiket">Paketleme · ürünleri kaplardan alın</h2>
        {urunler.map((u) => (
          <div key={u.urunId} className="flex flex-wrap items-baseline gap-x-4 gap-y-1" data-test="cift-teyit-satiri">
            <p className="text-2xl font-extrabold">{u.adet} adet {u.urunAdi}</p>
            <span className={`text-sm font-bold ${tartiTamam[u.urunId] ? "text-durum-yesil" : "text-slate-400"}`}
              data-test="tarti-teyidi">
              ⚖ Tartı {tartiBagli === false ? "bağlı değil" : isaret(tartiTamam[u.urunId])}
            </span>
            <span className={`text-sm font-bold ${kameraTamam[u.urunId] ? "text-durum-yesil" : "text-slate-400"}`}
              data-test="kamera-teyidi">
              📷 Kamera {isaret(kameraTamam[u.urunId])}
            </span>
          </div>
        ))}
        <p className="ipucu">
          {tartiBagli === false
            ? "Tartı bağlı değil: kamera alınan adedi doğrulayınca kalem onaylanır."
            : "Tartı alınan adedi ölçer, kamera aynı adedin kaptan eksildiğini görür; ikisi de ✓ olunca kalem onaylanır."}
        </p>
      </section>
      <TartiIleToplama kalemler={kalemler} onTeyit={onTeyit} bildir={tartiBildir} />
      <KameraIleToplama kalemler={kalemler} onTeyit={onTeyit} bildir={kameraBildir} />
    </div>
  );
}
