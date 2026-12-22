"use client";

import { useEffect, useState } from "react";
import { TespitKatmani, useTarayiciKamera } from "@/components/TarayiciKamera";
import { oturumOku } from "@/lib/api";
import { vision, type FotografKaydi, type FotografSonucu, type KameraCihazi, type SahneNesnesi, type TaniYaniti, type VisionSaglik } from "@/lib/vision";
import { useToast } from "@/components/Toast";
import { FotograftanOgret } from "@/components/FotograftanOgret";
import { SayimAlaniKatmani, SayimAlaniPaneli, useSayimAlanlari } from "@/components/SayimAlanlari";

const SAHNELER: { ad: string; nesneler: SahneNesnesi[] }[] = [
  { ad: "3 civata", nesneler: [{ tip: "civata", adet: 3 }] },
  { ad: "4 somun", nesneler: [{ tip: "somun", adet: 4 }] },
  { ad: "Karışık", nesneler: [{ tip: "civata", adet: 2 }, { tip: "somun", adet: 3 }] },
  { ad: "Boş masa", nesneler: [] },
];

const KAYNAKLAR = [
  { tip: "tarayici", ad: "Tarayıcı kamerası", ipucu: "İzin ister; Windows engeline takılmaz" },
  { tip: "sim", ad: "Sanal sahne", ipucu: "Kamera olmadan deneme" },
  { tip: "kamera:0", ad: "Sunucu kamerası", ipucu: "Python'un doğrudan açtığı kamera" },
] as const;

/**
 * Canlı görüntü kartı: kaynak seçimi (tarayıcı kamerası / sanal sahne / sunucu kamerası), önizleme ve
 * tanınan nesnelerin kutuları. Kamera & Tanıma ve Tartı & Sayım sayfaları ortak kullanır.
 */
const KALITE_ACIKLAMA: Record<string, string> = {
  karanlik: "Ortam çok karanlık: masayı aydınlatın.",
  patlak: "Görüntü aşırı parlak (parlama ya da fazla pozlama): ışığı kamerayla çakışmayacak şekilde yönlendirin.",
  duzensiz_isik: "Işık masaya eşit dağılmıyor (bir yan çok parlak/karanlık): lambayı yukarıdan ve ortadan tutun.",
  bulanik: "Görüntü bulanık: kamera odağını ayarlayın ya da lensi temizleyin.",
};

export function KameraGorunumu({ saglik, tani, yenile, dondurulmus, otomatikAc = false }: {
  /** Doluysa canlı görüntü yerine bu donmuş kare gösterilir (ürün onayı beklerken). */
  dondurulmus?: string | null;
  saglik: VisionSaglik | null | undefined;
  tani: TaniYaniti | null;
  /** Kaynak değiştikten sonra üst sayfanın sağlık/tanı bilgisini hemen tazelemesi için. */
  yenile: () => void;
  /** Tarayıcı kamerası izin verilmemiş olsa da kendiliğinden açılmaya çalışılır. */
  otomatikAc?: boolean;
}) {
  const toast = useToast();
  const kamera = useTarayiciKamera();
  const [degistiriliyor, setDegistiriliyor] = useState(false);
  const [foto, setFoto] = useState<FotografSonucu | null>(null);
  const [cekiliyor, setCekiliyor] = useState(false);
  /** Sunucu kamerasının en/boy oranı (ör. telefon 16:9). Çerçeve bu oranı alır: kutular görüntüyle birebir oturur. */
  const [akisOrani, setAkisOrani] = useState<number | null>(null);
  // Fotoğraftan öğretme: nesneler numaralanır, yanlış/tanınmayan nesne doğru ürünle öğretilir.
  const [ogretModu, setOgretModu] = useState(false);

  // Kayıt: Kaydet → "ürün ve adet doğru mu?" → (gerekirse düzelt) → kaydedildi
  const [kayitAsama, setKayitAsama] = useState<"yok" | "onay" | "duzelt" | "kaydedildi">("yok");
  const [adetler, setAdetler] = useState<Record<number, string>>({});
  const [kaydediliyor, setKaydediliyor] = useState(false);
  const [sonKayit, setSonKayit] = useState<FotografKaydi | null>(null);
  const [kayitlar, setKayitlar] = useState<FotografKaydi[]>([]);
  const [kameralar, setKameralar] = useState<KameraCihazi[]>([]);
  const [kameralarTaraniyor, setKameralarTaraniyor] = useState(false);
  const [veriSayisi, setVeriSayisi] = useState<number>(0);
  const [veriKaydediliyor, setVeriKaydediliyor] = useState(false);

  const kayitlariYukle = () => {
    vision.fotografKayitlari(5).then((k) => setKayitlar(k ?? [])).catch(() => undefined);
    vision.veriOzeti().then((v) => { if (v) setVeriSayisi(v.toplam); }).catch(() => undefined);
  };

  async function yoloVeriKaydet() {
    setVeriKaydediliyor(true);
    try {
      const r = await vision.veriKaydet("train");
      if (!r) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      setVeriSayisi(r.ozet.toplam);
      toast(`YOLO veri setine kaydedildi: ${r.dosya} (${r.taslakEtiketSayisi} taslak etiket)`, "basari");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Veri kaydedilemedi.", "hata");
    } finally {
      setVeriKaydediliyor(false);
    }
  }
  const kameralariTara = async () => {
    setKameralarTaraniyor(true);
    try {
      const sonuc = await vision.kameralar();
      if (sonuc) setKameralar(sonuc.kameralar);
    } finally {
      setKameralarTaraniyor(false);
    }
  };
  useEffect(() => {
    if (saglik) {
      kayitlariYukle();
      void kameralariTara();
    }
  }, [!!saglik]);   // eslint-disable-line react-hooks/exhaustive-deps

  function kaydiBaslat() {
    if (!foto) return;
    setAdetler(Object.fromEntries(foto.urunler.map((u) => [u.urunId, String(u.adet)])));
    setKayitAsama("onay");
  }

  /** Kullanıcı ürün ve adetleri onayladı: kaydet. `duzeltilmis` true ise kullanıcının girdiği adetler yazılır. */
  async function kaydet(duzeltilmis: boolean) {
    if (!foto) return;
    setKaydediliyor(true);
    try {
      const urunler = duzeltilmis
        ? foto.urunler.map((u) => ({ urunId: u.urunId, adet: Math.max(0, Math.floor(Number(adetler[u.urunId]) || 0)) }))
        : undefined;
      const kayit = await vision.fotografKaydet({ fotografId: foto.fotografId, onaylayan: oturumOku()?.adSoyad ?? null, urunler });
      if (!kayit) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      setSonKayit(kayit);
      setKayitAsama("kaydedildi");
      kayitlariYukle();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Kaydedilemedi.", "hata");
    } finally {
      setKaydediliyor(false);
    }
  }

  function fotografiKapat() {
    setFoto(null);
    setOgretModu(false);
    setKayitAsama("yok");
    setSonKayit(null);
  }

  /** Şu anki kareyi çeker, görüntüyü dondurur ve karedeki ürünleri tespit eder. */
  async function fotografCek(): Promise<boolean> {
    setCekiliyor(true);
    try {
      const sonuc = await vision.fotografCek();
      if (sonuc) { setFoto(sonuc); setKayitAsama("yok"); setSonKayit(null); return true; }
      toast("Görüntü servisine ulaşılamadı.", "hata");
    } catch (h) {
      toast(h instanceof Error ? h.message : "Fotoğraf çekilemedi.", "hata");
    } finally {
      setCekiliyor(false);
    }
    return false;
  }

  /** "Öğret": fotoğraf yoksa önce çeker, sonra fotoğraftaki nesneleri öğretme panelini açar. */
  async function ogretmeyiAc() {
    if (foto || await fotografCek()) { setOgretModu(true); setKayitAsama("yok"); }
  }

  const bagli = !!saglik;
  const kaynak = saglik?.kaynak ?? null;
  const tarayici = kaynak === "tarayici";
  const sayim = useSayimAlanlari(bagli ? kaynak : null, yenile);

  // Kaynak başka bir yerden (ya da önceki oturumdan) tarayıcıya ayarlıysa ve izin daha önce verilmişse
  // kamera sessizce açılır; izin yoksa kullanıcı "Kamerayı aç" der.
  useEffect(() => {
    if (!tarayici || kamera.durum !== "kapali") return;
    // Toplama ekranında kamera sorulmadan açılır: izin yoksa tarayıcı penceresini burada gösterir.
    if (otomatikAc) { kamera.baslat(); return; }
    navigator.permissions?.query({ name: "camera" as PermissionName })
      .then((p) => { if (p.state === "granted") kamera.baslat(); })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tarayici]);

  async function kaynakSec(tip: string) {
    setDegistiriliyor(true);
    try {
      const secilenCihaz = kameralar.find((k) => k.tip === tip)?.hamAd ?? null;
      const sonuc = await vision.kaynakSec(tip, secilenCihaz);
      if (!sonuc) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      if (tip === "tarayici") await kamera.baslat();   // izin penceresi burada açılır
      else kamera.durdur();
      if (sonuc.kalibrasyonGecersiz) {
        toast("Kamera değiştirildi: önceki zemin kalibrasyonu geçersiz, lütfen yeniden kalibre edin.", "bilgi");
      }
      yenile();
    } catch (h) {
      toast(h instanceof Error ? h.message : "Kaynak değiştirilemedi.", "hata");
    } finally {
      setDegistiriliyor(false);
    }
  }

  // Sunucu "zemin dolu" dediyse (ör. sabit boş kaplar) kullanıcı bilerek yine de kalibre edebilir.
  const [zeminDolu, setZeminDolu] = useState(false);
  const [yoloEsik, setYoloEsik] = useState<number>(0.65);

  useEffect(() => {
    const sunucuEsik = saglik?.hibrit?.guvenEsik;
    if (typeof sunucuEsik === "number") setYoloEsik(sunucuEsik);
  }, [saglik?.hibrit?.guvenEsik]);

  async function yoloEsikKaydet(deger: number) {
    setYoloEsik(deger);
    try {
      const r = await vision.yoloAyar(deger);
      if (r) {
        toast(`YOLO güven eşiği %${Math.round(r.guvenEsik * 100)} olarak güncellendi.`, "basari");
        yenile();
      }
    } catch (h) {
      toast(h instanceof Error ? h.message : "YOLO güven eşiği güncellenemedi.", "hata");
    }
  }

  /** Boş zemini referans alır (ışık ve zemin farkını daha iyi ayırır) ya da referansı kaldırır. */
  async function zeminKalibrasyonu(sil: boolean, zorla = false) {
    try {
      const sonuc = sil ? await vision.zeminKalibrasyonuSil() : await vision.zeminKalibreEt(zorla);
      if (!sonuc) { toast("Görüntü servisine ulaşılamadı.", "hata"); return; }
      toast(sil ? "Zemin kalibrasyonu kaldırıldı." : "Boş zemin referans olarak kaydedildi.", "basari");
      setZeminDolu(false);
      yenile();
    } catch (h) {
      if (h instanceof Error && h.message.startsWith("Zemin boş değil")) setZeminDolu(true);
      toast(h instanceof Error ? h.message : "Zemin kalibrasyonu başarısız.", "hata");
    }
  }

  async function sahne(nesneler: SahneNesnesi[]) {
    try {
      await vision.simSahne(nesneler);
    } catch (h) {
      toast(h instanceof Error ? h.message : "Sahne ayarlanamadı.", "hata");
    }
  }

  const aktifKameraBilgi = kameralar.find((c) => c.tip === kaynak);
  const kaynakAdi = kaynak === "tarayici" ? "TARAYICI KAMERASI"
    : kaynak === "sim" ? "SANAL SAHNE"
    : aktifKameraBilgi ? aktifKameraBilgi.ad.toUpperCase()
    : kaynak?.startsWith("kamera") ? `SUNUCU KAMERASI (${kaynak})` : "—";

  return (
    <section className="kart space-y-3" data-test="kamera-gorunumu">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="etiket">Canlı görüntü</h2>
        <span className={`rozet ${bagli ? "bg-durum-yesil/15 text-durum-yesil" : "bg-slate-600/20 text-slate-400"}`}
          data-test="kamera-kaynak-rozeti">
          ● {bagli ? kaynakAdi : "BAĞLANTI YOK"}
        </span>
      </div>

      {bagli && (
        <div className="flex flex-wrap items-center gap-2" data-test="kaynak-secici">
          {KAYNAKLAR.map((k) => {
            const aktif = kaynak === k.tip || (k.tip === "kamera:0" && kaynak?.startsWith("kamera") === true);
            const hedef = k.tip === "kamera:0"
              ? (kameralar.find((c) => c.harici)?.tip ?? kameralar[0]?.tip ?? "kamera:0")
              : k.tip;
            return (
              <button key={k.tip} title={k.ipucu} disabled={degistiriliyor}
                data-test={`kaynak-${k.tip.replace(":", "-")}`}
                onClick={() => kaynakSec(hedef)}
                className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition disabled:opacity-50 ${
                  aktif ? "border-marka-acik bg-marka/25 text-marka-metin" : "border-zemin-cizgi text-slate-300 hover:border-marka-acik/60"}`}>
                {k.ad}
              </button>
            );
          })}
          {kameralar.length > 0 && (
            <div className="flex items-center gap-1.5" data-test="kamera-secim-alani">
              <select
                aria-label="Bağlı kamera seçimi"
                data-test="kamera-secici"
                disabled={degistiriliyor}
                value={kaynak?.startsWith("kamera:") ? kaynak : ""}
                onChange={(e) => { if (e.target.value) void kaynakSec(e.target.value); }}
                className="girdi py-1 text-xs"
              >
                {!kaynak?.startsWith("kamera:") && <option value="">Kamera seçin…</option>}
                {kameralar.map((c) => (
                  <option key={c.tip} value={c.tip}>
                    {c.ad} [{c.tip}]
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="dugme-ikincil dugme-kucuk"
                disabled={kameralarTaraniyor || degistiriliyor}
                onClick={() => void kameralariTara()}
                title="Bağlı USB ve dahili kameraları yeniden tara"
                data-test="kameralari-tara"
              >
                {kameralarTaraniyor ? "Taranıyor…" : "↻ Tara"}
              </button>
            </div>
          )}
        </div>
      )}

      {bagli && (
        <div className="flex flex-wrap items-center gap-2" data-test="zemin-kalibrasyonu">
          <button className="dugme-ikincil dugme-kucuk" onClick={() => zeminKalibrasyonu(false)}
            data-test="zemin-kalibre-et">Boş zemini kalibre et</button>
          {zeminDolu && (
            <button className="dugme-ikincil dugme-kucuk" onClick={() => zeminKalibrasyonu(false, true)}
              data-test="zemin-zorla">Görünenler sadece boş kaplar: yine de kalibre et</button>
          )}
          {saglik?.zeminKalibreli && (
            <button className="dugme-ikincil dugme-kucuk" onClick={() => zeminKalibrasyonu(true)}
              data-test="zemin-kalibrasyon-sil">Kalibrasyonu kaldır</button>
          )}
          <span className="ipucu">
            {saglik?.zeminKalibreli
              ? "Zemin kalibreli. Kamera, kaplar ya da ışık yer değiştirirse yeniden kalibre edin."
              : "Kaplar boşken bir kez kalibre edin: kabın kenarı ve gölgesi zemin sayılır, ürün sanılmaz."}
          </span>
        </div>
      )}

      {bagli && saglik?.hibrit?.yoloAktif && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-zemin-cizgi bg-neutral-950/60 px-3 py-2 text-xs">
          <span className="font-semibold text-sky-300">YOLO11-seg Güven Eşiği:</span>
          <input
            type="range"
            min={0.35}
            max={0.95}
            step={0.01}
            value={yoloEsik}
            onChange={(e) => setYoloEsik(Number(e.target.value))}
            onMouseUp={(e) => void yoloEsikKaydet(Number((e.target as HTMLInputElement).value))}
            onTouchEnd={(e) => void yoloEsikKaydet(Number((e.target as HTMLInputElement).value))}
            className="w-36 accent-sky-400"
          />
          <span className="font-mono font-bold text-slate-100">%{Math.round(yoloEsik * 100)}</span>
          <button
            type="button"
            className="dugme-ikincil dugme-kucuk"
            onClick={() => void yoloEsikKaydet(yoloEsik)}
          >
            Uygula
          </button>
          <span className="text-slate-400">
            (Yanlış tespitleri azaltmak için artırın; boş kapta 0 ürün için boş zemini kalibre edin.)
          </span>
        </div>
      )}

      {bagli && saglik?.kameraSorunu === "kopuk" && (
        <p className="rounded-lg border border-durum-kirmizi/40 bg-durum-kirmizi/10 px-3 py-2 text-sm text-durum-kirmizi"
          data-test="kamera-kopuk">
          ⚠ USB kamera bağlantısı kesildi. Kabloyu kontrol edin; sistem yeniden bağlanmayı deniyor veya yukarıdan başka bir kamera seçebilirsiniz.
        </p>
      )}

      {bagli && saglik?.kalibrasyonUyarisi && (
        <p className="rounded-lg border border-durum-sari/40 bg-durum-sari/10 px-3 py-2 text-sm text-durum-sari"
          data-test="kalibrasyon-gecersiz">
          ⚠ {saglik.kalibrasyonUyarisi}
        </p>
      )}

      {bagli && saglik?.zeminUyumsuz && (
        <p className="rounded-lg border border-durum-sari/40 bg-durum-sari/10 px-3 py-2 text-sm text-durum-sari"
          data-test="zemin-uyumsuz">
          Kalibrasyondan sonra kamera ya da kaplar yer değiştirmiş; kayıtlı boş hal artık kullanılmıyor.
          Kaplar boşken <b>Boş zemini kalibre et</b> ile yeniden kaydedin.
        </p>
      )}

      {/* Fotoğraf çekilince panel yerini korur: kaldırılırsa görüntü yukarı zıplar. */}
      {bagli && <div className={foto || dondurulmus ? "invisible" : undefined}><SayimAlaniPaneli {...sayim} /></div>}

      <div className="relative w-full overflow-hidden rounded-lg border border-zemin-cizgi bg-neutral-800"
        style={{ aspectRatio: foto ? foto.genislik / foto.yukseklik : tarayici ? 4 / 3 : akisOrani ?? 4 / 3 }}
        data-test="goruntu-cercevesi">
        {!bagli && <div className="flex h-full items-center justify-center text-sm text-slate-500">görüntü yok</div>}

        {/* Tarayıcı kamerası: yerel video + sunucunun bulduğu kutular */}
        {bagli && tarayici && (
          <>
            <video ref={kamera.videoRef} playsInline muted className="h-full w-full object-cover"
              data-test="tarayici-video" />
            {kamera.durum === "acik" && tani && <TespitKatmani tespitler={tani.tespitler} />}
            {kamera.durum !== "acik" && (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-neutral-900/70 p-4 text-center">
                <p className="text-sm text-slate-200">
                  {kamera.durum === "izin-bekliyor"
                    ? "Tarayıcının kamera izin penceresinde “İzin ver”e basın…"
                    : "Tarayıcı kamerası kapalı."}
                </p>
                {kamera.durum !== "izin-bekliyor" && (
                  <button className="dugme" onClick={() => kamera.baslat()} data-test="kamerayi-ac">Kamerayı aç</button>
                )}
              </div>
            )}
          </>
        )}

        {/* Sanal sahne ve sunucu kamerası: servisin işaretlediği MJPEG akışı */}
        {bagli && !tarayici && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={kaynak ?? "onizleme"}
            src={`${vision.onizlemeUrl}?k=${encodeURIComponent(kaynak ?? "")}`}
            alt="Kamera önizlemesi"
            className="h-full w-full object-contain"
            data-test="kamera-onizleme"
            onLoad={(e) => {
              const { naturalWidth: g, naturalHeight: y } = e.currentTarget;
              if (g > 0 && y > 0) setAkisOrani(g / y);
            }}
          />
        )}
        {foto && (
          <div className="absolute inset-0 bg-neutral-800" data-test="fotograf-karesi">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={foto.goruntu} alt="Çekilen fotoğraf" className="h-full w-full object-contain" />
            <TespitKatmani tespitler={foto.tespitler} numarali={ogretModu}
              genislik={foto.genislik} yukseklik={foto.yukseklik} />
            <span className="absolute left-2 top-2 rounded bg-neutral-900/80 px-2 py-1 text-xs font-bold text-white">
              FOTOĞRAF
            </span>
          </div>
        )}

        {dondurulmus && (
          <div className="absolute inset-0" data-test="donmus-kare">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={dondurulmus} alt="Donmuş kare" className="h-full w-full object-contain" />
            <span className="absolute left-2 top-2 rounded bg-marka/90 px-2 py-1 text-xs font-bold text-white">
              ❄ DONDURULDU
            </span>
          </div>
        )}

        {bagli && <SayimAlaniKatmani alanlar={sayim.alanlar} taslak={sayim.taslak} setTaslak={sayim.setTaslak} />}
      </div>

      {bagli && (
        <div className="flex flex-wrap items-center gap-2">
          {!foto ? (
            <>
              <button className="dugme" disabled={cekiliyor || degistiriliyor} onClick={fotografCek}
                data-test="fotograf-cek">
                {cekiliyor ? "Çekiliyor…" : "📷 Fotoğraf çek"}
              </button>
              <button className="dugme-ikincil" disabled={cekiliyor || degistiriliyor} onClick={ogretmeyiAc}
                title="Tanınmayan ya da yanlış tanınan ürünü fotoğraftan öğretin" data-test="fotograf-ogret">
                🎓 Öğret
              </button>
              <button className="dugme-ikincil" disabled={veriKaydediliyor || degistiriliyor} onClick={yoloVeriKaydet}
                title="Gerçek kamera görüntüsünü ve taslak poligon etiketini YOLO eğitim klasörüne kaydet" data-test="yolo-veri-kaydet">
                {veriKaydediliyor ? "Kaydediliyor…" : `🗂 YOLO Veri (${veriSayisi})`}
              </button>
            </>
          ) : (
            <>
              <button className="dugme" disabled={cekiliyor} onClick={fotografCek} data-test="fotograf-yeniden">
                {cekiliyor ? "Çekiliyor…" : "Yeniden çek"}
              </button>
              {!ogretModu && (
                <button className="dugme-ikincil" onClick={ogretmeyiAc} data-test="fotograf-ogret">🎓 Öğret</button>
              )}
              <button className="dugme-ikincil" onClick={fotografiKapat} data-test="fotograf-kapat">
                Canlıya dön
              </button>
              <a className="dugme-ikincil" href={foto.goruntu} download="fotograf.jpg" data-test="fotograf-indir">
                İndir
              </a>
            </>
          )}
        </div>
      )}

      {foto && ogretModu && <FotograftanOgret foto={foto} setFoto={setFoto} kapat={() => setOgretModu(false)} />}

      {foto && (
        <div className="rounded-lg border border-zemin-cizgi bg-zemin p-3" data-test="fotograf-sonucu">
          <p className="etiket">Fotoğraftaki ürünler</p>
          {foto.nesneSayisi === 0 ? (
            <p className="mt-1 text-sm text-slate-400" data-test="fotograf-bos">
              Fotoğrafta nesne bulunamadı. Ürünü düz bir zemine koyup tekrar çekin.
            </p>
          ) : (
            <>
              <ul className="mt-2 space-y-1" data-test="fotograf-urunler">
                {foto.urunler.map((u) => (
                  <li key={u.urunId} className="flex items-center justify-between text-sm"
                    data-test="fotograf-urun" data-urun={u.urunAdi}>
                    <span className="font-semibold">{u.urunAdi}</span>
                    <span className="rozet bg-durum-yesil/15 text-durum-yesil">{u.adet} adet</span>
                  </li>
                ))}
                {foto.bilinmeyen > 0 && (
                  <li className="flex items-center justify-between text-sm" data-test="fotograf-bilinmeyen">
                    <span className="text-slate-400">Tanınamayan nesne</span>
                    <span className="rozet bg-durum-kirmizi/15 text-durum-kirmizi">{foto.bilinmeyen} adet</span>
                  </li>
                )}
              </ul>
              <p className="ipucu mt-2">Toplam {foto.nesneSayisi} nesne tespit edildi.</p>

              {/* Kayıt: kullanıcı ürünün ve adedin doğru olduğunu onaylamadan kayıt oluşmaz. */}
              {foto.urunler.length > 0 && kayitAsama === "yok" && (
                <button className="dugme mt-3" onClick={kaydiBaslat} data-test="fotograf-kaydet">Kaydet</button>
              )}

              {kayitAsama === "onay" && (
                <div className="mt-3 space-y-3 rounded-lg border border-zemin-cizgi bg-zemin-kart p-3" data-test="kayit-onayi">
                  <p className="text-sm">
                    Fotoğrafta{" "}
                    <b data-test="kayit-onay-ozet">
                      {foto.urunler.map((u) => `${u.adet} adet ${u.urunAdi}`).join(", ")}
                    </b>{" "}
                    görünüyor. <b>Ürün ve adet doğru mu?</b>
                  </p>
                  {foto.bilinmeyen > 0 && (
                    <p className="text-sm text-durum-sari">
                      {foto.bilinmeyen} nesne tanınamadı; bunlar kayda girmez.
                    </p>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <button className="dugme" disabled={kaydediliyor} onClick={() => kaydet(false)} data-test="kayit-dogru">
                      {kaydediliyor ? "Kaydediliyor…" : "✔ Evet, doğru — kaydet"}
                    </button>
                    <button className="dugme-ikincil" disabled={kaydediliyor} onClick={() => setKayitAsama("duzelt")}
                      data-test="kayit-duzelt">Hayır, düzelt</button>
                  </div>
                </div>
              )}

              {kayitAsama === "duzelt" && (
                <div className="mt-3 space-y-3 rounded-lg border border-zemin-cizgi bg-zemin-kart p-3" data-test="kayit-duzeltme">
                  <p className="text-sm">Doğru adetleri girin. Ürün yanlışsa fotoğrafı yeniden çekin.</p>
                  {foto.urunler.map((u) => (
                    <label key={u.urunId} className="flex items-center justify-between gap-3 text-sm">
                      <span className="font-semibold">{u.urunAdi}</span>
                      <input className="girdi w-24 text-right" type="number" min={0} inputMode="numeric"
                        value={adetler[u.urunId] ?? ""} data-test="kayit-adet" data-urun={u.urunAdi}
                        onChange={(e) => setAdetler((a) => ({ ...a, [u.urunId]: e.target.value }))} />
                    </label>
                  ))}
                  <div className="flex flex-wrap gap-2">
                    <button className="dugme" disabled={kaydediliyor} onClick={() => kaydet(true)} data-test="kayit-duzeltilmis-kaydet">
                      {kaydediliyor ? "Kaydediliyor…" : "Bu adetlerle kaydet"}
                    </button>
                    <button className="dugme-ikincil" disabled={kaydediliyor} onClick={() => setKayitAsama("onay")}>Geri</button>
                  </div>
                </div>
              )}

              {kayitAsama === "kaydedildi" && sonKayit && (
                <div className="mt-3 rounded-lg border border-durum-yesil/50 bg-durum-yesil/10 p-3 text-sm" data-test="kayit-tamam">
                  <p className="font-bold text-durum-yesil">✔ Kaydedildi (#{sonKayit.id})</p>
                  <p className="mt-1" data-test="kayit-ozet">
                    {sonKayit.urunler.map((u) => `${u.adet} adet ${u.urunAdi}`).join(", ")} görüntülendi ve kaydedildi.
                  </p>
                  <button className="dugme-ikincil mt-2" onClick={fotografiKapat} data-test="kayit-yeni">Yeni fotoğraf</button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {bagli && kayitlar.length > 0 && (
        <div className="rounded-lg border border-zemin-cizgi bg-zemin-kart p-3" data-test="son-kayitlar">
          <p className="etiket">Son fotoğraf kayıtları</p>
          <ul className="mt-2 divide-y divide-zemin-cizgi">
            {kayitlar.map((k) => (
              <li key={k.id} className="flex items-center justify-between gap-2 py-1.5 text-sm" data-test="kayit-satiri">
                <span>
                  <span className="font-semibold">{k.urunler.map((u) => `${u.adet} × ${u.urunAdi}`).join(", ")}</span>
                  <span className="ipucu ml-2">
                    {new Date(k.zaman * 1000).toLocaleString("tr-TR", { dateStyle: "short", timeStyle: "short" })}
                    {k.onaylayan ? ` · ${k.onaylayan}` : ""}{k.duzeltildi ? " · düzeltildi" : ""}
                  </span>
                </span>
                <a className="text-xs underline" href={vision.fotografKaydiUrl(k.id)} target="_blank" rel="noreferrer">Görüntü</a>
              </li>
            ))}
          </ul>
        </div>
      )}

      {kamera.hata && (
        <p className="rounded-lg border border-durum-kirmizi/40 bg-durum-kirmizi/10 px-3 py-2 text-sm text-durum-kirmizi"
          data-test="kamera-hata">{kamera.hata}</p>
      )}

      {bagli && tarayici && kamera.durum === "acik" && (
        <p className="ipucu" data-test="kamera-ipucu">
          Tarayıcı kamerası açık; kareler tanıma servisine gönderiliyor. Ürünleri düz, tek renkli bir zemine koyun,
          ışığı sabit tutun. Sayfadan çıkınca kamera kapanır.
        </p>
      )}

      {bagli && kaynak?.startsWith("kamera") && saglik?.kameraSorunu === "donuk" && (
        <p className="rounded-lg border border-durum-sari/40 bg-durum-sari/10 px-3 py-2 text-sm text-durum-sari"
          data-test="kamera-donuk">
          Sunucu kamerasından canlı görüntü gelmiyor (Windows, masaüstü uygulamalarının kamerasını kapatmış olabilir).
          <b> Tarayıcı kamerası</b> seçeneğiyle izin verip devam edebilirsiniz.
        </p>
      )}

      {bagli && !saglik?.sanal && (saglik?.goruntuUyarilari?.length ?? 0) > 0 && (
        <ul className="space-y-1 rounded-lg border border-durum-sari/40 bg-durum-sari/10 px-3 py-2 text-sm text-durum-sari"
          data-test="goruntu-uyarilari">
          {saglik!.goruntuUyarilari!.map((kod) => <li key={kod}>{KALITE_ACIKLAMA[kod] ?? kod}</li>)}
        </ul>
      )}

      {saglik?.sanal && (
        <div className="space-y-2" data-test="sim-sahne">
          <p className="ipucu">Kamera takılı değil: masaya parça koyma simülasyonu</p>
          <div className="flex flex-wrap gap-2">
            {SAHNELER.map((s) => (
              <button key={s.ad} className="dugme-ikincil dugme-kucuk" onClick={() => sahne(s.nesneler)}>
                {s.ad}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
