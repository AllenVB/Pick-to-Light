import { expect, test } from "@playwright/test";
import { API, bolmeBul, girisYap, stokAyarla, tokenAl } from "./yardimcilar";

/**
 * Tartı kartı esas kaynaktır: kartın bildirdiği adet sistemdekinden farklıysa Donanım sayfası farkı
 * gösterir ve onaylanınca bölme stoğu karttaki değere çekilir. Kart taklit edilir; stok gerçek API'dedir.
 */
test("karttaki adet sistemden farklıysa onayla bölme stoğuna yazılır", async ({ page }) => {
  const token = await tokenAl();
  const somun = await bolmeBul(token, "SOM-M6");
  const civata = await bolmeBul(token, "CIV-M6");
  await stokAyarla(token, somun.id, 100);
  await stokAyarla(token, civata.id, 5);

  const json = (govde: unknown) => ({ contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: JSON.stringify(govde) });
  await page.route(/localhost:5100\//, async (route) => {
    const yol = new URL(route.request().url()).pathname;
    if (yol === "/saglik") return route.fulfill(json({ durum: "hazir", kaynak: "sim", sanal: true, kareVar: true, profilSayisi: 0 }));
    if (yol !== "/donanim") return route.abort();
    return route.fulfill(json({
      kutuphaneVar: true, bagli: true, port: "COM5", baglantiHatasi: null, portlar: [], simulasyon: false,
      somun: 6, civata: 5, gram: 385, gecerli: true, sonVeriSn: 0.3, mesaj: null, protokol: "json",
      kart: {
        durum: "ready", secili: "somun", kararli: true, fark: 0, bekleyenAdet: null, mod: "manual", seq: 1, taze: true,
        stok: [
          { id: "somun", ad: "M6 Somun", adet: 6, birimG: 30 },
          { id: "civata", ad: "M8 Civata", adet: 5, birimG: 41 },
        ],
      },
      islemler: [], sonIslemNo: 0,
    }));
  });

  try {
    await girisYap(page);
    await page.goto("/donanim");
    const panel = page.getByTestId("kartla-esitle");
    await expect(panel.getByTestId("kart-satiri")).toHaveCount(2);
    await expect(panel.getByTestId("kart-satiri").first()).toContainText("6 / 100");
    // Bu kartta dara kurulum işidir: arayüzden gönderilmez.
    await expect(page.getByRole("button", { name: /Dara al/ })).toHaveCount(0);

    page.once("dialog", (d) => d.accept());
    await panel.getByTestId("kartla-esitle-dugme").click();
    await expect(panel).toContainText("Sistem kartla aynı", { timeout: 10_000 });

    const kutular = (await (await fetch(`${API}/api/kutular`, { headers: { Authorization: `Bearer ${token}` } })).json()) as
      { bolmeler?: { id: number; adet: number }[] }[];
    expect(kutular.flatMap((k) => k.bolmeler ?? []).find((b) => b.id === somun.id)?.adet).toBe(6);
  } finally {
    await stokAyarla(token, somun.id, 100);
    await stokAyarla(token, civata.id, 100);
  }
});
