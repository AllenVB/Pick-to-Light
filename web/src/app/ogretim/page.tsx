"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { vision, type OgretimCekimi, type OgretimUrunu } from "@/lib/vision";
import { useKorumaliSayfa } from "@/hooks/useKorumaliSayfa";
import { useToast } from "@/components/Toast";
import type { Urun } from "@/types";

/** Ürün öğretimi galerisi: hangi fotoğrafla ne öğretildiğini gösterir; yanlış çekim taşınır ya da silinir. */
export default function OgretimSayfasi() {
  const oturum = useKorumaliSayfa();
  const toast = useToast();
  const [urunler, setUrunler] = useState<Urun[]>([]);
  /** undefined: yükleniyor, null: görüntü servisine ulaşılamadı. */
  const [liste, setListe] = useState<OgretimUrunu[] | null | undefined>(undefined);
  const [mesgul, setMesgul] = useState(false);

  const yenile = useCallback(() => vision.ogretimListesi().then(setListe).catch(() => setListe(null)), []);

  useEffect(() => {
    if (!oturum) return;
    api.urunler().then(setUrunler).catch(() => undefined);
    void yenile();
  }, [oturum, yenile]);

  async function calistir(islem: () => Promise<unknown>, basari: string) {
    setMesgul(true);
    try {
      if (await islem() === null) toast("Görüntü servisine ulaşılamadı.", "hata");
      else toast(basari, "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "İşlem başarısız.", "hata");
    } finally {
      await yenile();
      setMesgul(false);
    }
  }

  function sil(urun: OgretimUrunu, cekim: OgretimCekimi) {
    if (confirm(`${urun.ad} için bu çekim silinsin mi?`))
      void calistir(() => vision.cekimSil(urun.urunId, cekim.id), "Çekim silindi.");
  }

  function tasi(urun: OgretimUrunu, cekim: OgretimCekimi, hedefId: number) {
    const hedef = urunler.find((u) => u.id === hedefId);
    if (!hedef || !confirm(`Bu çekim ${urun.ad} yerine ${hedef.ad} olarak kaydedilsin mi?`)) return;
    void calistir(() => vision.cekimTasi(urun.urunId, cekim.id, hedef.id, hedef.ad), `Çekim ${hedef.ad} ürününe taşındı.`);
  }

  function tumunuSil(urun: OgretimUrunu) {
    if (confirm(`${urun.ad} için öğretilen TÜM çekimler (${urun.cekimler.length}) silinsin mi? Geri alınamaz.`))
      void calistir(() => vision.ogretileniSil(urun.urunId), `${urun.ad} sıfırlandı.`);
  }

  if (!oturum) return null;

  // Hiç öğretilmemiş ürünler de görünür: eksik kalan fark edilsin.
  const gorunen: OgretimUrunu[] = liste
    ? [
        ...liste,
        ...urunler.filter((u) => !liste.some((l) => l.urunId === u.id))
          .map((u) => ({ urunId: u.id, ad: u.ad, ornekSayisi: 0, cekimler: [] })),
      ]
    : [];

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="etiket">Ürün Öğretimi</p>
          <h1 className="baslik mt-1">Öğretilen görseller</h1>
          <p className="mt-1 text-sm text-slate-400">
            Yeşil kutu o çekimde öğrenilen nesnedir. Kutu yanlış yerdeyse çekimi silin; yanlış ürün seçildiyse taşıyın.
          </p>
        </div>
        <Link href="/kamera" className="dugme">Yeni ürün öğret</Link>
      </header>

      {liste === undefined && <p className="text-sm text-slate-500">yükleniyor…</p>}
      {liste === null && <p className="kart text-sm text-durum-kirmizi">Görüntü servisine ulaşılamıyor.</p>}

      {gorunen.map((urun) => (
        <section key={urun.urunId} className="kart space-y-3" data-test="ogretim-urunu" data-urun={urun.ad}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-bold">
              {urun.ad}
              <span className="ml-2 text-sm font-normal text-slate-400">{urun.cekimler.length} çekim</span>
              {urun.cekimler.length === 0 && <span className="rozet ml-2 bg-durum-sari/20 text-durum-sari">öğretilmedi</span>}
            </h2>
            {urun.cekimler.length > 0 && (
              <button className="dugme-ikincil dugme-kucuk" disabled={mesgul} onClick={() => tumunuSil(urun)}>
                Tümünü sil
              </button>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
            {urun.cekimler.map((c) => (
              <figure key={c.id} className="space-y-2 rounded-lg border border-zemin-cizgi p-2" data-test="ogretim-cekimi">
                {c.goruntuVar ? (
                  <a href={vision.ogretimGoruntuUrl(c.id)} target="_blank" rel="noreferrer">
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={vision.ogretimGoruntuUrl(c.id)} alt={`${urun.ad} öğretim fotoğrafı`}
                      className="aspect-square w-full rounded bg-zemin object-contain" />
                  </a>
                ) : (
                  <div className="flex aspect-square items-center justify-center rounded bg-zemin text-xs text-slate-500">
                    fotoğraf yok
                  </div>
                )}
                <figcaption className="ipucu">
                  {c.zaman ? new Date(c.zaman * 1000).toLocaleString("tr-TR") : "eski kayıt"}
                </figcaption>
                <select className="girdi text-xs" value="" disabled={mesgul} aria-label="Başka ürüne taşı"
                  onChange={(e) => tasi(urun, c, Number(e.target.value))}>
                  <option value="">Ürünü düzelt…</option>
                  {urunler.filter((u) => u.id !== urun.urunId).map((u) => <option key={u.id} value={u.id}>{u.ad}</option>)}
                </select>
                <button className="dugme-tehlike dugme-kucuk w-full" disabled={mesgul} onClick={() => sil(urun, c)}>
                  Sil
                </button>
              </figure>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}
