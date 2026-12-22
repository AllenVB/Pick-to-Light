"use client";

import { useState } from "react";
import { ApiHata, api } from "@/lib/api";
import { kartUrunu } from "@/lib/tartiToplama";
import type { DonanimDurumu } from "@/lib/vision";
import { useToast } from "@/components/Toast";
import type { Bolme, Urun } from "@/types";

interface Satir {
  kartAdi: string;
  urun: Urun | null;
  bolme: Bolme | null;
  kartBirim: number | null;
  kartAdet: number | null;
  birimFarkli: boolean;
  adetFarkli: boolean;
}

const yakin = (a: number | null | undefined, b: number | null | undefined) =>
  a != null && b != null && Math.abs(a - b) < 0.05;

/**
 * Tartı kartı (ESP32 v3) birim ağırlık ve adetlerin esas kaynağıdır. Kartın bildirdiği değerler
 * sistemdekilerle karşılaştırılır; kullanıcı onaylarsa ürünlerin birim ağırlığı ve bölmelerin stoğu
 * karttaki değerlere çekilir.
 */
export function KartlaEsitle({ donanim, urunler, bolmeler, yenile }: {
  donanim: DonanimDurumu | null;
  urunler: Urun[];
  bolmeler: Bolme[];
  yenile: () => void;
}) {
  const toast = useToast();
  const [islemde, setIslemde] = useState(false);
  const kart = donanim?.bagli && donanim.kart?.taze ? donanim.kart : null;
  if (!kart) return null;

  const satirlar: Satir[] = kart.stok.map((k) => {
    const urun = urunler.find((u) => kartUrunu(u.ad, [k])) ?? null;
    const bolme = urun ? bolmeler.find((b) => b.urunId === urun.id) ?? null : null;
    return {
      kartAdi: k.ad, urun, bolme, kartBirim: k.birimG, kartAdet: k.adet,
      birimFarkli: !!urun && k.birimG != null && !yakin(urun.birimAgirlikG, k.birimG),
      adetFarkli: !!bolme && k.adet != null && bolme.adet !== k.adet,
    };
  });
  const farkVar = satirlar.some((s) => s.birimFarkli || s.adetFarkli);

  async function esitle() {
    const degisim = satirlar.flatMap((s) => [
      ...(s.birimFarkli ? [`${s.urun!.ad} birim ${s.urun!.birimAgirlikG ?? "—"} → ${s.kartBirim} g`] : []),
      ...(s.adetFarkli ? [`${s.bolme!.kod} stok ${s.bolme!.adet} → ${s.kartAdet}`] : []),
    ]);
    if (!confirm(`Karttaki değerler sisteme yazılacak:\n\n${degisim.join("\n")}\n\nOnaylıyor musunuz?`)) return;
    setIslemde(true);
    const yazilan: string[] = [];
    try {
      for (const s of satirlar) {
        if (s.birimFarkli && s.urun) {
          await api.urunGuncelle(s.urun.id, { sku: s.urun.sku, ad: s.urun.ad, birimAgirlikG: s.kartBirim!,
            guvenlikStogu: s.urun.guvenlikStogu });
          yazilan.push(`${s.urun.ad} birim ağırlığı`);
        }
        if (s.adetFarkli && s.bolme) {
          await api.stokSayim(s.bolme.id, s.kartAdet!, `Tartı kartıyla eşitlendi (${s.kartAdi})`);
          yazilan.push(`${s.bolme.kod} stoğu`);
        }
      }
      toast(`Kartla eşitlendi: ${yazilan.join(", ")}.`, "basari");
    } catch (h) {
      const neden = h instanceof ApiHata || h instanceof Error ? h.message : "Bilinmeyen hata";
      toast(yazilan.length ? `Yalnızca ${yazilan.join(", ")} yazıldı; kalanı başarısız: ${neden}` : `Yazılamadı: ${neden}`, "hata");
    } finally {
      setIslemde(false);
      yenile();
    }
  }

  return (
    <section className="kart space-y-3" data-test="kartla-esitle">
      <h2 className="etiket">Tartı kartı · esas değerler</h2>
      <table className="tablo">
        <thead>
          <tr><th>Karttaki ürün</th><th>Sistemdeki ürün</th><th>Birim (kart / sistem)</th><th>Adet (kart / sistem)</th></tr>
        </thead>
        <tbody>
          {satirlar.map((s) => (
            <tr key={s.kartAdi} data-test="kart-satiri">
              <td className="font-semibold">{s.kartAdi}</td>
              <td>{s.urun?.ad ?? <span className="text-durum-sari">eşleşen ürün yok</span>}</td>
              <td className={s.birimFarkli ? "font-bold text-durum-sari" : ""}>
                {s.kartBirim ?? "—"} g / {s.urun?.birimAgirlikG ?? "—"} g
              </td>
              <td className={s.adetFarkli ? "font-bold text-durum-sari" : ""}>
                {s.kartAdet ?? "—"} / {s.bolme ? s.bolme.adet : "kutu yok"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {farkVar ? (
        <button className="dugme" disabled={islemde} onClick={esitle} data-test="kartla-esitle-dugme">
          {islemde ? "Yazılıyor…" : "Karttaki değerleri sisteme yaz"}
        </button>
      ) : (
        <p className="text-sm text-durum-yesil">✔ Sistem kartla aynı.</p>
      )}
      <p className="ipucu">Birim ağırlık ve adetlerde esas kaynak tartı kartıdır.</p>
    </section>
  );
}
