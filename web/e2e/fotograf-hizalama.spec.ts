import { expect, test } from "@playwright/test";
import { girisYap } from "./yardimcilar";

/** Telefon kamerası (1280×720): fotoğraf çekilince görüntü yerinde kalmalı, kutular nesnenin üstüne oturmalı. */
test("geniş kamerada fotoğraf çekilince görüntü zıplamaz ve kutular nesneye oturur", async ({ page }) => {
  const KUTU = [640, 360, 128, 72];
  const resim = `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="#ccc"/></svg>`;
  const foto = {
    fotografId: "f1", kaynak: "kamera:1", genislik: 1280, yukseklik: 720, bilinmeyen: 0, nesneSayisi: 1,
    goruntu: `data:image/svg+xml;base64,${Buffer.from(resim).toString("base64")}`,
    tespitler: [{ urunId: 7, urunAdi: "Somun M6", guven: 0.9, kutu: KUTU, alan: 5000, durum: "tanindi", uyarilar: [] }],
    urunler: [{ urunId: 7, urunAdi: "Somun M6", adet: 1 }],
  };
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    const basliklar = { "Access-Control-Allow-Origin": "*" };
    if (yol === "/onizleme") return route.fulfill({ contentType: "image/svg+xml", headers: basliklar, body: resim });
    const govde = yol === "/saglik" ? { durum: "hazir", kaynak: "kamera:1", sanal: false, kareVar: true, kameraHazir: true, profilSayisi: 1 }
      : yol === "/tani" ? { kaynak: "kamera:1", tespitler: [], baskin: null }
      : yol === "/fotograf" ? foto : null;
    return govde ? route.fulfill({ contentType: "application/json", headers: basliklar, body: JSON.stringify(govde) }) : route.abort();
  });

  await girisYap(page);
  await page.goto("/kamera");
  const cerceve = page.getByTestId("goruntu-cercevesi");
  await expect.poll(async () => { const k = await cerceve.boundingBox(); return k!.width / k!.height; }).toBeCloseTo(16 / 9, 1);
  const sayfadakiYeri = () => cerceve.evaluate((e) => e.getBoundingClientRect().top + window.scrollY);
  const once = await sayfadakiYeri();

  await page.getByTestId("fotograf-ogret").click();
  await expect(page.getByTestId("fotograftan-ogret")).toBeVisible();
  expect(Math.abs(await sayfadakiYeri() - once)).toBeLessThan(2);

  const c = (await cerceve.boundingBox())!;
  const k = (await page.getByTestId("fotograf-karesi").getByText("#1 Somun M6").locator("..").boundingBox())!;
  expect((k.x - c.x) / c.width).toBeCloseTo(0.5, 1);
  expect((k.y - c.y) / c.height).toBeCloseTo(0.5, 1);
  expect(k.width / c.width).toBeCloseTo(0.1, 1);
  expect(k.height / c.height).toBeCloseTo(0.1, 1);
});
