import { test, expect } from "@playwright/test";
import { API, girisYap, tokenAl } from "./yardimcilar";

const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
const JSON_BASLIK = { "Content-Type": "application/json" };

interface Bolme { id: number; urunAdi?: string; adet: number }

const gonder = (yol: string, govde: unknown) =>
  fetch(`${VISION}${yol}`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify(govde) });

async function bolmeler(token: string): Promise<Bolme[]> {
  const kutular = (await (await fetch(`${API}/api/stok`, { headers: { Authorization: `Bearer ${token}` } })).json()) as
    { bolmeler?: Bolme[] }[];
  return kutular.flatMap((k) => k.bolmeler ?? []);
}

// Kart gerekmez: görüntü servisi VISION_DONANIM_SIM=1 ile açıkken seri satırlar HTTP'den beslenir.
test("donanım doğrulama: tartı ve kamera eşleşince onayla stok güncellenir", async ({ page }) => {
  const durum = await fetch(`${VISION}/donanim`).then((r) => r.json()).catch(() => null);
  test.skip(!durum?.simulasyon, "Görüntü servisi donanım simülasyonuyla (VISION_DONANIM_SIM=1) açık değil");

  const token = await tokenAl();
  const once = await bolmeler(token);
  const somun = once.find((b) => /somun/i.test(b.urunAdi ?? ""))!;
  const civata = once.find((b) => /civata/i.test(b.urunAdi ?? ""))!;
  const satirlar = (s: number, c: number) => [`STOK | SOMUN=${s} | CIVATA=${c} | NET=${s * 30 + c * 41}.00 g | LED=MAVI`];

  await gonder("/kaynak", { tip: "sim" });
  await gonder("/sim/sahne", { nesneler: [{ tip: "somun", adet: 3 }, { tip: "civata", adet: 2 }] });

  // Kart saniyede bir rapor yazar; test de ölçümü taze tutar.
  let adetler: [number, number] = [3, 1];
  const nabiz = setInterval(() => { gonder("/donanim/satir", { satirlar: satirlar(...adetler) }).catch(() => undefined); }, 700);

  try {
    await girisYap(page);
    await page.goto("/donanim");

    // 1) Tartı civatayı 1 sayıyor, kamera 2: kayıt kapalı
    await expect(page.getByTestId("donanim-satir-somun")).toContainText("Eşleşti");
    await expect(page.getByTestId("donanim-satir-civata")).toContainText("Kontrol et");
    await expect(page.getByTestId("donanim-onayla")).toBeDisabled();

    // 2) Eşleşince onay istenir, onaylanınca stok yazılır
    adetler = [3, 2];
    await expect(page.getByTestId("donanim-satir-civata")).toContainText("Eşleşti");
    await page.getByTestId("donanim-onayla").click();
    await expect(page.getByTestId("donanim-onay")).toContainText("güncellenecek");
    await page.getByTestId("donanim-evet").click();
    await expect(page.getByTestId("donanim-sonuc")).toContainText("Somun 3 adet, Civata 2 adet");

    const sonra = await bolmeler(token);
    expect(sonra.find((b) => b.id === somun.id)!.adet).toBe(3);
    expect(sonra.find((b) => b.id === civata.id)!.adet).toBe(2);
  } finally {
    clearInterval(nabiz);
    // Diğer testlerin ve demonun stoğu bozulmasın
    for (const b of [somun, civata]) {
      await fetch(`${API}/api/stok/${b.id}/sayim`, {
        method: "POST", headers: { ...JSON_BASLIK, Authorization: `Bearer ${token}` },
        body: JSON.stringify({ yeniAdet: b.adet, aciklama: "e2e sonrası geri alma" }),
      });
    }
    await gonder("/donanim/satir", { satirlar: [] });
  }
});
