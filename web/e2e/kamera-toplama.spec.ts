import { expect, test, type Page } from "@playwright/test";
import { benzersizNo, bolmeBul, girisYap, kutulariCevrimiciBekle, stokAyarla, tokenAl, API } from "./yardimcilar";

/**
 * Kamerayla toplama: görüntü servisinin sayımı taklit edilir (gerçek kamera ve öğretilmiş profil
 * gerekmez); sipariş, stok ve teyit gerçek API üzerinde çalışır.
 */

interface Sahne { adet: number; bilinmeyen?: number }

async function kamerayiTaklitEt(page: Page, urunId: number, sahne: Sahne) {
  const json = (govde: unknown) => ({ contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify(govde) });
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    if (yol === "/saglik") return route.fulfill(json({ durum: "hazir", kaynak: "sim", sanal: true, kareVar: true, profilSayisi: 1 }));
    if (yol === "/sahne") return route.fulfill(json({
      urunler: sahne.adet ? [{ urunId, urunAdi: "Somun M6", adet: sahne.adet }] : [],
      bilinmeyen: sahne.bilinmeyen ?? 0, nesneSayisi: sahne.adet, kararli: true,
    }));
    return route.abort();
  });
}

test("istenen adet kamerada eksilince sipariş onaylanır", async ({ page }) => {
  const token = await tokenAl();
  await kutulariCevrimiciBekle(token);
  const bolme = await bolmeBul(token, "SOM-M6");
  await stokAyarla(token, bolme.id, 100);

  const basliklar = { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
  const no = benzersizNo("KAM");
  const olustur = await fetch(`${API}/api/siparisler`, {
    method: "POST", headers: basliklar,
    body: JSON.stringify({ siparisNo: no, kalemler: [{ urunId: bolme.urunId, miktar: 2 }] }),
  });
  const siparis = (await olustur.json()) as { id: number };
  await fetch(`${API}/api/siparisler/${siparis.id}/baslat`, { method: "POST", headers: basliklar });

  const sahne: Sahne = { adet: 5 };
  await kamerayiTaklitEt(page, bolme.urunId!, sahne);
  await girisYap(page);
  await page.goto(`/siparis/${no}`);

  const durum = page.getByTestId("toplama-durumu");
  await expect(page.getByTestId("toplama-istegi")).toContainText("2 adet Somun M6 alınız");
  await expect(durum).toContainText("Alınan: 0 / 2", { timeout: 15_000 });

  // Üç somun eksildi: istenenden fazla, onaylanmaz.
  sahne.adet = 2;
  await expect(durum).toContainText("Fazla aldınız", { timeout: 15_000 });
  await expect(page.getByTestId("siparis-onaylandi")).toHaveCount(0);

  // Bir tanesi geri kondu: tam 2 eksik.
  sahne.adet = 3;
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "Alindi");
});

test("oturum yoksa giriş ekranı atlanır, yönetici olarak açılır", async ({ page }) => {
  await page.goto("/siparisler");
  await expect(page.getByTestId("rol-rozeti")).toHaveText("Yönetici", { timeout: 15_000 });
});

test("aynı cihazdan civata ve somun birlikte alınınca sıradaki kalem de kendiliğinden onaylanır", async ({ page }) => {
  const token = await tokenAl();
  await kutulariCevrimiciBekle(token);
  const civata = await bolmeBul(token, "CIV-M6");
  const somun = await bolmeBul(token, "SOM-M6");
  await stokAyarla(token, civata.id, 100);
  await stokAyarla(token, somun.id, 100);

  const basliklar = { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
  const no = benzersizNo("KAM");
  const olustur = await fetch(`${API}/api/siparisler`, {
    method: "POST", headers: basliklar,
    body: JSON.stringify({ siparisNo: no, kalemler: [{ urunId: civata.urunId, miktar: 1 }, { urunId: somun.urunId, miktar: 3 }] }),
  });
  const siparis = (await olustur.json()) as { id: number };
  await fetch(`${API}/api/siparisler/${siparis.id}/baslat`, { method: "POST", headers: basliklar });

  // İki ürün aynı cihazda: ilk kalemin ışığı yanar, ikincisi sırada bekler.
  const adet: Record<number, number> = { [civata.urunId!]: 3, [somun.urunId!]: 4 };
  const json = (govde: unknown) => ({ contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify(govde) });
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    if (yol === "/saglik") return route.fulfill(json({ durum: "hazir", kaynak: "sim", sanal: true, kareVar: true, profilSayisi: 2 }));
    if (yol === "/sahne") return route.fulfill(json({
      urunler: Object.entries(adet).filter(([, n]) => n > 0).map(([id, n]) => ({ urunId: Number(id), urunAdi: "Ürün", adet: n })),
      bilinmeyen: 0, nesneSayisi: Object.values(adet).reduce((t, n) => t + n, 0), kararli: true,
    }));
    return route.abort();
  });
  await girisYap(page);
  await page.goto(`/siparis/${no}`);
  await expect(page.getByTestId("cift-teyit-satiri")).toHaveCount(2);
  await page.waitForTimeout(5000);   // başlangıç sayımı otursun

  // Operatör ikisini birden alır.
  adet[civata.urunId!] = 2;
  adet[somun.urunId!] = 1;
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("kalem-karti")).toHaveCount(2);
  for (const kart of await page.getByTestId("kalem-karti").all()) await expect(kart).toHaveAttribute("data-durum", "Alindi");
});
