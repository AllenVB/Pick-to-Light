import { expect, test, type Page } from "@playwright/test";
import { benzersizNo, bolmeBul, girisYap, kutulariCevrimiciBekle, stokAyarla, tokenAl, API } from "./yardimcilar";

/**
 * Çift teyitli toplama: ESP32 v3 kartının raporu ve kameranın sahne sayımı taklit edilir (donanım gerekmez);
 * sipariş, stok ve teyit gerçek API üzerinde çalışır. Kalem, tartı VE kamera aynı adedi doğrulayınca onaylanır.
 */

interface Kart { gram: number | null; kararli: boolean }
type Sahne = Record<number, { ad: string; adet: number }>;

async function tartiyiTaklitEt(page: Page, kart: Kart, sahne: Sahne) {
  let seq = 0;
  const json = (govde: unknown) => ({ contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify(govde) });
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    if (yol === "/saglik") return route.fulfill(json({ durum: "hazir", kaynak: "sim", sanal: true, kareVar: true, profilSayisi: 1 }));
    if (yol === "/sahne") {
      const urunler = Object.entries(sahne).filter(([, u]) => u.adet > 0)
        .map(([id, u]) => ({ urunId: Number(id), urunAdi: u.ad, adet: u.adet }));
      return route.fulfill(json({ urunler, bilinmeyen: 0, nesneSayisi: urunler.reduce((t, u) => t + u.adet, 0), kararli: true }));
    }
    if (yol !== "/donanim") return route.abort();
    // Gerçek karttan alınan rapor: kart "pilleri geri koy" derken de toplam ağırlığı gönderir.
    return route.fulfill(json({
      kutuphaneVar: true, bagli: true, port: "COM5", baglantiHatasi: null, portlar: [], simulasyon: false,
      somun: 4, civata: 4, gram: kart.gram, gecerli: false, sonVeriSn: 0.3, protokol: "json",
      mesaj: "Kaplar sabit. Pilleri 1. kaba, J vidalari 2. kaba geri koy.",
      kart: {
        durum: "return_extras", secili: "hook_screw", kararli: kart.kararli, fark: null, bekleyenAdet: null,
        mod: "manual", seq: ++seq, taze: true,
        stok: [
          { id: "nut", ad: "M6 Somun", adet: 4, birimG: 30 },
          { id: "bolt", ad: "M8 Civata", adet: 4, birimG: 41 },
          { id: "battery", ad: "İnce Pil", adet: 5, birimG: 11 },
          { id: "hook_screw", ad: "J Kancali Vida", adet: 9, birimG: 10 },
        ],
      },
      islemler: [], sonIslemNo: 0,
    }));
  });
}

async function siparisBaslat(istenen: { sku: string; miktar: number }[]) {
  const token = await tokenAl();
  await kutulariCevrimiciBekle(token);
  const kalemler: { urunId: number; miktar: number }[] = [];
  for (const i of istenen) {
    const bolme = await bolmeBul(token, i.sku);
    await stokAyarla(token, bolme.id, 100);
    kalemler.push({ urunId: bolme.urunId!, miktar: i.miktar });
  }
  const basliklar = { "Content-Type": "application/json", Authorization: `Bearer ${token}` };
  const no = benzersizNo("TRT");
  const olustur = await fetch(`${API}/api/siparisler`, {
    method: "POST", headers: basliklar, body: JSON.stringify({ siparisNo: no, kalemler }),
  });
  const siparis = (await olustur.json()) as { id: number };
  await fetch(`${API}/api/siparisler/${siparis.id}/baslat`, { method: "POST", headers: basliklar });
  return { no, idler: kalemler.map((k) => k.urunId) };
}

test("ağırlık 2 somun düşünce tartı, 2 eksilince kamera onaylar; ikisi tamamlanınca sipariş biter", async ({ page }) => {
  const { no, idler: [somun] } = await siparisBaslat([{ sku: "SOM-M6", miktar: 2 }]);
  const kart: Kart = { gram: 281.6, kararli: true };
  const sahne: Sahne = { [somun]: { ad: "Somun M6", adet: 4 } };
  await tartiyiTaklitEt(page, kart, sahne);
  await girisYap(page);
  await page.goto(`/siparis/${no}`);

  const durum = page.getByTestId("tarti-durumu");
  await expect(durum).toContainText("2 adet Somun M6 alın");

  // Eksik ve fazla alım onaylanmaz.
  kart.gram = 251.7;
  await expect(durum).toContainText("1 adet daha alın");
  kart.gram = 191.9;
  await expect(durum).toContainText("1 adet geri koyun");
  await expect(page.getByTestId("tarti-teyidi")).not.toContainText("✓");

  kart.gram = 221.9;
  await expect(page.getByTestId("tarti-teyidi")).toContainText("✓", { timeout: 15_000 });
  await page.waitForTimeout(2000);
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "IsikYandi");

  sahne[somun].adet = 2;
  const onay = page.getByTestId("onay-ekrani");
  await expect(onay).toBeVisible({ timeout: 15_000 });
  await expect(onay).toContainText("Sipariş onaylandı");
  await expect(onay).toContainText("2 adet Somun M6");
  const kaplama = (await onay.boundingBox())!;
  const ekran = page.viewportSize()!;
  expect(kaplama).toEqual({ x: 0, y: 0, width: ekran.width, height: ekran.height });

  await page.getByTestId("onay-kapat").click();
  await expect(onay).toHaveCount(0);
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible();
  await expect(page.getByTestId("kalem-karti")).toHaveAttribute("data-durum", "Alindi");

  // Biten siparişe sonradan bakınca tam ekran onay yeniden çıkmaz.
  await page.reload();
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible();
  await expect(onay).toHaveCount(0);
});

test("civata ve somun sırayla alınınca iki kalem de kendiliğinden onaylanır", async ({ page }) => {
  const { no, idler: [civata, somun] } = await siparisBaslat([{ sku: "CIV-M6", miktar: 1 }, { sku: "SOM-M6", miktar: 2 }]);
  const kart: Kart = { gram: 281.6, kararli: true };
  const sahne: Sahne = { [civata]: { ad: "Civata M6", adet: 4 }, [somun]: { ad: "Somun M6", adet: 4 } };
  await tartiyiTaklitEt(page, kart, sahne);
  await girisYap(page);
  await page.goto(`/siparis/${no}`);
  await expect(page.getByTestId("tarti-durumu").first()).toContainText("alın");
  await page.waitForTimeout(5000);   // kamera tabanı otursun

  kart.gram = 240.8;
  sahne[civata].adet = 3;
  await expect(page.locator('[data-test="kalem-karti"][data-durum="Alindi"]')).toHaveCount(1, { timeout: 20_000 });

  kart.gram = 181.2;
  sahne[somun].adet = 2;
  await expect(page.getByTestId("siparis-onaylandi")).toBeVisible({ timeout: 20_000 });
});
