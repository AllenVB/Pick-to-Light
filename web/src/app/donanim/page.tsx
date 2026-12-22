"use client";

import { useCallback, useEffect, useState } from "react";
import { ApiHata, api } from "@/lib/api";
import { vision, type DonanimDurumu, type SahneSayimi, type TaniYaniti, type VisionSaglik } from "@/lib/vision";
import { KameraGorunumu } from "@/components/KameraGorunumu";
import { KartlaEsitle } from "@/components/KartlaEsitle";
import { useKorumaliSayfa } from "@/hooks/useKorumaliSayfa";
import { useToast } from "@/components/Toast";
import type { Bolme, Kutu, Urun } from "@/types";

type Parca = "somun" | "civata";
const PARCALAR: { id: Parca; ad: string }[] = [{ id: "somun", ad: "Somun" }, { id: "civata", ad: "Civata" }];

interface OnaySatiri { ad: string; bolme: Bolme; adet: number }
interface Onay { gram: number; satirlar: OnaySatiri[] }

/**
 * Donanım Doğrulama: ESP32 tartısının saydığı adetler ile kameranın saydığı adetler karşılaştırılır;
 * ikisi de aynıysa kullanıcı onayıyla ilgili bölmelerin stoğu (SAYIM hareketi) güncellenir.
 */
export default function DonanimSayfasi() {
  const oturum = useKorumaliSayfa("Admin");
  const toast = useToast();

  const [saglik, setSaglik] = useState<VisionSaglik | null | undefined>(undefined);
  const [tani, setTani] = useState<TaniYaniti | null>(null);
  const [donanim, setDonanim] = useState<DonanimDurumu | null>(null);
  const [sahne, setSahne] = useState<SahneSayimi | null>(null);
  const [bolmeler, setBolmeler] = useState<Bolme[]>([]);
  const [urunler, setUrunler] = useState<Urun[]>([]);
  const [secim, setSecim] = useState<Record<Parca, number | "">>({ somun: "", civata: "" });
  const [port, setPort] = useState("");
  const [onay, setOnay] = useState<Onay | null>(null);
  const [islemde, setIslemde] = useState(false);
  const [sonuc, setSonuc] = useState<string | null>(null);

  const bolmeleriYenile = useCallback(() => {
    api.urunler().then(setUrunler).catch(() => undefined);
    api.stokDurumu().then((kutular: Kutu[]) => {
      const hepsi = kutular.flatMap((k) => k.bolmeler ?? []).filter((b) => b.urunId);
      setBolmeler(hepsi);
      // İlk açılışta ürün adından eşleştirilir; kullanıcı listeden değiştirebilir.
      setSecim((s) => ({
        somun: s.somun || (hepsi.find((b) => /somun/i.test(b.urunAdi ?? ""))?.id ?? ""),
        civata: s.civata || (hepsi.find((b) => /c[iı]vata/i.test(b.urunAdi ?? ""))?.id ?? ""),
      }));
    }).catch(() => undefined);
  }, []);

  const durumuYenile = useCallback(async () => {
    const s = await vision.saglik();
    setSaglik(s);
    if (!s) { setTani(null); setDonanim(null); setSahne(null); return; }
    const [t, d, sh] = await Promise.all([
      vision.tani().catch(() => null),
      vision.donanim().catch(() => null),
      vision.sahneSayimi().catch(() => null),
    ]);
    setTani(t);
    setDonanim(d);
    setSahne(sh);
  }, []);

  useEffect(() => {
    if (!oturum) return;
    bolmeleriYenile();
    durumuYenile();
    const t = setInterval(durumuYenile, 1500);
    return () => clearInterval(t);
  }, [oturum, bolmeleriYenile, durumuYenile]);

  async function calistir(is: () => Promise<unknown>, hataMetni: string) {
    setIslemde(true);
    try {
      const s = await is();
      if (s === null) toast("Görüntü servisine ulaşılamadı.", "hata");
      await durumuYenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : hataMetni, "hata");
    } finally {
      setIslemde(false);
    }
  }

  if (!oturum) return null;

  const seciliPort = port || donanim?.portlar.find((p) => p.kartOlabilir)?.ad || "";

  const satirlar = PARCALAR.map((p) => {
    const bolme = bolmeler.find((b) => b.id === secim[p.id]);
    const tarti = donanim?.gecerli ? donanim[p.id] : null;
    const kamera = sahne?.kararli && bolme ? sahne.urunler.find((u) => u.urunId === bolme.urunId)?.adet ?? 0 : null;
    const durum = tarti === null || kamera === null ? "bekliyor" : tarti === kamera ? "eslesti" : "farkli";
    return { ...p, bolme, tarti, kamera, durum };
  });
  const ayniBolme = secim.somun !== "" && secim.somun === secim.civata;
  const hepsiEslesti = !ayniBolme && satirlar.every((s) => s.durum === "eslesti" && s.bolme);

  function onayaGec() {
    // Onaylanan değerler burada dondurulur: onay beklerken canlı sayım değişse de kayıt değişmez.
    setSonuc(null);
    setOnay({
      gram: donanim!.gram ?? 0,
      satirlar: satirlar.map((s) => ({ ad: s.ad, bolme: s.bolme!, adet: s.tarti! })),
    });
  }

  async function kaydet() {
    if (!onay) return;
    setIslemde(true);
    const yazilan: string[] = [];
    try {
      for (const s of onay.satirlar) {
        await api.stokSayim(s.bolme.id, s.adet,
          `Donanım + kamera doğrulaması (tartı toplamı ${onay.gram.toFixed(1)} g)`);
        yazilan.push(`${s.ad} ${s.adet} adet`);
      }
      setSonuc(`Kaydedildi: ${yazilan.join(", ")}.`);
      setOnay(null);
    } catch (h) {
      const neden = h instanceof ApiHata || h instanceof Error ? h.message : "Bilinmeyen hata";
      toast(yazilan.length ? `Yalnızca ${yazilan.join(", ")} kaydedildi; kalanı başarısız: ${neden}` : `Kaydedilemedi: ${neden}`, "hata");
    } finally {
      setIslemde(false);
      bolmeleriYenile();
    }
  }

  return (
    <div className="space-y-6">
      <header>
        <p className="etiket">Stok Durumu</p>
        <h1 className="baslik mt-1">Donanım Doğrulama</h1>
        <p className="mt-1 text-sm text-slate-400">
          Tartının saydığı adet ile kameranın saydığı adet aynıysa onaylayıp stoğa yazın.
        </p>
      </header>

      {saglik === null && (
        <p className="rounded-lg border border-durum-sari/40 bg-durum-sari/10 px-4 py-3 text-sm text-durum-sari">
          Görüntü işleme servisine ulaşılamıyor.
        </p>
      )}

      {/* 1) Kart bağlantısı */}
      <section className="kart space-y-3" data-test="donanim-baglanti">
        <h2 className="etiket">1 · Tartı kartı (USB)</h2>
        <div className="flex flex-wrap items-center gap-2">
          {donanim?.bagli ? (
            <>
              <span className="text-sm font-bold text-durum-yesil">● {donanim.port} bağlı</span>
              {/* v3 kartında dara kurulum işidir ve stok kaydını kilitleyebilir: yalnızca seri monitörden. */}
              {donanim.protokol !== "json" && (
                <button className="dugme-ikincil dugme-kucuk" disabled={islemde}
                  onClick={() => {
                    if (confirm("İki kap da BOŞ mu? Dara alınacak.")) calistir(vision.donanimDara, "Dara alınamadı.");
                  }}>Dara al (kaplar boş)</button>
              )}
              <button className="dugme-ikincil dugme-kucuk" disabled={islemde}
                onClick={() => calistir(vision.donanimKes, "Bağlantı kesilemedi.")}>Bağlantıyı kes</button>
            </>
          ) : (
            <>
              <select className="girdi w-auto" value={seciliPort} onChange={(e) => setPort(e.target.value)}
                data-test="donanim-port">
                <option value="">Port seçin…</option>
                {donanim?.portlar.map((p) => <option key={p.ad} value={p.ad}>{p.ad} · {p.aciklama}</option>)}
              </select>
              <button className="dugme" disabled={!seciliPort || islemde}
                onClick={() => calistir(() => vision.donanimBaglan(seciliPort), "Bağlanılamadı.")}>Bağlan</button>
              {donanim && !donanim.portlar.some((p) => p.kartOlabilir) && (
                <span className="ipucu">Kart görünmüyor: veri aktaran bir USB kablosu kullanın.</span>
              )}
            </>
          )}
        </div>
        {donanim?.baglantiHatasi && <p className="text-sm text-durum-sari">{donanim.baglantiHatasi}</p>}
        <p className="ipucu" data-test="donanim-ozet">
          {donanim?.gecerli
            ? `Tartı ölçümü geçerli · toplam ${donanim.gram?.toFixed(1)} g`
            : donanim?.mesaj ?? (donanim?.bagli
              ? "Doğrulanmış ölçüm bekleniyor. Kaplar boşken dara alın, sonra parçaları koyup elinizi çekin."
              : "Karta bağlanın. Arduino Seri Monitör kapalı olmalı.")}
        </p>
      </section>

      <KartlaEsitle donanim={donanim} urunler={urunler} bolmeler={bolmeler} yenile={bolmeleriYenile} />

      <div className="grid gap-4 lg:grid-cols-2">
        <KameraGorunumu saglik={saglik} tani={tani} yenile={durumuYenile} />

        {/* 2) Karşılaştırma */}
        <section className="kart space-y-3" data-test="donanim-karsilastirma">
          <h2 className="etiket">2 · Tartı ve kamera karşılaştırması</h2>
          <table className="tablo">
            <thead><tr><th>Parça (stok bölmesi)</th><th>Tartı</th><th>Kamera</th><th>Durum</th></tr></thead>
            <tbody>
              {satirlar.map((s) => (
                <tr key={s.id} data-test={`donanim-satir-${s.id}`}>
                  <td>
                    <span className="font-semibold">{s.ad}</span>
                    <select className="girdi mt-1" value={secim[s.id]} disabled={!!onay}
                      onChange={(e) => setSecim((x) => ({ ...x, [s.id]: e.target.value ? Number(e.target.value) : "" }))}>
                      <option value="">Bölme seçin…</option>
                      {bolmeler.map((b) => <option key={b.id} value={b.id}>{b.kod} · {b.urunAdi}</option>)}
                    </select>
                  </td>
                  <td className="text-2xl font-extrabold">{s.tarti ?? "—"}</td>
                  <td className="text-2xl font-extrabold">{s.kamera ?? "—"}</td>
                  <td className={`text-sm font-bold ${
                    s.durum === "eslesti" ? "text-durum-yesil" : s.durum === "farkli" ? "text-durum-sari" : "text-slate-500"}`}>
                    {s.durum === "eslesti" ? "✔ Eşleşti" : s.durum === "farkli" ? "✖ Kontrol et" : "Bekliyor"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {ayniBolme && <p className="text-sm text-durum-sari">Somun ve civata için farklı bölme seçin.</p>}
          {!!sahne?.bilinmeyen && (
            <p className="text-sm text-durum-sari">Kamerada tanınmayan {sahne.bilinmeyen} nesne var.</p>
          )}
          {sahne && !sahne.kararli && <p className="ipucu">Kamera sayımı oturuyor: elinizi çekin.</p>}

          {!onay ? (
            <button className="dugme" disabled={!hepsiEslesti || islemde} onClick={onayaGec} data-test="donanim-onayla">
              Doğrula ve kaydet
            </button>
          ) : (
            <div className="space-y-2 rounded-lg border border-zemin-cizgi p-3" data-test="donanim-onay">
              <p className="text-sm font-bold">Stok şu değerlerle güncellenecek:</p>
              <ul className="text-sm">
                {onay.satirlar.map((s) => (
                  <li key={s.ad}>{s.ad} ({s.bolme.kod}): sistemde {s.bolme.adet} → <b>{s.adet}</b></li>
                ))}
              </ul>
              <div className="flex gap-2">
                <button className="dugme" disabled={islemde} onClick={kaydet} data-test="donanim-evet">
                  {islemde ? "Kaydediliyor…" : "Evet, doğru — kaydet"}
                </button>
                <button className="dugme-ikincil" disabled={islemde} onClick={() => setOnay(null)}>Vazgeç</button>
              </div>
            </div>
          )}
          {sonuc && <p className="text-sm font-bold text-durum-yesil" data-test="donanim-sonuc">✔ {sonuc}</p>}
        </section>
      </div>
    </div>
  );
}
