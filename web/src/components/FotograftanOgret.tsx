"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { vision, type FotografSonucu } from "@/lib/vision";
import { useToast } from "@/components/Toast";
import type { Urun } from "@/types";

/** Bir ürünün güvenilir tanınması için önerilen çekim sayısı (Öğretme kartıyla aynı). */
const ONERILEN_CEKIM = 5;

interface SonOgretim { urunId: number; ad: string; cekim: number }

/**
 * Fotoğraftan öğretme: fotoğraftaki her nesne numaralanır (#1, #2…). Tanınmayan ya da yanlış tanınan
 * nesne için doğru ürün seçilip "Öğret" denir; yalnızca o nesne örnek olarak kaydedilir ve fotoğraf
 * yeni bilgiyle yeniden tanınır. Yanlış öğretim "Geri al" ile silinir.
 */
export function FotograftanOgret({ foto, setFoto, kapat }: {
  foto: FotografSonucu;
  setFoto: (f: FotografSonucu) => void;
  kapat: () => void;
}) {
  const toast = useToast();
  const [urunler, setUrunler] = useState<Urun[]>([]);
  const [secim, setSecim] = useState<Record<number, number | "">>({});
  const [islemde, setIslemde] = useState<number | "geri" | null>(null);
  const [son, setSon] = useState<SonOgretim | null>(null);

  useEffect(() => {
    api.urunler().then((u) => setUrunler([...u].sort((a, b) => a.ad.localeCompare(b.ad, "tr")))).catch(() => undefined);
  }, []);

  // Yeni fotoğraf ya da yeniden tanıma: seçimler tanınan ürünle başlar (yanlışsa kullanıcı değiştirir).
  useEffect(() => {
    setSecim(Object.fromEntries(foto.tespitler.map((t, i) => [i, t.urunId ?? ""])));
  }, [foto]);

  async function ogret(i: number) {
    const urun = urunler.find((u) => u.id === secim[i]);
    if (!urun) return;
    setIslemde(i);
    try {
      const y = await vision.fotograftanOgret(foto.fotografId, urun.id, urun.ad, foto.tespitler[i].kutu);
      if (!y) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      setFoto(y.fotograf);
      setSon({ urunId: urun.id, ad: urun.ad, cekim: y.ogretim.cekimSayisi });
      toast(`#${i + 1} ${urun.ad} olarak öğretildi (çekim ${y.ogretim.cekimSayisi}).`, "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Öğretme başarısız.", "hata");
    } finally {
      setIslemde(null);
    }
  }

  async function geriAl() {
    if (!son) return;
    setIslemde("geri");
    try {
      await vision.ogretmeyiGeriAl(son.urunId);
      const yeni = await vision.fotografiYenidenTani(foto.fotografId);
      if (yeni) setFoto(yeni);
      toast(`${son.ad} için son öğretim geri alındı.`, "basari");
      setSon(null);
    } catch (h) {
      toast(h instanceof Error ? h.message : "Geri alınamadı.", "hata");
    } finally {
      setIslemde(null);
    }
  }

  return (
    <div className="space-y-3 rounded-lg border border-marka-acik/50 bg-marka/10 p-3" data-test="fotograftan-ogret">
      <div className="flex items-center justify-between gap-2">
        <p className="etiket">Fotoğraftan öğret</p>
        <button className="dugme-ikincil dugme-kucuk" onClick={kapat}>Kapat</button>
      </div>

      {foto.tespitler.length === 0 ? (
        <p className="text-sm text-slate-400">
          Fotoğrafta nesne bulunamadı. Ürünü zemine (sayım alanı varsa alanın içine) koyup yeniden çekin.
        </p>
      ) : (
        <>
          <p className="text-sm">
            Tanınmayan ya da yanlış tanınan nesnenin doğru ürününü seçip <b>Öğret</b>&apos;e basın.
            Her öğretim bir çekim sayılır; ürünü farklı açılarda {ONERILEN_CEKIM} kez öğretmek tanımayı sağlamlaştırır.
          </p>
          <ul className="space-y-2">
            {foto.tespitler.map((t, i) => {
              const taninan = t.urunId !== null;
              const ayni = taninan && secim[i] === t.urunId;
              return (
                <li key={i} className="flex flex-wrap items-center gap-2" data-test="ogret-nesne">
                  <span className="w-8 font-bold">#{i + 1}</span>
                  <span className={`min-w-36 text-sm ${taninan ? "text-durum-yesil" : "text-durum-kirmizi"}`}>
                    {taninan ? `${t.urunAdi} %${Math.round(t.guven * 100)}` : "tanınmadı"}
                  </span>
                  <span className="text-slate-500">→</span>
                  <select className="girdi w-auto flex-1" value={secim[i] ?? ""} aria-label={`#${i + 1} doğru ürün`}
                    data-test="ogret-urun"
                    onChange={(e) => setSecim((s) => ({ ...s, [i]: e.target.value ? Number(e.target.value) : "" }))}>
                    <option value="">Doğru ürünü seçin…</option>
                    {urunler.map((u) => <option key={u.id} value={u.id}>{u.ad}</option>)}
                  </select>
                  <button className="dugme dugme-kucuk" disabled={secim[i] === "" || islemde !== null}
                    onClick={() => ogret(i)} data-test="ogret-nesne-dugme"
                    title={ayni ? "Doğru tanınmış; yine de öğretmek tanımayı güçlendirir" : undefined}>
                    {islemde === i ? "Öğretiliyor…" : ayni ? "Pekiştir" : "Öğret"}
                  </button>
                </li>
              );
            })}
          </ul>
        </>
      )}

      {son && (
        <div className="flex flex-wrap items-center gap-2 text-sm" data-test="ogret-son">
          <span>
            Son: <b>{son.ad}</b>, toplam {son.cekim} çekim
            {son.cekim < ONERILEN_CEKIM ? ` (önerilen ${ONERILEN_CEKIM}; ürünü çevirip yeniden çekin ve öğretin)` : ""}.
          </span>
          <button className="dugme-ikincil dugme-kucuk" disabled={islemde !== null} onClick={geriAl}
            data-test="ogret-geri-al">
            {islemde === "geri" ? "Geri alınıyor…" : "Yanlış oldu, geri al"}
          </button>
        </div>
      )}
    </div>
  );
}
