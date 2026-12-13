import { expect, test } from "@playwright/test";
import { girisYap } from "./yardimcilar";

/** Öğretim galerisi: görüntü servisi taklit edilir, gerçek profillere dokunulmaz. */
test("yanlış çekim onayla silinir ve listeden kalkar", async ({ page }) => {
  let cekimler = [{ id: "abc", zaman: 1_800_000_000, ornekSayisi: 5, goruntuVar: false }];
  const silinen: string[] = [];
  await page.route(/localhost:5100\//, async (route) => {
    const istek = route.request();
    const yol = new URL(istek.url()).pathname;
    const json = (govde: unknown) => route.fulfill({
      contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "*", "Access-Control-Allow-Headers": "*" },
      body: JSON.stringify(govde),
    });
    if (istek.method() === "OPTIONS") return json({});
    if (istek.method() === "DELETE") { silinen.push(yol); cekimler = []; return json({ silindi: "abc" }); }
    return json(cekimler.length ? [{ urunId: 999999, ad: "Deneme Ürünü", ornekSayisi: 5, cekimler }] : []);
  });
  page.on("dialog", (d) => void d.accept());

  await girisYap(page);
  await page.goto("/ogretim");
  await expect(page.getByTestId("ogretim-cekimi")).toHaveCount(1);
  await page.getByTestId("ogretim-cekimi").getByRole("button", { name: "Sil" }).click();

  await expect(page.getByTestId("ogretim-cekimi")).toHaveCount(0);
  expect(silinen).toEqual(["/ogretim/999999/abc"]);
});
