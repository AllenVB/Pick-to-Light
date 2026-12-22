"use client";

import { useKorumaliSayfa } from "@/hooks/useKorumaliSayfa";
import { SiparisFormu } from "@/components/SiparisFormu";

export default function YeniSiparisSayfasi() {
  const oturum = useKorumaliSayfa();
  if (!oturum) return null;

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <header>
        <p className="etiket">Sipariş Girişi</p>
        <h1 className="baslik mt-1">Yeni sipariş</h1>
        <p className="mt-1 text-sm text-slate-400">
          Stok, kamerada görülen adettir; sipariş en fazla stoktaki kadar alınır. “Paketle” siparişi başlatır:
          ürünler kaplardan alınınca tartı adedi ölçer, kamera da aynı adedi doğrulayınca sipariş biter.
        </p>
      </header>
      <SiparisFormu />
    </div>
  );
}
