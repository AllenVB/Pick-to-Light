/**
 * Kameralı testler görüntü kaynağını sanal sahneye alır. Koşu bitince kullanıcının kaynağı
 * (ör. tarayıcı kamerası) geri verilir; yoksa canlı kamera sessizce kapalı kalırdı.
 */
export default async function bitir() {
  const vision = process.env.PTL_VISION ?? "http://localhost:5100";
  const onceki = process.env.PTL_ONCEKI_KAYNAK;
  if (!onceki || onceki === "sim") return;

  await fetch(`${vision}/sim/sahne`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nesneler: [] }),
  }).catch(() => undefined);
  await fetch(`${vision}/kaynak`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tip: onceki }),
  }).catch(() => undefined);
}
