"use client";

import { useCallback, useEffect, useRef, useState, type PointerEvent } from "react";
import { vision, type SayimAlani } from "@/lib/vision";
import { useToast } from "@/components/Toast";

/** Karenin kenarına oranla en küçük alan kenarı (servisle aynı sınır). */
const EN_KUCUK_KENAR = 0.03;
const AZAMI_ALAN = 6;

const sinirla = (d: number) => Math.min(1, Math.max(0, d));

/**
 * Sayım alanları: kamerada kapların kenarı, masa ve çevredeki eşyalar da görünür. Kullanıcı her kabın
 * içini çerçeveler; tanıma servisi yalnızca bu alanların içindeki parçaları sayar.
 */
export function useSayimAlanlari(kaynak: string | null, yenile: () => void) {
  const toast = useToast();
  const [alanlar, setAlanlar] = useState<SayimAlani[]>([]);
  /** Düzenleme sürerken kaydedilmemiş kopya; null ise düzenleme kapalı. */
  const [taslak, setTaslak] = useState<SayimAlani[] | null>(null);
  const [kaydediliyor, setKaydediliyor] = useState(false);

  useEffect(() => {
    setTaslak(null);
    if (!kaynak) { setAlanlar([]); return; }
    vision.sayimAlanlari().then((y) => setAlanlar(y?.alanlar ?? [])).catch(() => setAlanlar([]));
  }, [kaynak]);

  const kaydet = useCallback(async (yeni: SayimAlani[]) => {
    setKaydediliyor(true);
    try {
      const y = await vision.sayimAlanlariniKaydet(yeni);
      if (!y) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      setAlanlar(y.alanlar);
      setTaslak(null);
      toast(y.alanlar.length ? `${y.alanlar.length} sayım alanı kaydedildi.` : "Sayım alanları kaldırıldı.", "basari");
      yenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Sayım alanları kaydedilemedi.", "hata");
    } finally {
      setKaydediliyor(false);
    }
  }, [toast, yenile]);

  return { alanlar, taslak, setTaslak, kaydet, kaydediliyor };
}

/** Görüntünün üstündeki katman: alanları gösterir; düzenlemede fareyle/dokunarak yeni alan çizilir. */
export function SayimAlaniKatmani({ alanlar, taslak, setTaslak }: {
  alanlar: SayimAlani[];
  taslak: SayimAlani[] | null;
  setTaslak: (a: SayimAlani[]) => void;
}) {
  const kutu = useRef<HTMLDivElement>(null);
  const [cizim, setCizim] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const duzenleniyor = taslak !== null;
  const gosterilen = taslak ?? alanlar;

  function nokta(e: PointerEvent<HTMLDivElement>) {
    const r = kutu.current!.getBoundingClientRect();
    return { x: sinirla((e.clientX - r.left) / r.width), y: sinirla((e.clientY - r.top) / r.height) };
  }

  function basla(e: PointerEvent<HTMLDivElement>) {
    if (!duzenleniyor || taslak.length >= AZAMI_ALAN) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const p = nokta(e);
    setCizim({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
  }

  function surukle(e: PointerEvent<HTMLDivElement>) {
    if (!cizim) return;
    const p = nokta(e);
    setCizim({ ...cizim, x1: p.x, y1: p.y });
  }

  function bitir() {
    if (!cizim || !taslak) { setCizim(null); return; }
    const alan = dikdortgen(cizim);
    setCizim(null);
    if (alan.g < EN_KUCUK_KENAR || alan.h < EN_KUCUK_KENAR) return;   // tıklama ya da çok küçük alan
    setTaslak([...taslak, { ad: `Kap ${taslak.length + 1}`, ...alan }]);
  }

  return (
    <div ref={kutu} data-test="sayim-alani-katmani"
      className={`absolute inset-0 ${duzenleniyor ? "cursor-crosshair touch-none bg-neutral-900/20" : "pointer-events-none"}`}
      onPointerDown={basla} onPointerMove={surukle} onPointerUp={bitir} onPointerCancel={() => setCizim(null)}>
      {gosterilen.map((a, i) => (
        <AlanCercevesi key={i} alan={a} etiket={a.ad} />
      ))}
      {cizim && <AlanCercevesi alan={dikdortgen(cizim)} etiket={`Kap ${(taslak?.length ?? 0) + 1}`} />}
    </div>
  );
}

function dikdortgen(c: { x0: number; y0: number; x1: number; y1: number }) {
  const x = Math.min(c.x0, c.x1), y = Math.min(c.y0, c.y1);
  return { x, y, g: Math.abs(c.x1 - c.x0), h: Math.abs(c.y1 - c.y0) };
}

function AlanCercevesi({ alan, etiket }: { alan: Pick<SayimAlani, "x" | "y" | "g" | "h">; etiket: string }) {
  return (
    <div className="absolute rounded border-2 border-dashed border-sky-400" data-test="sayim-alani"
      style={{ left: `${alan.x * 100}%`, top: `${alan.y * 100}%`, width: `${alan.g * 100}%`, height: `${alan.h * 100}%` }}>
      <span className="absolute left-1 top-1 rounded bg-sky-500/90 px-1 text-[10px] font-bold text-white">{etiket}</span>
    </div>
  );
}

/** Düzenleme paneli: alan adları, silme, kaydet / vazgeç. */
export function SayimAlaniPaneli({ alanlar, taslak, setTaslak, kaydet, kaydediliyor }: ReturnType<typeof useSayimAlanlari>) {
  if (taslak === null) {
    return (
      <div className="flex flex-wrap items-center gap-2" data-test="sayim-alanlari">
        <button className="dugme-ikincil dugme-kucuk" onClick={() => setTaslak([...alanlar])} data-test="sayim-alani-duzenle">
          {alanlar.length ? "Sayım alanlarını düzenle" : "Sayım alanı belirle"}
        </button>
        <span className="ipucu">
          {alanlar.length
            ? `Yalnızca ${alanlar.map((a) => a.ad).join(" ve ")} içindeki parçalar sayılır.`
            : "Kaplar ya da masadaki eşyalar ürün sanılıyorsa: kapların içini çerçeveleyin."}
        </span>
      </div>
    );
  }

  return (
    <div className="space-y-2 rounded-lg border border-sky-400/50 bg-sky-500/10 p-3" data-test="sayim-alani-paneli">
      <p className="text-sm">
        Görüntünün üstünde <b>sürükleyerek</b> her kabın <b>iç kısmını</b> çerçeveleyin (kabın kenarı dışarıda kalsın).
        Çerçevenin dışındaki hiçbir şey sayılmaz.
      </p>
      {taslak.length === 0 && <p className="ipucu">Henüz alan yok. Alan olmadan görüntünün tamamı sayılır.</p>}
      <ul className="space-y-1">
        {taslak.map((a, i) => (
          <li key={i} className="flex items-center gap-2">
            <input className="girdi flex-1" value={a.ad} maxLength={40} aria-label={`Alan ${i + 1} adı`}
              onChange={(e) => setTaslak(taslak.map((x, j) => (j === i ? { ...x, ad: e.target.value } : x)))} />
            <button className="dugme-ikincil dugme-kucuk" onClick={() => setTaslak(taslak.filter((_, j) => j !== i))}>
              Sil
            </button>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <button className="dugme" disabled={kaydediliyor} onClick={() => kaydet(taslak)} data-test="sayim-alani-kaydet">
          {kaydediliyor ? "Kaydediliyor…" : "Kaydet"}
        </button>
        <button className="dugme-ikincil" disabled={kaydediliyor} onClick={() => setTaslak(null)}>Vazgeç</button>
      </div>
    </div>
  );
}
