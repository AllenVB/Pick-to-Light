"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiHata, api } from "@/lib/api";
import { vision, type TaniYaniti, type VisionSaglik } from "@/lib/vision";
import { bosDurum, sayimIsle, tabanSil, type ToplamaSonucu } from "@/lib/toplama";
import { KameraGorunumu } from "@/components/KameraGorunumu";
import { useToast } from "@/components/Toast";
import type { Kalem } from "@/types";

const YOKLAMA_MS = 1000;

/**
 * Siparişin ışığı yanan kalemleri için kamerayla toplama: "2 adet Somun alınız" der, kutuda o kadar
 * eksildiğini görünce kalemi teyit eder. Kamera kullanılamazsa kalem kartındaki manuel teyit durur.
 */
export function KameraIleToplama({ kalemler, onTeyit, bildir }: {
  kalemler: Kalem[];
  onTeyit: () => Promise<void>;
  /** Verilirse kalem burada onaylanmaz: kamera adedi doğruladığında yalnızca bildirilir (çift teyit). */
  bildir?: (urunId: number) => void;
}) {
  const bildirRef = useRef(bildir);
  bildirRef.current = bildir;
  const toast = useToast();
  const [saglik, setSaglik] = useState<VisionSaglik | null | undefined>(undefined);
  const [tani, setTani] = useState<TaniYaniti | null>(null);
  const [sonuc, setSonuc] = useState<ToplamaSonucu | null>(null);
  const [notlar, setNotlar] = useState<string[]>([]);
  const [adlar, setAdlar] = useState<Record<number, string>>({});
  const durum = useRef(bosDurum());
  const kalemRef = useRef(kalemler);
  kalemRef.current = kalemler;
  // Teyidi gönderilen kalemler: liste yenilenene kadar ikinci kez gönderilmesin.
  const gonderilen = useRef(new Set<number>());
  const mesgul = useRef(false);
  const oncekiIstenen = useRef<number[]>([]);

  const durumuYenile = useCallback(() => {
    vision.saglik().then(setSaglik);
    vision.tani().then(setTani).catch(() => setTani(null));
  }, []);

  const yokla = useCallback(async () => {
    if (mesgul.current) return;
    mesgul.current = true;
    try {
      const s = await vision.saglik();
      setSaglik(s);
      setTani(s ? await vision.tani().catch(() => null) : null);

      // Canlı görüntü yoksa son karenin sayımı eskidir; kalibrasyon kaymışsa sayım güvenilmezdir: değerlendirilmez.
      const sahne = s && !s.kameraSorunu && !s.zeminUyumsuz ? await vision.sahneSayimi().catch(() => null) : null;
      if (!sahne) { setSonuc(null); durum.current = { ...durum.current, sonImza: "", tekrar: 0 }; return; }

      setNotlar(sahne.uyarilar ?? []);
      const bekleyen = kalemRef.current.filter((k) => !gonderilen.current.has(k.kalemId));
      const istenenler: Record<number, number> = {};
      for (const k of bekleyen) istenenler[k.urunId] = (istenenler[k.urunId] ?? 0) + k.miktar;

      // Onaylanıp listeden çıkan ürünün eksilmesi "yanlış ürün alındı" sayılıp kalan ürünleri engellemesin.
      for (const id of oncekiIstenen.current)
        if (!(id in istenenler)) durum.current = tabanSil(durum.current, id);
      oncekiIstenen.current = Object.keys(istenenler).map(Number);

      const yeni = sayimIsle(durum.current, sahne, istenenler);
      durum.current = yeni.durum;
      setSonuc(yeni);
      setAdlar((o) => ({ ...o, ...Object.fromEntries(sahne.urunler.map((u) => [u.urunId, u.urunAdi])) }));

      if (bildirRef.current) {
        for (const urunId of yeni.onaylanacak) bildirRef.current(urunId);
        return;
      }
      for (const urunId of yeni.onaylanacak) {
        const ilgili = bekleyen.filter((k) => k.urunId === urunId);
        ilgili.forEach((k) => gonderilen.current.add(k.kalemId));
        try {
          for (const k of ilgili) await api.kalemTeyit(k.kalemId);
          toast(`${ilgili[0].urunAdi}: alım onaylandı.`, "basari");
          durum.current = tabanSil(durum.current, urunId);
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

  const urunAdi = (id: number) => kalemler.find((k) => k.urunId === id)?.urunAdi ?? adlar[id] ?? `Ürün ${id}`;

  // Görüntü gelmeden de ne alınacağı yazılır.
  const istekler = [...new Set(kalemler.map((k) => k.urunId))].map((id) => ({
    urunId: id,
    adet: kalemler.filter((k) => k.urunId === id).reduce((t, k) => t + k.miktar, 0),
    satir: sonuc?.satirlar.find((s) => s.urunId === id),
  }));

  return (
    <section className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]" data-test="kamera-toplama">
      <KameraGorunumu saglik={saglik} tani={tani} yenile={durumuYenile} otomatikAc />

      <div className="kart space-y-4" aria-live="polite">
        {istekler.map(({ urunId, adet, satir }) => (
          <div key={urunId} data-test="toplama-istegi">
            <p className="text-3xl font-extrabold leading-tight">{adet} adet {urunAdi(urunId)} alınız</p>
            <p className={`mt-1 text-sm ${satir && (satir.yetersiz || (satir.alinan ?? 0) > adet) ? "text-durum-kirmizi" : "text-slate-400"}`}
              data-test="toplama-durumu">
              {!satir || !sonuc?.oturdu
                ? "Sayılıyor… ellerinizi kameranın önünden çekin."
                : satir.yetersiz
                  ? `Kamera yalnızca ${satir.gorunen} adet görüyor. Ürünleri birbirine değmeyecek şekilde yerleştirin.`
                  : (satir.alinan ?? 0) > adet
                    ? `Fazla aldınız: ${(satir.alinan ?? 0) - adet} adedini geri koyun.`
                    : `Alınan: ${satir.alinan ?? 0} / ${adet} · kapta ${satir.gorunen} adet`}
            </p>
          </div>
        ))}

        {sonuc?.yanlisEksilen.map((id) => (
          <p key={id} className="rounded-lg bg-durum-kirmizi/10 px-3 py-2 text-sm text-durum-kirmizi" data-test="yanlis-eksilen">
            ✕ {urunAdi(id)} eksildi; bu siparişte yok, geri koyun.
          </p>
        ))}
        {notlar.map((n) => (
          <p key={n} className="ipucu" data-test="sayim-notu">{n}</p>
        ))}
        {sonuc?.engel && (
          <p className="rounded-lg bg-durum-sari/10 px-3 py-2 text-sm text-durum-sari">
            ⚠ Karede tanınmayan bir nesne var (el ya da düşen parça). Kaldırınca sayım devam eder.
          </p>
        )}
        {saglik?.zeminUyumsuz && (
          <p className="rounded-lg bg-durum-kirmizi/10 px-3 py-2 text-sm text-durum-kirmizi" data-test="toplama-kalibrasyon">
            ✕ Kamera ya da kaplar kaydı: sayım durdu. Kapları boşaltıp “Boş zemini kalibre et” deyin.
          </p>
        )}
        {saglik === null && <p className="text-sm text-durum-kirmizi">Kamera servisine ulaşılamıyor.</p>}

        <button className="dugme-ikincil dugme-kucuk" data-test="yeniden-say"
          onClick={() => { durum.current = bosDurum(); setSonuc(null); }}>
          Yeniden say
        </button>
        <p className="ipucu">
          Önce ürünler kutudayken sayım alınır, sonra istenen adet kadar alın. Kamera çalışmazsa kalem
          kartındaki “Manuel teyit” kullanılabilir.
        </p>
      </div>
    </section>
  );
}
