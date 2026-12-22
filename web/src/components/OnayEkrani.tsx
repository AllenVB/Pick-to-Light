"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import type { Kalem } from "@/types";

/**
 * Sipariş tamamlandığı anda açılan tam ekran yeşil onay. Operatör elleri doluyken uzaktan görsün diye
 * simge ekranın büyük kısmını kaplar. Kendiliğinden kapanmaz: düğme ya da Esc ile kapatılır.
 */
export function OnayEkrani({ siparisNo, kalemler, onKapat }: {
  siparisNo: string;
  kalemler: Kalem[];
  onKapat: () => void;
}) {
  const pencere = useRef<HTMLDialogElement>(null);

  // showModal odağı içeride tutar, Esc ile kapatır ve bildirimlerin üstünde açılır.
  useEffect(() => {
    const d = pencere.current;
    if (d && !d.open) d.showModal();
  }, []);

  return (
    <dialog ref={pencere} onClose={onKapat} className="onay-ekrani !m-0" data-test="onay-ekrani"
      aria-labelledby="onay-basligi">
      <div className="flex min-h-full flex-col items-center justify-center gap-6 px-6 py-8 text-center">
        <div className="onay-simge">
          <span className="onay-halka" aria-hidden />
          <span className="onay-halka onay-halka-2" aria-hidden />
          <svg viewBox="0 0 120 120" className="relative h-full w-full" fill="none" aria-hidden>
            <circle className="onay-dolgu" cx="60" cy="60" r="56" />
            <path className="onay-tik" pathLength={1} d="M35 62 L53 80 L87 43" />
          </svg>
        </div>

        <div className="onay-yuksel" style={{ animationDelay: "650ms" }}>
          <h2 id="onay-basligi" className="text-5xl font-extrabold tracking-tight sm:text-7xl">Sipariş onaylandı</h2>
          <p className="mt-3 text-xl font-medium sm:text-2xl">{siparisNo}</p>
        </div>

        <ul className="flex flex-wrap justify-center gap-3">
          {kalemler.map((k, i) => (
            <li key={k.kalemId} style={{ animationDelay: `${800 + i * 90}ms` }}
              className="onay-yuksel rounded-lg bg-white/15 px-5 py-2.5 text-lg font-semibold sm:text-xl">
              <span className="sayi">{k.miktar}</span> adet {k.urunAdi}
            </li>
          ))}
        </ul>

        <div className="onay-yuksel mt-2 flex flex-wrap justify-center gap-3" style={{ animationDelay: "1000ms" }}>
          <Link href={`/paketleme?siparis=${encodeURIComponent(siparisNo)}`} autoFocus
            className="onay-dugme bg-white text-green-800 hover:bg-green-50">
            Paketle
          </Link>
          <Link href="/siparis/yeni" className="onay-dugme border border-white/60 hover:bg-white/10">Yeni sipariş</Link>
          <button type="button" className="onay-dugme border border-white/60 hover:bg-white/10"
            onClick={() => pencere.current?.close()} data-test="onay-kapat">
            Kapat
          </button>
        </div>
      </div>
    </dialog>
  );
}
