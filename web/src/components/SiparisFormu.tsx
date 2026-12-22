"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ApiHata, api } from "@/lib/api";
import { vision } from "@/lib/vision";
import { kameraSayimYazimlari, kameraSayimi } from "@/lib/kameraStok";
import { UrunSecici } from "@/components/UrunSecici";
import type { Kutu, SiparisOnceligi, Urun } from "@/types";

interface Satir { urunId: number; miktar: number }

const KAMERA_YOKLAMA_MS = 1000;

/**
 * Sipariş girişi. Stok, kameranın o an tespit ettiği adettir (toplaması süren siparişe ayrılmış adet düşülür);
 * sipariş stoktan fazla olamaz. Kamera görüntü vermiyorsa sistemdeki son stok kullanılır.
 * "Paketle" önce stoğu kameradaki adede eşitler, sonra siparişi oluşturup başlatır ve toplama ekranına geçer.
 */
export function SiparisFormu({ kompakt = false }: { kompakt?: boolean }) {
  const router = useRouter();
  const [urunler, setUrunler] = useState<Urun[]>([]);
  const [siparisNo, setSiparisNo] = useState("");
  const [oncelik, setOncelik] = useState<SiparisOnceligi>("Normal");
  const [satirlar, setSatirlar] = useState<Satir[]>([]);
  const [hata, setHata] = useState<string | null>(null);
  const [yukleniyor, setYukleniyor] = useState(false);
  /** urunId → kamerada görülen adet; null: kamera kullanılamıyor. */
  const [kamera, setKamera] = useState<Record<number, number> | null>(null);
  /** Üst üste duran ürünlerle ilgili sayım notları (ör. "Altta kalan 1 Somun tartıdan sayıldı"). */
  const [sayimNotlari, setSayimNotlari] = useState<string[]>([]);
  const [kutular, setKutular] = useState<Kutu[]>([]);

  useEffect(() => {
    let iptal = false;
    const yokla = async () => {
      const saglik = await vision.saglik().catch(() => null);
      const sahne = saglik?.kareVar && saglik.kameraHazir !== false && !saglik.kameraSorunu && !saglik.sanal
        ? await vision.sahneSayimi().catch(() => null)
        : null;
      const k = await api.stokDurumu().catch(() => null);
      if (iptal) return;
      // El kaptayken ya da tartı oynarken son kesin sayım ekranda kalır.
      setKamera((o) => (!sahne ? null : sahne.kararli || o === null ? kameraSayimi(sahne) : o));
      if (!sahne || sahne.kararli) setSayimNotlari(sahne?.uyarilar ?? []);
      if (k) setKutular(k);
    };
    void yokla();
    const z = setInterval(() => void yokla(), KAMERA_YOKLAMA_MS);
    return () => { iptal = true; clearInterval(z); };
  }, []);

  useEffect(() => {
    // Sipariş numarası sade sırayla önerilir: "Sipariş 1", "Sipariş 2" …
    api.siparisler({ ara: "Sipari", boyut: 100 })
      .then((s) => setSiparisNo((o) => o || siradakiNo(s.liste.map((x) => x.siparisNo))))
      .catch(() => setSiparisNo((o) => o || siradakiNo([])));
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
  const rezerve: Record<number, number> = {};
  for (const b of kutular.flatMap((k) => k.bolmeler ?? [])) {
    if (b.urunId != null) rezerve[b.urunId] = (rezerve[b.urunId] ?? 0) + b.rezerveAdet;
  }
  // Kamera çalışıyorsa stok = kamerada görülen − toplaması süren siparişe ayrılmış (kapta duran) adet.
  const stok = (u: Urun) => (kamera ? Math.max(0, (kamera[u.id] ?? 0) - (rezerve[u.id] ?? 0)) : u.toplamStok);
  const stokYetmeyen = urunler.filter((u) => (istenen[u.id] ?? 0) > stok(u));
  const stoktakiler = urunler.filter((u) => stok(u) > 0);

  function satirDegistir(i: number, alan: keyof Satir, deger: number) {
    setSatirlar((o) => o.map((s, idx) => (idx === i ? { ...s, [alan]: deger } : s)));
  }

  async function olusturVeBaslat(baslat: boolean) {
    setHata(null);
    if (stokYetmeyen.length) {
      setHata(`Stok yetmiyor: ${stokYetmeyen.map((u) => `${u.ad} (stokta ${stok(u)})`).join(", ")}`);
      return;
    }
    setYukleniyor(true);
    try {
      // Sipariş, kameranın şu an gördüğü stokla başlasın: arka plan eşitlemesini beklemeden yazılır.
      if (kamera && Object.keys(kamera).length) {
        for (const y of kameraSayimYazimlari(await api.stokDurumu(), kamera)) {
          await api.stokSayim(y.bolmeId, y.yeni, "Kamera sayımı (sipariş öncesi)");
        }
      }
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
            {kamera ? "Kamerada şu an" : "Kamera görüntü vermiyor; sistemdeki son stok"}:{" "}
            <span data-test="kamera-stogu" className="font-bold">
              {stoktakiler.length
                ? stoktakiler.map((u) => `${stok(u)} ${u.ad}`).join(", ")
                : "ürün görünmüyor"}
            </span>
          </p>
          {sayimNotlari.map((n) => (
            <p key={n} className="ipucu mt-1" data-test="sayim-notu">{n}</p>
          ))}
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
          const fazla = urun ? (istenen[urun.id] ?? 0) > stok(urun) : false;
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
                  {kamera ? "kamerada" : "stokta"} {stok(urun)}{fazla ? " — yetmez" : ""}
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

const NO_DESENI = /^Sipariş (\d+)$/;

/** Mevcut "Sipariş N" numaralarının en büyüğünden bir sonrakini verir. */
export function siradakiNo(mevcut: string[]): string {
  const en = mevcut.reduce((m, no) => Math.max(m, Number(NO_DESENI.exec(no.trim())?.[1] ?? 0)), 0);
  return `Sipariş ${en + 1}`;
}
