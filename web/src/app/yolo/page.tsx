"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { vision, type KameraCihazi, type VisionSaglik } from "@/lib/vision";
import { useToast } from "@/components/Toast";
import { useKorumaliSayfa } from "@/hooks/useKorumaliSayfa";

const SINIFLAR = [
  { id: 0, ad: "Civata", renk: "#38bdf8" },
  { id: 1, ad: "Somun", renk: "#4ade80" },
  { id: 2, ad: "Vida", renk: "#f59e0b" },
  { id: 3, ad: "Rondela", renk: "#f472b6" },
] as const;

const VURGU_RENK = "#facc15";

type Poligon = { sinifId: number; noktalar: [number, number][] };
type VeriKaydi = { bolum: string; dosya: string; etiketSayisi: number; siniflar: number[]; onayli?: boolean; zaman: number };

function poligonMerkez(noktalar: [number, number][]): [number, number] {
  if (!noktalar.length) return [0.5, 0.5];
  let sx = 0, sy = 0;
  for (const [x, y] of noktalar) { sx += x; sy += y; }
  return [sx / noktalar.length, sy / noktalar.length];
}

function poligonKutuIou(a: [number, number][], b: [number, number][]): number {
  const kutu = (pts: [number, number][]) => {
    let x0 = 1, y0 = 1, x1 = 0, y1 = 0;
    for (const [x, y] of pts) {
      if (x < x0) x0 = x; if (y < y0) y0 = y;
      if (x > x1) x1 = x; if (y > y1) y1 = y;
    }
    return [x0, y0, x1, y1] as const;
  };
  const [ax0, ay0, ax1, ay1] = kutu(a);
  const [bx0, by0, bx1, by1] = kutu(b);
  const ix0 = Math.max(ax0, bx0), iy0 = Math.max(ay0, by0);
  const ix1 = Math.min(ax1, bx1), iy1 = Math.min(ay1, by1);
  if (ix1 <= ix0 || iy1 <= iy0) return 0;
  const kes = (ix1 - ix0) * (iy1 - iy0);
  const birl = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - kes;
  return birl > 0 ? kes / birl : 0;
}

export default function YoloStudyoSayfasi() {
  const oturum = useKorumaliSayfa("Admin");
  const toast = useToast();

  const [saglik, setSaglik] = useState<VisionSaglik | null>(null);
  const [kameralar, setKameralar] = useState<KameraCihazi[]>([]);
  const [kameraDegisiyor, setKameraDegisiyor] = useState(false);
  const [liste, setListe] = useState<VeriKaydi[]>([]);
  const [secili, setSecili] = useState<VeriKaydi | null>(null);
  const [poligonlar, setPoligonlar] = useState<Poligon[]>([]);
  const [gecmis, setGecmis] = useState<Poligon[][]>([]);
  const [vurguluIdx, setVurguluIdx] = useState<number | null>(null);
  const [seciliPolIdx, setSeciliPolIdx] = useState<number | null>(null);
  const [cizim, setCizim] = useState<[number, number][]>([]);
  const [aktifSinif, setAktifSinif] = useState<number>(0);
  const [etiketModu, setEtiketModu] = useState<"secim" | "sam" | "manuel">("secim");
  const [samCalisiyor, setSamCalisiyor] = useState(false);
  const [yukleniyor, setYukleniyor] = useState(false);
  const [topluDurum, setTopluDurum] = useState<{ durum: string; toplam: number; islenen: number; hata: string | null } | null>(null);
  const [cekiliyor, setCekiliyor] = useState(false);
  const [kaydediliyor, setKaydediliyor] = useState(false);
  const [islemDurumu, setIslemDurumu] = useState<string | null>(null);
  const [hataMesaji, setHataMesaji] = useState<string | null>(null);
  const [onizlemeAnahtar, setOnizlemeAnahtar] = useState(0);
  const [oncekiHazir, setOncekiHazir] = useState<boolean | null>(null);
  const [bolumSonuc, setBolumSonuc] = useState<string | null>(null);
  const [modelYolu, setModelYolu] = useState("yolo/modeller/best.onnx");
  const [modelYukleniyor, setModelYukleniyor] = useState(false);
  const [yoloEsik, setYoloEsik] = useState<number>(0.65);
  const [epochs, setEpochs] = useState(60);
  const [egitim, setEgitim] = useState<{ durum: string; loglar: string[]; hata: string | null; ciktiOnnx: string | null } | null>(null);
  const [metrik, setMetrik] = useState<{
    goruntuSayisi: number; mAP50: number; precision: number; recall: number; f1: number; adetDogrulugu: number; fps: number;
  } | null>(null);
  const [dogrulaniyor, setDogrulaniyor] = useState(false);

  const poligonDegistir = useCallback((yeni: Poligon[]) => {
    setPoligonlar((onceki) => {
      setGecmis((g) => [...g.slice(-24), onceki]);
      return yeni;
    });
  }, []);

  const geriAl = useCallback(() => {
    setGecmis((g) => {
      if (g.length === 0) return g;
      const son = g[g.length - 1];
      setPoligonlar(son);
      setSeciliPolIdx(null);
      setVurguluIdx(null);
      return g.slice(0, -1);
    });
  }, []);

  const poligonSil = useCallback((idx: number) => {
    setPoligonlar((onceki) => {
      if (idx < 0 || idx >= onceki.length) return onceki;
      setGecmis((g) => [...g.slice(-24), onceki]);
      return onceki.filter((_, i) => i !== idx);
    });
    setSeciliPolIdx((cur) => (cur === idx ? null : cur !== null && cur > idx ? cur - 1 : cur));
    setVurguluIdx(null);
  }, []);

  const listeyiYenile = useCallback(async (secilecekDosya?: string) => {
    const [s, l] = await Promise.all([vision.saglik(), vision.veriListesi()]);
    setSaglik(s);
    if (typeof s?.hibrit?.guvenEsik === "number") setYoloEsik(s.hibrit.guvenEsik);
    if (s?.hibrit?.modelYolu) setModelYolu(s.hibrit.modelYolu);
    const kayitlar = l ?? [];
    setListe(kayitlar);
    if (secilecekDosya) {
      const bul = kayitlar.find((k) => k.dosya === secilecekDosya);
      if (bul) setSecili(bul);
    } else if (!secili && kayitlar.length > 0) {
      setSecili(kayitlar[0]);
    }
  }, [secili]);

  useEffect(() => {
    if (!oturum) return;
    void listeyiYenile();
    vision.kameralar().then((k) => { if (k) setKameralar(k.kameralar); }).catch(() => undefined);
    vision.yoloEgitDurum().then((d) => { if (d) setEgitim(d); }).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [oturum]);

  // Canlı kamera sağlığını 2 sn'de bir denetle; Camo kopması/donması anında yakalansın ve
  // yeniden bağlandığında önizleme akışı otomatik tazelensin.
  useEffect(() => {
    if (!oturum) return;
    const t = setInterval(() => {
      vision.saglik().then((s) => {
        setSaglik(s);
        const hazir = Boolean(s && s.kareVar && !s.kameraSorunu && s.kameraHazir !== false);
        setOncekiHazir((onceki) => {
          if (onceki === false && hazir) setOnizlemeAnahtar((n) => n + 1);
          return hazir;
        });
      }).catch(() => undefined);
    }, 2000);
    return () => clearInterval(t);
  }, [oturum]);

  useEffect(() => {
    if (egitim?.durum !== "calisiyor") return;
    const t = setInterval(() => {
      vision.yoloEgitDurum().then((d) => {
        if (!d) return;
        setEgitim(d);
        if (d.ciktiOnnx) setModelYolu(d.ciktiOnnx);
      }).catch(() => undefined);
    }, 3000);
    return () => clearInterval(t);
  }, [egitim?.durum]);

  useEffect(() => {
    if (topluDurum?.durum !== "calisiyor") return;
    const t = setInterval(() => {
      vision.veriTopluEtiketleDurum().then((d) => {
        if (!d) return;
        setTopluDurum(d);
        if (d.durum === "hata") {
          setHataMesaji(`Toplu otomatik etiketleme başarısız: ${d.hata ?? "bilinmeyen hata"}`);
        }
        if (d.durum !== "calisiyor") void listeyiYenile();
      }).catch(() => undefined);
    }, 1500);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topluDurum?.durum]);

  useEffect(() => {
    if (!secili) {
      setPoligonlar([]);
      setGecmis([]);
      setCizim([]);
      setSeciliPolIdx(null);
      setVurguluIdx(null);
      return;
    }
    vision.veriEtiketOku(secili.bolum, secili.dosya).then((r) => {
      setPoligonlar(r?.poligonlar ?? []);
      setGecmis([]);
      setCizim([]);
      setSeciliPolIdx(null);
      setVurguluIdx(null);
    }).catch(() => undefined);
  }, [secili]);

  // Klavye kısayolları: Delete/Backspace seçili poligonu siler, Ctrl+Z geri alır, Escape seçimi/çizimi temizler.
  useEffect(() => {
    const dinle = (e: KeyboardEvent) => {
      const hedef = e.target as HTMLElement | null;
      if (hedef && (hedef.tagName === "INPUT" || hedef.tagName === "TEXTAREA" || hedef.tagName === "SELECT")) {
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        geriAl();
        return;
      }
      if ((e.key === "Delete" || e.key === "Backspace") && seciliPolIdx !== null) {
        e.preventDefault();
        poligonSil(seciliPolIdx);
        return;
      }
      if (e.key === "Escape") {
        setSeciliPolIdx(null);
        setCizim([]);
      }
    };
    window.addEventListener("keydown", dinle);
    return () => window.removeEventListener("keydown", dinle);
  }, [geriAl, poligonSil, seciliPolIdx]);

  if (!oturum) return null;

  const kameraHazir = Boolean(
    saglik && saglik.kareVar && !saglik.kameraSorunu && saglik.kameraHazir !== false,
  );

  const kameraSorunMetni = !saglik
    ? "Görüntü servisine ulaşılamıyor."
    : saglik.kameraSorunu === "kopuk"
      ? "Kamera bağlantısı kesildi. Camo / USB otomatik yeniden bağlanmaya çalışıyor…"
      : saglik.kameraSorunu === "donuk"
        ? "Kamera görüntüsü donuk. Camo / USB bağlantısını kontrol edin; otomatik yeniden bağlanma etkin."
        : saglik.kameraSorunu === "siyah_kare"
          ? "Kamera tamamen siyah/geçersiz kare gönderiyor. Fotoğraf kaydı engellendi; otomatik yeniden bağlanma etkin."
          : saglik.kameraSorunu === "bekliyor" || !saglik.kareVar
            ? "Kameradan canlı görüntü bekleniyor…"
            : null;

  async function kameraDegistir(tip: string) {
    setKameraDegisiyor(true);
    setHataMesaji(null);
    try {
      const secilenCihaz = kameralar.find((k) => k.tip === tip)?.hamAd ?? null;
      const r = await vision.kaynakSec(tip, secilenCihaz);
      if (!r) { setHataMesaji("Görüntü servisine ulaşılamadı."); return; }
      setOnizlemeAnahtar((n) => n + 1);
      await listeyiYenile();
      toast(`Aktif kamera: ${r.kameraAdi ? `${r.kameraAdi} (${r.kaynak})` : r.kaynak}`, "basari");
    } catch (h) {
      const msg = h instanceof Error ? h.message : "Kamera değiştirilemedi.";
      setHataMesaji(msg);
      toast(msg, "hata");
    } finally {
      setKameraDegisiyor(false);
    }
  }

  async function kameradanCek() {
    if (!kameraHazir) {
      const neden = kameraSorunMetni ?? "Kamera hazır değil.";
      setHataMesaji(neden);
      toast(neden, "hata");
      return;
    }
    setCekiliyor(true);
    setHataMesaji(null);
    setIslemDurumu("Fotoğraf çekiliyor ve FastSAM ile otomatik etiketleniyor…");
    try {
      const r = await vision.veriKaydet("train", true);
      if (!r) {
        const msg = "Görüntü servisine ulaşılamadı veya istek zaman aşımına uğradı.";
        setHataMesaji(msg);
        toast(msg, "hata");
        return;
      }
      if (r.uyari) setHataMesaji(r.uyari);
      toast(`Kaydedildi: ${r.dosya} (${r.taslakEtiketSayisi} FastSAM taslak poligon — onay bekliyor)`, "basari");
      await listeyiYenile(r.dosya);
    } catch (h) {
      const msg = h instanceof Error ? h.message : "Fotoğraf çekilemedi.";
      setHataMesaji(msg);
      toast(msg, "hata");
    } finally {
      setCekiliyor(false);
      setIslemDurumu(null);
    }
  }

  async function topluYukle(e: React.ChangeEvent<HTMLInputElement>) {
    const dosyalar = e.target.files;
    if (!dosyalar || dosyalar.length === 0) return;
    setYukleniyor(true);
    setHataMesaji(null);
    setIslemDurumu(`${dosyalar.length} fotoğraf yükleniyor ve FastSAM ile etiketleniyor…`);
    try {
      const r = await vision.veriTopluYukle(dosyalar, true);
      toast(`${r.yuklenenSayisi} fotoğraf yüklendi ve FastSAM ile taslak etiketlendi.`, "basari");
      await listeyiYenile();
    } catch (h) {
      const msg = h instanceof Error ? h.message : "Toplu yükleme başarısız.";
      setHataMesaji(msg);
      toast(msg, "hata");
    } finally {
      setYukleniyor(false);
      setIslemDurumu(null);
      e.target.value = "";
    }
  }

  async function tekOtoEtiketle() {
    if (!secili) return;
    setSamCalisiyor(true);
    setHataMesaji(null);
    setIslemDurumu(`FastSAM '${secili.dosya}' için otomatik poligon maskeleri oluşturuyor…`);
    try {
      const r = await vision.veriOtoEtiketle(secili.bolum, secili.dosya);
      if (!r) {
        const msg = "Otomatik etiketleme yapılamadı (servis yanıt vermedi).";
        setHataMesaji(msg);
        toast(msg, "hata");
        return;
      }
      poligonDegistir(r.poligonlar.map((p) => ({ sinifId: p.sinifId, noktalar: p.noktalar })));
      setSeciliPolIdx(null);
      if (r.poligonlar.length === 0) {
        const uyari = "FastSAM bu fotoğrafta geçerli parça maskesi bulamadı. 1-Tık SAM 2.1 ile parçaların üzerine tıklayın.";
        setHataMesaji(uyari);
        toast(uyari, "bilgi");
      } else {
        toast(`FastSAM ${r.poligonlar.length} taslak maske oluşturdu. Kontrol edip 'Onayla & Kaydet'e basın.`, "basari");
      }
      await listeyiYenile(secili.dosya);
    } catch (h) {
      const msg = h instanceof Error ? h.message : "FastSAM hatası.";
      setHataMesaji(msg);
      toast(msg, "hata");
    } finally {
      setSamCalisiyor(false);
      setIslemDurumu(null);
    }
  }

  async function topluOtoEtiketleBaslat() {
    setHataMesaji(null);
    try {
      const d = await vision.veriTopluEtiketleBaslat();
      if (d) { setTopluDurum(d); toast("Onaylanmamış fotoğraflar FastSAM ile toplu etiketleniyor…", "basari"); }
    } catch (h) {
      const msg = h instanceof Error ? h.message : "Toplu etiketleme başlatılamadı.";
      setHataMesaji(msg);
      toast(msg, "hata");
    }
  }

  async function tuvalTikla(e: React.MouseEvent<SVGSVGElement>) {
    if (!secili) return;
    if (etiketModu === "secim") {
      setSeciliPolIdx(null);
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.min(Math.max((e.clientX - rect.left) / rect.width, 0), 1);
    const y = Math.min(Math.max((e.clientY - rect.top) / rect.height, 0), 1);
    if (etiketModu === "sam") {
      if (samCalisiyor) return;
      setSamCalisiyor(true);
      setHataMesaji(null);
      setIslemDurumu("SAM 2.1 tıklanan nesnenin maskesini çıkarıyor…");
      try {
        const pol = await vision.veriSamNokta(secili.bolum, secili.dosya, x, y, aktifSinif);
        if (!pol) {
          const msg = "Bu noktada SAM 2.1 maskesi bulunamadı.";
          setHataMesaji(msg);
          toast(msg, "bilgi");
          return;
        }
        const tekrarIdx = poligonlar.findIndex((p) => poligonKutuIou(p.noktalar, pol.noktalar) >= 0.55);
        if (tekrarIdx >= 0) {
          setSeciliPolIdx(tekrarIdx);
          toast(`Bu nesnede zaten #${tekrarIdx + 1} poligonu var (tekrar eklenmedi).`, "bilgi");
          return;
        }
        poligonDegistir([...poligonlar, { sinifId: pol.sinifId, noktalar: pol.noktalar }]);
        setSeciliPolIdx(poligonlar.length);
        toast(`SAM 2.1 tek tıkla ${pol.noktalar.length} noktalı maske oluşturdu.`, "basari");
      } catch (h) {
        const msg = h instanceof Error ? h.message : "SAM 2.1 maske hatası.";
        setHataMesaji(msg);
        toast(msg, "hata");
      } finally {
        setSamCalisiyor(false);
        setIslemDurumu(null);
      }
      return;
    }
    setCizim((onceki) => [...onceki, [Number(x.toFixed(5)), Number(y.toFixed(5))]]);
  }

  function poligonuKapat() {
    if (cizim.length < 3) {
      toast("Bir poligon için en az 3 köşe noktası işaretleyin.", "bilgi");
      return;
    }
    poligonDegistir([...poligonlar, { sinifId: aktifSinif, noktalar: cizim }]);
    setSeciliPolIdx(poligonlar.length);
    setCizim([]);
  }

  async function etiketleriKaydet() {
    if (!secili) return;
    setKaydediliyor(true);
    try {
      const r = await vision.veriEtiketKaydet(secili.bolum, secili.dosya, poligonlar, true);
      if (!r) { toast("Kaydedilemedi.", "hata"); return; }
      toast(`✅ Onaylandı ve kaydedildi (${r.etiketSayisi} poligon — eğitime hazır).`, "basari");
      await listeyiYenile(secili.dosya);
    } catch (h) {
      toast(h instanceof Error ? h.message : "Etiket kaydedilemedi.", "hata");
    } finally {
      setKaydediliyor(false);
    }
  }

  async function kaydiSil(k: VeriKaydi) {
    try {
      await vision.veriSil(k.bolum, k.dosya);
      toast(`Silindi: ${k.dosya}`, "basari");
      if (secili?.dosya === k.dosya) setSecili(null);
      await listeyiYenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Silinemedi.", "hata");
    }
  }

  async function sizintisizBolumle() {
    try {
      const r = await vision.veriBolumle();
      if (!r) { toast("Bölümleme yapılamadı.", "hata"); return; }
      const negEk = typeof r.negatifSayisi === "number" ? ` · ${r.negatifSayisi} negatif (0-poligon)` : "";
      const ozet = `Train: ${r.train}, Val: ${r.val}, Test: ${r.test} (${r.grupSayisi} grup${negEk}) → ${r.yaml}`;
      setBolumSonuc(ozet);
      toast("Sızıntısız Train/Val/Test veri seti oluşturuldu.", "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Bölümleme başarısız.", "hata");
    }
  }

  async function egitimiBaslat() {
    try {
      const d = await vision.yoloEgitBaslat(epochs);
      if (!d) { toast("Eğitim başlatılamadı.", "hata"); return; }
      setEgitim(d);
      toast("YOLO11n-seg eğitimi arka planda başladı.", "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Eğitim başlatılamadı.", "hata");
    }
  }

  async function testMetrikleriniOlc() {
    setDogrulaniyor(true);
    try {
      const m = await vision.yoloDogrula("test", modelYolu || null);
      if (!m) { toast("Doğrulama yapılamadı.", "hata"); return; }
      setMetrik(m);
      toast(`Gerçek test metrikleri hesaplandı (${m.goruntuSayisi} görüntü).`, "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Önce sızıntısız bölümleme yapın.", "hata");
    } finally {
      setDogrulaniyor(false);
    }
  }

  async function yoloEsikKaydet(deger: number) {
    setYoloEsik(deger);
    try {
      const r = await vision.yoloAyar(deger);
      if (!r) { toast("Servis yanıt vermedi.", "hata"); return; }
      toast(`YOLO güven eşiği %${Math.round(r.guvenEsik * 100)} olarak kaydedildi.`, "basari");
      await listeyiYenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Güven eşiği güncellenemedi.", "hata");
    }
  }

  async function modelAktifEt(yol: string | null) {
    setModelYukleniyor(true);
    try {
      const r = await vision.yoloModelYukle(yol);
      if (!r) { toast("Servis yanıt vermedi.", "hata"); return; }
      toast(r.yoloAktif ? `YOLO11-seg canlı yüklendi (${r.arkaUc}).` : "OpenCV moduna dönüldü.", "basari");
      await listeyiYenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Model yüklenemedi.", "hata");
    } finally {
      setModelYukleniyor(false);
    }
  }

  const sinifBilgi = (id: number) => SINIFLAR.find((s) => s.id === id) ?? SINIFLAR[0];
  const onayliSayisi = liste.filter((k) => k.onayli).length;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="etiket">YOLO11-seg + SAM 2.1 Hibrit Stüdyo</p>
          <h1 className="baslik mt-1">Yapay Zekâ Destekli Veri Toplama &amp; Etiketleme</h1>
          <p className="mt-1 text-sm text-slate-400">
            FastSAM ile otomatik maske oluşturun, Seçim modunda poligonlara tıklayıp Delete ile silin,
            eksik parçalara 1-Tık SAM 2.1 ile tek tıkla maske ekleyin ve onaylayıp YOLO11n-seg eğitin.
          </p>
        </div>
        <Link href="/kamera" className="dugme-ikincil">← Kamera &amp; Tanıma</Link>
      </header>

      {(islemDurumu || topluDurum?.durum === "calisiyor") && (
        <div className="flex items-center gap-3 rounded-lg border border-sky-400/50 bg-sky-500/15 px-3.5 py-2.5 text-sm text-sky-200">
          <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-sky-300 border-t-transparent" />
          <span className="font-medium">
            {islemDurumu ?? `Toplu FastSAM etiketleme sürüyor: ${topluDurum?.islenen ?? 0}/${topluDurum?.toplam ?? 0} fotoğraf işlendi…`}
          </span>
        </div>
      )}

      {hataMesaji && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-durum-kirmizi/60 bg-durum-kirmizi/15 px-3.5 py-2.5 text-sm text-red-200">
          <span>⚠️ {hataMesaji}</span>
          <button type="button" className="text-xs font-bold underline" onClick={() => setHataMesaji(null)}>
            Kapat
          </button>
        </div>
      )}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        {/* Sol: Canlı Kamera + Fotoğraf Çek + Fotoğraf Listesi */}
        <section className="space-y-4">
          <div className="kart space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="etiket">
                  Canlı kamera ({saglik?.kameraAdi ? `${saglik.kameraAdi} · ${saglik.kaynak}` : (saglik?.kaynak ?? "—")})
                </h2>
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${
                  kameraHazir
                    ? "bg-durum-yesil/20 text-durum-yesil"
                    : "bg-durum-kirmizi/20 text-durum-kirmizi"
                }`}>
                  {kameraHazir ? "● Hazır" : "● Hazır değil"}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {kameralar.length > 0 && (
                  <select className="girdi py-1 text-xs"
                    disabled={kameraDegisiyor}
                    value={saglik?.kaynak ?? ""}
                    onChange={(e) => { if (e.target.value) void kameraDegistir(e.target.value); }}>
                    {kameralar.map((k) => (
                      <option key={k.tip} value={k.tip}>{k.ad} [{k.tip}]</option>
                    ))}
                  </select>
                )}
                <button className="dugme" disabled={cekiliyor || !kameraHazir} onClick={kameradanCek}
                  title={kameraSorunMetni ?? "Canlı kameradan fotoğraf çek ve FastSAM ile etiketle"}>
                  {cekiliyor ? "⏳ Etiketleniyor…" : "📸 Kameradan Çek & Oto-Etiketle"}
                </button>
              </div>
            </div>
            {kameraSorunMetni && (
              <p className="rounded-lg border border-amber-400/50 bg-amber-500/15 px-3 py-2 text-xs text-amber-200">
                ⚠️ {kameraSorunMetni}
              </p>
            )}
            <div className="aspect-[4/3] w-full overflow-hidden rounded-lg border border-zemin-cizgi bg-neutral-900">
              {saglik ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img key={onizlemeAnahtar} src={`${vision.onizlemeUrl}?k=yolo&t=${onizlemeAnahtar}`} alt="Canlı kamera" className="h-full w-full object-contain" />
              ) : (
                <div className="flex h-full items-center justify-center text-sm text-slate-500">Görüntü servisi kapalı</div>
              )}
            </div>
          </div>

          <div className="kart space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="etiket">
                Fotoğraflar ({liste.length} · Onaylı: {onayliSayisi})
              </h2>
              <div className="flex flex-wrap gap-1.5">
                <label className="dugme-ikincil dugme-kucuk cursor-pointer">
                  {yukleniyor ? "Yükleniyor…" : "📤 Toplu Yükle"}
                  <input type="file" accept="image/*" multiple className="hidden" disabled={yukleniyor}
                    onChange={topluYukle} />
                </label>
                <button className="dugme-ikincil dugme-kucuk"
                  disabled={topluDurum?.durum === "calisiyor" || liste.length === 0}
                  onClick={topluOtoEtiketleBaslat}>
                  {topluDurum?.durum === "calisiyor"
                    ? `⚡ ${topluDurum.islenen}/${topluDurum.toplam}`
                    : "⚡ Toplu Oto-Etiketle"}
                </button>
                <button className="dugme-ikincil dugme-kucuk" onClick={sizintisizBolumle}
                  disabled={onayliSayisi < 3}>
                  ✂ Bölümle
                </button>
              </div>
            </div>
            {bolumSonuc && (
              <p className="rounded bg-durum-yesil/10 px-2.5 py-1.5 text-xs text-durum-yesil">{bolumSonuc}</p>
            )}
            <div className="max-h-64 space-y-1 overflow-y-auto pr-1">
              {liste.length === 0 && (
                <p className="ipucu">Henüz fotoğraf yok. Kameradan çekin veya “Toplu Yükle” ile çoklu fotoğraf yükleyin.</p>
              )}
              {liste.map((k) => (
                <div key={`${k.bolum}-${k.dosya}`}
                  className={`flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-xs cursor-pointer ${
                    secili?.dosya === k.dosya ? "border-marka-acik bg-marka/20" : "border-zemin-cizgi hover:border-slate-500"
                  }`}
                  onClick={() => setSecili(k)}>
                  <div>
                    <p className="font-semibold text-slate-200">
                      {k.onayli ? "✅ " : "⏳ "}{k.dosya}
                    </p>
                    <p className="text-slate-400">
                      {k.etiketSayisi} poligon · {k.onayli ? "Onaylı (eğitime dahil)" : "Taslak (onay bekliyor)"}
                    </p>
                  </div>
                  <button className="text-durum-kirmizi hover:underline"
                    onClick={(e) => { e.stopPropagation(); void kaydiSil(k); }}>
                    Sil
                  </button>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Sağ: İnteraktif Poligon Tuvali + Liste + Eğitim */}
        <section className="space-y-4">
          <div className="kart space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="etiket">Poligon etiketleyici {secili ? `— ${secili.dosya}` : ""}</h2>
              <div className="flex flex-wrap gap-1.5">
                {SINIFLAR.map((s) => (
                  <button key={s.id} type="button"
                    onClick={() => setAktifSinif(s.id)}
                    className={`rounded-md border px-2.5 py-1 text-xs font-bold ${
                      aktifSinif === s.id ? "border-white text-slate-950" : "border-zemin-cizgi text-slate-200"
                    }`}
                    style={aktifSinif === s.id ? { backgroundColor: s.renk } : undefined}>
                    {s.id}: {s.ad}
                  </button>
                ))}
              </div>
            </div>

            {secili ? (
              <>
                <div className="relative aspect-[4/3] w-full overflow-hidden rounded-lg border border-zemin-cizgi bg-neutral-950 select-none">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={vision.veriGoruntuUrl(secili.bolum, secili.dosya)} alt={secili.dosya}
                    className="h-full w-full object-fill" />
                  <svg viewBox="0 0 1 1" preserveAspectRatio="none"
                    onClick={tuvalTikla} onDoubleClick={() => { if (etiketModu === "manuel") poligonuKapat(); }}
                    className={`absolute inset-0 h-full w-full ${etiketModu === "secim" ? "cursor-default" : "cursor-crosshair"}`}>
                    {poligonlar.map((p, idx) => {
                      const sb = sinifBilgi(p.sinifId);
                      const vurgulu = vurguluIdx === idx || seciliPolIdx === idx;
                      const renk = vurgulu ? VURGU_RENK : sb.renk;
                      return (
                        <polygon key={idx}
                          points={p.noktalar.map((pt) => `${pt[0]},${pt[1]}`).join(" ")}
                          fill={renk}
                          fillOpacity={vurgulu ? 0.42 : 0.22}
                          stroke={renk}
                          strokeWidth={vurgulu ? 0.0075 : 0.004}
                          className={etiketModu === "secim" ? "cursor-pointer" : undefined}
                          onMouseEnter={() => setVurguluIdx(idx)}
                          onMouseLeave={() => setVurguluIdx((v) => (v === idx ? null : v))}
                          onClick={(e) => {
                            if (etiketModu === "secim") {
                              e.stopPropagation();
                              setSeciliPolIdx(idx);
                            }
                          }}
                        />
                      );
                    })}
                    {cizim.length > 0 && (
                      <>
                        <polyline
                          points={cizim.map((pt) => `${pt[0]},${pt[1]}`).join(" ")}
                          fill="none" stroke={sinifBilgi(aktifSinif).renk} strokeWidth={0.005} strokeDasharray="0.01" />
                        {cizim.map((pt, i) => (
                          <circle key={i} cx={pt[0]} cy={pt[1]} r={0.008} fill={sinifBilgi(aktifSinif).renk} />
                        ))}
                      </>
                    )}
                  </svg>

                  {/* Her poligonun merkezinde #Numara + Ürün Adı rozeti (okunaklı HTML katmanı) */}
                  <div className="pointer-events-none absolute inset-0">
                    {poligonlar.map((p, idx) => {
                      const [cx, cy] = poligonMerkez(p.noktalar);
                      const sb = sinifBilgi(p.sinifId);
                      const vurgulu = vurguluIdx === idx || seciliPolIdx === idx;
                      return (
                        <span key={idx}
                          style={{ left: `${cx * 100}%`, top: `${cy * 100}%`, borderColor: vurgulu ? VURGU_RENK : sb.renk }}
                          className={`absolute -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] font-bold shadow ${
                            vurgulu ? "bg-yellow-400 text-slate-950" : "bg-slate-950/80 text-white"
                          }`}>
                          #{idx + 1} {sb.ad}
                        </span>
                      );
                    })}
                  </div>
                </div>

                {/* Mod Seçici + İşlem Araç Çubuğu */}
                <div className="flex flex-wrap items-center gap-1.5">
                  <button className={`dugme-kucuk rounded-lg border px-2.5 py-1 text-xs font-bold ${
                    etiketModu === "secim" ? "border-yellow-400 bg-yellow-400/20 text-yellow-300" : "border-zemin-cizgi text-slate-300"
                  }`} onClick={() => setEtiketModu("secim")}>
                    🖱 Seçim
                  </button>
                  <button className={`dugme-kucuk rounded-lg border px-2.5 py-1 text-xs font-bold ${
                    etiketModu === "sam" ? "border-marka-acik bg-marka/25 text-marka-metin" : "border-zemin-cizgi text-slate-300"
                  }`} onClick={() => setEtiketModu("sam")}>
                    ✨ 1-Tık SAM 2.1
                  </button>
                  <button className={`dugme-kucuk rounded-lg border px-2.5 py-1 text-xs font-bold ${
                    etiketModu === "manuel" ? "border-marka-acik bg-marka/25 text-marka-metin" : "border-zemin-cizgi text-slate-300"
                  }`} onClick={() => setEtiketModu("manuel")}>
                    ✏️ Manuel
                  </button>
                  <button className="dugme-ikincil dugme-kucuk" onClick={tekOtoEtiketle} disabled={samCalisiyor}>
                    {samCalisiyor ? "⏳ SAM…" : "🤖 Oto-Etiketle"}
                  </button>
                  {seciliPolIdx !== null && (
                    <button className="rounded-lg border border-durum-kirmizi/60 bg-durum-kirmizi/15 px-2.5 py-1 text-xs font-bold text-durum-kirmizi"
                      onClick={() => poligonSil(seciliPolIdx)}>
                      🗑 #{seciliPolIdx + 1} Sil (Del)
                    </button>
                  )}
                  <button className="dugme-ikincil dugme-kucuk" onClick={geriAl} disabled={gecmis.length === 0}
                    title="Son değişikliği geri al (Ctrl+Z)">
                    ↶ Geri Al
                  </button>
                  {etiketModu === "manuel" && (
                    <>
                      <button className="dugme-ikincil dugme-kucuk" onClick={poligonuKapat} disabled={cizim.length < 3}>
                        ✔ Kapat ({cizim.length})
                      </button>
                      <button className="dugme-ikincil dugme-kucuk" onClick={() => setCizim((c) => c.slice(0, -1))} disabled={cizim.length === 0}>
                        ↶ Nokta
                      </button>
                    </>
                  )}
                  <button className="dugme dugme-kucuk ml-auto" onClick={etiketleriKaydet} disabled={kaydediliyor}>
                    {kaydediliyor ? "Kaydediliyor…" : "✅ Onayla & Kaydet"}
                  </button>
                </div>

                {/* Poligon Listesi (hover -> sarı vurgu, tık -> seç, Delete -> sil, Ctrl+Z -> geri al) */}
                <div className="space-y-1.5">
                  <p className="ipucu">
                    {etiketModu === "secim"
                      ? "🖱 Seçim modu: fotoğraftaki herhangi bir poligona tıklayıp seçin, Delete tuşuyla silin veya Ctrl+Z ile geri alın. Listede üzerine gelince sarı vurgulanır."
                      : etiketModu === "sam"
                        ? "✨ 1-Tık SAM 2.1: eksik nesnenin tam üzerine tek tıklayın, SAM 2.1 maskesini otomatik çizer."
                        : "✏️ Manuel mod: köşelere tıklayıp ‘Kapat’ (veya çift tık) ile poligonu tamamlayın."}
                  </p>
                  {poligonlar.map((p, idx) => {
                    const sb = sinifBilgi(p.sinifId);
                    const vurgulu = vurguluIdx === idx || seciliPolIdx === idx;
                    return (
                      <div key={idx}
                        onMouseEnter={() => setVurguluIdx(idx)}
                        onMouseLeave={() => setVurguluIdx((v) => (v === idx ? null : v))}
                        onClick={() => setSeciliPolIdx(idx)}
                        className={`flex items-center justify-between gap-2 rounded border px-2.5 py-1 text-xs cursor-pointer transition ${
                          vurgulu ? "border-yellow-400 bg-yellow-400/15" : "border-zemin-cizgi hover:border-slate-500"
                        }`}>
                        <span className="flex items-center gap-2 font-semibold">
                          <span className="inline-block h-2.5 w-2.5 rounded-full"
                            style={{ backgroundColor: vurgulu ? VURGU_RENK : sb.renk }} />
                          #{idx + 1} {sb.ad} <span className="font-normal text-slate-400">({p.noktalar.length} nokta)</span>
                        </span>
                        <div className="flex items-center gap-2" onClick={(e) => e.stopPropagation()}>
                          <select className="girdi py-0.5 text-xs" value={p.sinifId}
                            onChange={(e) => {
                              const yeniId = Number(e.target.value);
                              poligonDegistir(poligonlar.map((x, i) => i === idx ? { ...x, sinifId: yeniId } : x));
                            }}>
                            {SINIFLAR.map((s) => <option key={s.id} value={s.id}>{s.ad}</option>)}
                          </select>
                          <button className="text-durum-kirmizi hover:underline"
                            onClick={() => poligonSil(idx)}>
                            Sil
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            ) : (
              <p className="ipucu">Etiketlemek için soldan bir fotoğraf seçin veya kameradan yeni fotoğraf çekin.</p>
            )}
          </div>

          {/* Eğitim, Doğrulama ve Canlı Hibrit Model Yükleme */}
          <div className="kart space-y-3">
            <h2 className="etiket">YOLO11n-seg Eğitim, Doğrulama &amp; Canlı Yükleme</h2>
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-xs text-slate-300">
                Epoch:
                <input type="number" min={5} max={300} value={epochs}
                  onChange={(e) => setEpochs(Math.max(5, Number(e.target.value) || 60))}
                  className="girdi ml-1.5 w-20 py-1 text-xs" />
              </label>
              <button className="dugme dugme-kucuk"
                disabled={egitim?.durum === "calisiyor" || onayliSayisi < 3}
                onClick={egitimiBaslat}>
                {egitim?.durum === "calisiyor" ? "⏳ Eğitiliyor…" : "🚀 YOLO11n-seg Eğit"}
              </button>
              <button className="dugme-ikincil dugme-kucuk"
                disabled={dogrulaniyor || onayliSayisi < 3}
                onClick={testMetrikleriniOlc}>
                {dogrulaniyor ? "Ölçülüyor…" : "📊 Test Metriklerini Ölç"}
              </button>
            </div>

            {egitim && egitim.durum !== "bosta" && (
              <div className="rounded-lg border border-zemin-cizgi bg-neutral-950 p-2.5 text-xs space-y-1">
                <p className="font-semibold text-slate-200">
                  Eğitim durumu: <span className="uppercase">{egitim.durum}</span>
                  {egitim.hata ? ` — ${egitim.hata}` : ""}
                </p>
                <div className="max-h-28 overflow-y-auto font-mono text-[11px] text-slate-400">
                  {egitim.loglar.map((satir, i) => <div key={i}>{satir}</div>)}
                </div>
              </div>
            )}

            {metrik && (
              <div className="grid grid-cols-3 gap-2 rounded-lg border border-durum-yesil/40 bg-durum-yesil/10 p-2.5 text-xs">
                <div><b>mAP@50:</b> %{Math.round(metrik.mAP50 * 100)}</div>
                <div><b>Precision:</b> %{Math.round(metrik.precision * 100)}</div>
                <div><b>Recall:</b> %{Math.round(metrik.recall * 100)}</div>
                <div><b>F1:</b> %{Math.round(metrik.f1 * 100)}</div>
                <div><b>Adet Doğr.:</b> %{Math.round(metrik.adetDogrulugu * 100)}</div>
                <div><b>FPS:</b> {metrik.fps} ({metrik.goruntuSayisi} test)</div>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-zemin-cizgi bg-neutral-950/60 px-3 py-2 text-xs">
              <span className="font-semibold text-sky-300">YOLO Güven Eşiği:</span>
              <input
                type="range"
                min={0.35}
                max={0.95}
                step={0.01}
                value={yoloEsik}
                onChange={(e) => setYoloEsik(Number(e.target.value))}
                className="w-36 accent-sky-400"
              />
              <span className="font-mono font-bold text-slate-100">%{Math.round(yoloEsik * 100)}</span>
              <button type="button" className="dugme-ikincil dugme-kucuk" onClick={() => void yoloEsikKaydet(yoloEsik)}>
                Eşiği Kaydet
              </button>
              <span className="text-slate-400">
                Aktif: {saglik?.hibrit?.yoloAktif ? `YOLO (${saglik.hibrit.arkaUc})` : "OpenCV"}
              </span>
            </div>

            <div className="flex flex-wrap gap-2">
              <input className="girdi flex-1 text-xs" value={modelYolu} onChange={(e) => setModelYolu(e.target.value)}
                placeholder="yolo/modeller/best.onnx" />
              <button className="dugme dugme-kucuk" disabled={modelYukleniyor} onClick={() => modelAktifEt(modelYolu)}>
                Modeli Canlı Yükle
              </button>
              <button className="dugme-ikincil dugme-kucuk" disabled={modelYukleniyor} onClick={() => modelAktifEt(null)}>
                OpenCV&apos;ye Dön
              </button>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
