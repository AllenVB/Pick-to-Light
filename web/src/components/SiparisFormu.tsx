"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiHata, api } from "@/lib/api";
import { UrunSecici } from "@/components/UrunSecici";
import type { SiparisOnceligi, Urun } from "@/types";

interface Satir { urunId: number; miktar: number }

/**
 * Sipariş girişi. Stok kamerada görülen adettir (bkz. KameraStokEsitleyici); sipariş stoktan fazla olamaz.
 * "Paketle" siparişi oluşturur, başlatır (stok siparişe ayrılır) ve toplama ekranına geçer.
 */
export function SiparisFormu({ kompakt = false }: { kompakt?: boolean }) {
  const router = useRouter();
  const [urunler, setUrunler] = useState<Urun[]>([]);
  const [siparisNo, setSiparisNo] = useState(onerilenNo());
  const [oncelik, setOncelik] = useState<SiparisOnceligi>("Normal");
  const [satirlar, setSatirlar] = useState<Satir[]>([]);
  const [hata, setHata] = useState<string | null>(null);
  const [yukleniyor, setYukleniyor] = useState(false);

  useEffect(() => {
    api.urunler().then((u) => {
      setUrunler(u);
      const ilk = u.find((x) => x.toplamStok > 0) ?? u[0];
      if (ilk) setSatirlar([{ urunId: ilk.id, miktar: 1 }]);
    }).catch(() => setHata("Ürünler yüklenemedi."));
    // Stok kameradan güncellenir: form açıkken de güncel adet görünsün.
    const z = setInterval(() => api.urunler().then(setUrunler).catch(() => {}), 2000);
    return () => clearInterval(z);
  }, []);

  // Aynı ürün birden çok satırda olabilir: toplam istenen stokla karşılaştırılır.
  const istenen = satirlar.reduce<Record<number, number>>(
    (t, s) => ({ ...t, [s.urunId]: (t[s.urunId] ?? 0) + s.miktar }), {});
  const stokYetmeyen = urunler.filter((u) => (istenen[u.id] ?? 0) > u.toplamStok);
  const stoktakiler = urunler.filter((u) => u.toplamStok > 0);

  function satirDegistir(i: number, alan: keyof Satir, deger: number) {
    setSatirlar((o) => o.map((s, idx) => (idx === i ? { ...s, [alan]: deger } : s)));
  }

  async function olusturVeBaslat(baslat: boolean) {
    setHata(null);
    if (stokYetmeyen.length) {
      setHata(`Stok yetmiyor: ${stokYetmeyen.map((u) => `${u.ad} (stokta ${u.toplamStok})`).join(", ")}`);
      return;
    }
    setYukleniyor(true);
    try {
      const detay = await api.siparisOlustur(siparisNo.trim(), satirlar, oncelik);
      if (baslat) await api.siparisBaslat(detay.id);
      router.push(`/siparis/${encodeURIComponent(detay.siparisNo)}`);
    } catch (h) {
      setHata(h instanceof ApiHata ? h.message : "Sipariş oluşturulamadı.");
      setYukleniyor(false);
    }
  }

  return (
    <div className="kart space-y-4" data-test="siparis-formu">
      {kompakt && (
        <div>
          <h2 className="etiket">Sipariş gir</h2>
          <p className="mt-1 text-sm text-slate-400">
            Kamerada şu an:{" "}
            {stoktakiler.length
              ? stoktakiler.map((u) => `${u.toplamStok} ${u.ad}`).join(", ")
              : "ürün görünmüyor"}
          </p>
        </div>
      )}

      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="etiket">Sipariş numarası</label>
          <input className="girdi mt-1" value={siparisNo} onChange={(e) => setSiparisNo(e.target.value)} />
        </div>
        <div>
          <label className="etiket">Öncelik</label>
          <select className="girdi mt-1" value={oncelik} data-test="siparis-oncelik"
            onChange={(e) => setOncelik(e.target.value as SiparisOnceligi)}>
            <option value="Normal">Normal</option>
            <option value="Acil">Acil — kutu sırasında öne geçer</option>
          </select>
        </div>
      </div>

      <div className="space-y-2">
        <label className="etiket">Kalemler</label>
        {satirlar.map((s, i) => {
          const urun = urunler.find((u) => u.id === s.urunId);
          const fazla = urun ? (istenen[urun.id] ?? 0) > urun.toplamStok : false;
          return (
            <div key={i} className="flex items-center gap-2">
              <UrunSecici urunler={urunler} secili={s.urunId}
                onSec={(urunId) => satirDegistir(i, "urunId", urunId)} />
              <input className="girdi w-24" type="number" min={1} value={s.miktar} data-test="satir-miktar"
                onChange={(e) => satirDegistir(i, "miktar", Math.max(1, Number(e.target.value)))} />
              <button className="dugme-ikincil px-3" title="Kalemi sil"
                onClick={() => setSatirlar((o) => o.filter((_, idx) => idx !== i))}>✕</button>
              {urun && (
                <span data-test="satir-stok"
                  className={`whitespace-nowrap text-xs font-bold ${fazla ? "text-durum-kirmizi" : "text-slate-400"}`}>
                  stokta {urun.toplamStok}{fazla ? " — yetmez" : ""}
                </span>
              )}
            </div>
          );
        })}

        <button className="dugme-ikincil" disabled={!urunler.length}
          onClick={() => setSatirlar((o) => [...o, { urunId: (stoktakiler[0] ?? urunler[0]).id, miktar: 1 }])}>
          + Kalem ekle
        </button>
      </div>

      {hata && (
        <p className="rounded-lg border border-durum-kirmizi/40 bg-durum-kirmizi/10 px-3 py-2 text-sm text-durum-kirmizi">
          {hata}
        </p>
      )}

      <div className="flex gap-2">
        <button className="dugme" data-test="olustur-baslat"
          disabled={yukleniyor || !satirlar.length || !siparisNo.trim() || stokYetmeyen.length > 0}
          onClick={() => olusturVeBaslat(true)}>
          {yukleniyor ? "İşleniyor…" : "Paketle"}
        </button>
        {!kompakt && (
          <button className="dugme-ikincil" disabled={yukleniyor || !satirlar.length || stokYetmeyen.length > 0}
            onClick={() => olusturVeBaslat(false)}>
            Sadece oluştur
          </button>
        )}
      </div>
    </div>
  );
}

function onerilenNo() {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `SIP-${d.getFullYear()}-${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}
