import { expect, test, type Page } from "@playwright/test";
import { benzersizNo, bolmeBul, girisYap, kutulariCevrimiciBekle, stokAyarla, tokenAl, API } from "./yardimcilar";

/**
 * Çift teyitli toplama: ESP32 v3 kartının raporu ve kameranın sahne sayımı taklit edilir (donanım gerekmez);
 * sipariş, stok ve teyit gerçek API üzerinde çalışır. Kalem, tartı VE kamera aynı adedi doğrulayınca onaylanır.
 */

interface Kart {
  durum: string;
  secili: string;
  bekleyenAdet: number | null;
  islemler: { no: number; malzeme: string; ad: string; adet: number; eskiAdet: number; yeniAdet: number }[];
}

interface Sahne { urunId: number; adet: number }

async function tartiyiTaklitEt(page: Page, kart: Kart, sahne: Sahne) {
  let seq = 0;
  const json = (govde: unknown) => ({ contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify(govde) });
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    if (yol === "/saglik") return route.fulfill(json({ durum: "hazir", kaynak: "sim", sanal: true, kareVar: true, profilSayisi: 1 }));
    if (yol === "/sahne") return route.fulfill(json({
      urunler: sahne.adet ? [{ urunId: sahne.urunId, urunAdi: "Somun M6", adet: sahne.adet }] : [],
      bilinmeyen: 0, nesneSayisi: sahne.adet, kararli: true,
    }));
    if (yol !== "/donanim") return route.abort();
    return route.fulfill(json({
      kutuphaneVar: true, bagli: true, port: "COM5", baglantiHatasi: null, portlar: [], simulasyon: false,
      somun: 6, civata: 5, gram: 397, gecerli: true, sonVeriSn: 0.3, mesaj: null, protokol: "json",
      kart: {
        durum: kart.durum, secili: kart.secili, kararli: true, fark: null, bekleyenAdet: kart.bekleyenAdet,
        mod: "manual", seq: ++seq, taze: true,
        stok: [
          { id: "somun", ad: "M6 Somun", adet: 6, birimG: 30 },
          { id: "civata", ad: "M8 Civata", adet: 5, birimG: 41 },
        ],
      },
      islemler: kart.islemler,
      sonIslemNo: kart.islemler.at(-1)?.no ?? 0,
    }));
  });
}

async function somunSiparisiBaslat(): Promise<{ no: string; urunId: number }> {
  const token = await tokenAl();
  await kutulariCevrimiciBekle(token);
  const bolme = await bolmeBul(token, "SOM-M6");
  await stokAyarla(token, bolme.id, 100);
  const basliklar = { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
  const no = benzersizNo("TRT");
  const olustur = await fetch(`${API}/api/siparisler`, {
    method: "POST", headers: basliklar,
    body: JSON.stringify({ siparisNo: no, kalemler: [{ urunId: bolme.urunId, miktar: 2 }] }),
  });
  const siparis = (await olustur.json()) as { id: number };
  await fetch(`${API}/api/siparisler/${siparis.id}/baslat`, { method: "POST", headers: basliklar });
  return { no, urunId: bolme.urunId! };
}

test("tartı -2 gösterse de kamera 2 eksilme görmeden onaylanmaz; ikisi doğrulayınca onaylanır", async ({ page }) => {
  const { no, urunId } = await somunSiparisiBaslat();
  const kart: Kart = { durum: "ready", secili: "civata", bekleyenAdet: null, islemler: [] };
  const sahne: Sahne = { urunId, adet: 6 };
  await tartiyiTaklitEt(page, kart, sahne);
  await girisYap(page);
  await page.goto(`/siparis/${no}`);

  const durum = page.getByTestId("tarti-durumu");
  await expect(page.getByTestId("tarti-istegi")).toContainText("2 adet Somun M6");
  await expect(durum).toContainText("Tartıda M6 Somun seçin");

  // Yanlış ürün ve fazla alım onaylanmaz.
  Object.assign(kart, { secili: "somun", durum: "pending", bekleyenAdet: -3 });
  await expect(durum).toContainText("1 adet geri koyun");
  await expect(page.getByTestId("siparis-onaylandi")).toHaveCount(0);

  kart.bekleyenAdet = -2;
  await expect(page.getByTestId("tarti-teyidi")).toContainText("✓", { timeout: 15_000 });
  await page.waitForTimeout(2000);
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "IsikYandi");

  // Kamera kapta 2 eksilme görünce kalem onaylanır.
  sahne.adet = 4;
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "Alindi");
});

test("tartı -2 işlemini kaydedince sipariş onaylanır; ekran açılmadan önceki işlem sayılmaz", async ({ page }) => {
  const { no, urunId } = await somunSiparisiBaslat();
  const eski = { no: 1, malzeme: "somun", ad: "M6 Somun", adet: -2, eskiAdet: 8, yeniAdet: 6 };
  const kart: Kart = { durum: "ready", secili: "civata", bekleyenAdet: null, islemler: [eski] };
  const sahne: Sahne = { urunId, adet: 6 };
  await tartiyiTaklitEt(page, kart, sahne);
  await girisYap(page);
  await page.goto(`/siparis/${no}`);

  await expect(page.getByTestId("tarti-durumu")).toContainText("Tartıda M6 Somun seçin");
  await page.waitForTimeout(2000);
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "IsikYandi");

  // Kamera önce eksilmeyi görür, tartı işlemi sonra gelir: sıra fark etmez.
  sahne.adet = 4;
  await expect(page.getByTestId("kamera-teyidi")).toContainText("✓", { timeout: 15_000 });
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "IsikYandi");
  kart.islemler = [eski, { no: 2, malzeme: "somun", ad: "M6 Somun", adet: -2, eskiAdet: 6, yeniAdet: 4 }];
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible({ timeout: 15_000 });
});
