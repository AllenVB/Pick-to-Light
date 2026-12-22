"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { vision, type Tespit } from "@/lib/vision";

/**
 * Tarayıcı kamerası.
 *
 * Neden tarayıcıdan? Windows, masaüstü uygulamalarının (Python/OpenCV) kameraya erişimini ayrı bir
 * gizlilik anahtarıyla kapatabilir. Tarayıcı ise kendi izin penceresini açar: kullanıcı "İzin ver" der ve
 * kamera çalışır. Tarayıcı kareleri görüntü servisine gönderir (POST /kare); servis o kareleri tanır ve
 * backend teyit anında aynı kareleri kullanır.
 */

export type KameraDurumu = "kapali" | "izin-bekliyor" | "acik" | "hata";

const KARE_GEN = 640;
const KARE_YUK = 480;
const GONDERME_ARALIGI_MS = 250;   // ~4 kare/sn: tanıma için yeterli, ağı yormaz

function hataMetni(hata: unknown): string {
  if (typeof window !== "undefined" && !window.isSecureContext) {
    return "Tarayıcı kamerası yalnızca güvenli adreste (localhost ya da https) açılır.";
  }
  const ad = hata instanceof DOMException ? hata.name : "";
  switch (ad) {
    case "NotAllowedError":
      return "Kamera izni verilmedi. Adres çubuğundaki kamera/kilit simgesinden izin verip tekrar deneyin.";
    case "NotFoundError":
      return "Bu bilgisayarda kamera bulunamadı.";
    case "NotReadableError":
      return "Kamera başka bir uygulamada açık olabilir. Onu kapatıp tekrar deneyin.";
    case "OverconstrainedError":
      return "Kamera istenen çözünürlüğü desteklemiyor.";
    default:
      return "Kamera açılamadı.";
  }
}

export function useTarayiciKamera() {
  const videoEl = useRef<HTMLVideoElement | null>(null);
  const akisRef = useRef<MediaStream | null>(null);
  const [durum, setDurum] = useState<KameraDurumu>("kapali");
  const [hata, setHata] = useState<string | null>(null);

  // Kaynak "tarayıcı"ya yeni geçildiğinde <video> henüz ekranda olmayabilir: izin alınır ama eleman sonradan
  // gelir. Bu yüzden akış, eleman ekrana geldiği anda da bağlanır (callback ref).
  const videoRef = useCallback((dugum: HTMLVideoElement | null) => {
    videoEl.current = dugum;
    if (dugum && akisRef.current && dugum.srcObject !== akisRef.current) {
      dugum.srcObject = akisRef.current;
      void dugum.play().catch(() => undefined);
    }
  }, []);

  const durdur = useCallback(() => {
    akisRef.current?.getTracks().forEach((t) => t.stop());
    akisRef.current = null;
    if (videoEl.current) videoEl.current.srcObject = null;
    setDurum("kapali");
  }, []);

  const baslat = useCallback(async () => {
    if (akisRef.current) return;
    setHata(null);
    setDurum("izin-bekliyor");
    try {
      // 4:3 istenir ki sunucudaki 640×480 çerçeveyle ve ekrandaki kutularla hizalı kalsın.
      let akis: MediaStream;
      try {
        akis = await navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: KARE_GEN }, height: { ideal: KARE_YUK }, aspectRatio: { ideal: 4 / 3 } },
          audio: false,
        });
      } catch (ilk) {
        // İzin reddi dışındaki hatalarda (çözünürlük/oran desteği vb.) kısıtsız yeniden denenir.
        if (ilk instanceof DOMException && (ilk.name === "NotAllowedError" || ilk.name === "NotFoundError")) throw ilk;
        akis = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
      }
      akisRef.current = akis;
      if (videoEl.current) {
        videoEl.current.srcObject = akis;
        await videoEl.current.play().catch(() => undefined);
      }
      setDurum("acik");
    } catch (h) {
      setHata(hataMetni(h));
      setDurum("hata");
    }
  }, []);

  // Kamera açıkken kareler servise gönderilir. Önceki gönderim bitmeden yenisi başlamaz.
  useEffect(() => {
    if (durum !== "acik") return;

    const tuval = document.createElement("canvas");
    tuval.width = KARE_GEN;
    tuval.height = KARE_YUK;
    const ctx = tuval.getContext("2d");
    let yolda = false;

    const t = setInterval(() => {
      const video = videoEl.current;
      if (!ctx || !video || yolda || video.readyState < 2 || video.videoWidth === 0) return;

      // Merkezden 4:3 kırpma: ekrandaki object-cover görünümüyle birebir aynı alan.
      const oran = KARE_GEN / KARE_YUK;
      let kw = video.videoWidth, kh = video.videoHeight, kx = 0, ky = 0;
      if (kw / kh > oran) { const yeni = kh * oran; kx = (kw - yeni) / 2; kw = yeni; }
      else { const yeni = kw / oran; ky = (kh - yeni) / 2; kh = yeni; }
      ctx.drawImage(video, kx, ky, kw, kh, 0, 0, KARE_GEN, KARE_YUK);

      yolda = true;
      tuval.toBlob(
        (blob) => {
          if (!blob) { yolda = false; return; }
          vision.kareGonder(blob).finally(() => { yolda = false; });
        },
        "image/jpeg",
        0.7,
      );
    }, GONDERME_ARALIGI_MS);

    return () => clearInterval(t);
  }, [durum]);

  // Sayfadan çıkınca kamera kapanır (ışık yanık kalmasın).
  useEffect(() => durdur, [durdur]);

  return { videoRef, durum, hata, baslat, durdur };
}

/** Tespit edilen nesnelerin çevresine kutu ve ürün adı çizer (kutular 640×480 çerçevenin pikselleridir). */
export function TespitKatmani({ tespitler, numarali = false, genislik = KARE_GEN, yukseklik = KARE_YUK }: {
  tespitler: Tespit[];
  /** Tespitlerin çıkarıldığı karenin piksel boyutu; verilmezse tarayıcı kamerasının gönderdiği boyut. */
  genislik?: number;
  yukseklik?: number;
  /** Öğretmede nesneleri listeyle eşleştirmek için etiketlerin başına #1, #2… yazılır. */
  numarali?: boolean;
}) {
  return (
    <div className="pointer-events-none absolute inset-0" aria-hidden>
      {tespitler.map((t, i) => {
        const [x, y, w, h] = t.kutu;
        const taninan = t.urunId !== null;
        const uyariDurum = !taninan && (t.durum === "ust_uste" || t.durum === "temas" || t.durum === "belirsiz");
        const sinirRenk = taninan
          ? "border-durum-yesil"
          : uyariDurum
            ? "border-durum-sari"
            : "border-durum-kirmizi";
        const etiketRenk = taninan
          ? "bg-durum-yesil/90"
          : uyariDurum
            ? "bg-durum-sari/90 text-slate-950"
            : "bg-durum-kirmizi/90";
        const etiketMetin = taninan
          ? `${t.urunAdi} %${Math.round(t.guven * 100)}`
          : t.durum === "ust_uste"
            ? "üst üste!"
            : t.durum === "temas"
              ? "temas!"
              : t.durum === "belirsiz"
                ? "belirsiz"
                : "bilinmiyor";
        return (
          <div key={i} className={`absolute rounded-sm border-2 ${sinirRenk}`}
            style={{
              left: `${(x / genislik) * 100}%`, top: `${(y / yukseklik) * 100}%`,
              width: `${(w / genislik) * 100}%`, height: `${(h / yukseklik) * 100}%`,
            }}>
            <span className={`absolute -top-5 left-0 whitespace-nowrap rounded px-1 text-[10px] font-bold text-white ${etiketRenk}`}>
              {numarali ? `#${i + 1} ` : ""}{etiketMetin}
            </span>
          </div>
        );
      })}
    </div>
  );
}
