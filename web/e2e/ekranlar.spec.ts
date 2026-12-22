import { test, expect } from "@playwright/test";
import { API, SIM_YOK, girisYap, girisYapArayuzden, kutulariCevrimiciBekle, simTanimaHazirMi, tokenAl } from "./yardimcilar";

test.describe("Ekranlar", () => {
  test.beforeAll(async () => {
    await kutulariCevrimiciBekle(await tokenAl());
  });

  test("canlı pano kutuları ve sayaçları gösterir", async ({ page }) => {
    await girisYap(page);
    await expect(page.getByTestId("pano-kpi")).toHaveCount(4);
    // count() beklemez; kutular API'den asenkron geldiği için otomatik bekleyen iddia kullanılır.
    await expect(page.getByTestId("kutu-karti").first()).toBeVisible();
    await expect(page.getByTestId("kutu-karti")).not.toHaveCount(0);
  });

  test("operatör ekranı kenar çubuğu olmadan açılır", async ({ page }) => {
    await girisYap(page);
    await page.goto("/operator");
    await expect(page.locator("aside")).toHaveCount(0);
    await expect(page.locator("header")).toContainText("Toplama Ekranı");
  });

  test("raporlar sayfası özet ve tablo döndürür", async ({ page }) => {
    await girisYap(page);
    await page.goto("/raporlar");
    await expect(page.getByTestId("rapor-kpi")).toHaveCount(4);
    await expect(page.locator("text=Kutu performansı")).toBeVisible();
  });

  const ADMIN_YOLLARI = ["/personeller", "/raporlar", "/urunler", "/kutular", "/hareketler", "/cihaz-olaylari", "/siparis/ice-aktar", "/kamera", "/tarti", "/donanim"];
  const BOLUM_GIRISLERI = ["/siparisler", "/ogretim"];
  /** Sade menüde yöneticinin sekmelerden ulaştığı yönetim sayfaları (diğerleri yalnızca adresle açılır). */
  const MENUDEKI_ADMIN_YOLLARI = ["/kamera", "/donanim"];

  test("yan menü iki ana bölümden oluşur", async ({ page }) => {
    await girisYap(page, "operator", "operator123");
    await page.goto("/siparisler");

    const bolumler = page.getByTestId("ana-bolum");
    await expect(bolumler).toHaveCount(2);
    await expect(bolumler).toHaveText([/Siparişler/, /Kamera & Stok/]);
    // İçinde bulunulan bölüm işaretlenir ve başlığı sayfa üstünde görünür.
    await expect(page.locator('[data-test="ana-bolum"][data-aktif="true"]')).toContainText("Siparişler");
    await expect(page.getByTestId("bolum-basligi")).toHaveText("Siparişler");

    await page.goto("/ogretim");
    await expect(page.locator('[data-test="ana-bolum"][data-aktif="true"]')).toContainText("Kamera & Stok");
  });

  test("operatör rolü yönetim sayfalarını menüde ve sekmelerde göremez", async ({ page }) => {
    await girisYap(page, "operator", "operator123");

    const kenar = page.locator("aside");
    await expect(kenar.getByTestId("rol-rozeti")).toHaveText("Operatör");

    for (const giris of BOLUM_GIRISLERI) {
      await page.goto(giris);
      for (const yol of ADMIN_YOLLARI) {
        // Yalnızca menü ve sekmeler: sayfa içindeki bağlantılar menü değildir, yetki zaten sayfada denetlenir.
        await expect(page.locator(`aside a[href="${yol}"], [data-test="alt-menu"] a[href="${yol}"]`)).toHaveCount(0);
      }
    }

    // Operatör kendi işine ait sayfaları sekmelerde görür.
    await page.goto("/siparisler");
    await expect(page.getByTestId("alt-menu")).toContainText("Siparişler");
    await expect(page.getByTestId("alt-menu")).toContainText("Yeni Sipariş");

    // Adresi elle yazsa da yönetim sayfası açılmaz, panoya döner.
    for (const yol of ["/personeller", "/raporlar", "/kutular", "/kamera", "/tarti"]) {
      await page.goto(yol);
      await expect(page).toHaveURL(/\/$/);
    }

    await page.goto("/stok");
    await expect(page.locator('button:has-text("Sayım")')).toHaveCount(0);
  });

  test("yönetici tüm yönetim sayfalarına bölüm sekmelerinden ulaşır", async ({ page }) => {
    await girisYap(page);

    await expect(page.locator("aside").getByTestId("rol-rozeti")).toHaveText("Yönetici");

    const bulunan = new Set<string>();
    for (const giris of BOLUM_GIRISLERI) {
      await page.goto(giris);
      await expect(page.getByTestId("alt-menu")).toBeVisible();
      for (const href of await page.getByTestId("alt-sayfa").evaluateAll((els) => els.map((e) => e.getAttribute("href") ?? ""))) {
        bulunan.add(href);
      }
    }
    for (const yol of MENUDEKI_ADMIN_YOLLARI) expect(bulunan, `${yol} sekmelerde yok`).toContain(yol);
  });

  test("kamera ve tanıma sayfası görüntü servisi açıkken önizleme, kapalıyken uyarı gösterir", async ({ page }) => {
    await girisYap(page);
    await page.goto("/kamera");
    await expect(page.getByRole("heading", { name: /Kamera & Tanıma/ })).toBeVisible();
    await expect(page.getByTestId("tespit-karti")).toBeVisible();
    await expect(page.getByTestId("adet-hesabi")).toBeVisible();
    // Servis (Python) ayrı bir süreçtir: açıksa canlı görüntü, kapalıysa açıklayıcı uyarı çıkmalı.
    await expect(page.getByTestId("kamera-gorunumu").or(page.getByTestId("vision-kapali")).first()).toBeVisible();
  });

  test("ürün öğretme: çekim eklenir, ilerleme artar, son çekim geri alınır", async ({ page }) => {
    const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
    const JSON_BASLIK = { "Content-Type": "application/json" };
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");
    const token = await tokenAl();
    const urunler: { id: number; ad: string }[] = await fetch(`${API}/api/urunler`, { headers: { Authorization: `Bearer ${token}` } })
      .then((r) => r.json());
    const profiller: { urunId: number }[] = await fetch(`${VISION}/profiller`).then((r) => r.json());
    // Canlı profilleri bozmamak için henüz öğretilmemiş bir ürün kullanılır; test sonunda geri alınır.
    const urun = urunler.find((u) => !profiller.some((p) => p.urunId === u.id));
    test.skip(!urun, "Öğretilmemiş ürün yok");

    await fetch(`${VISION}/kaynak`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ tip: "sim" }) });
    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK,
      body: JSON.stringify({ nesneler: [{ tip: "civata", adet: 1 }] }) });

    await girisYap(page);
    await page.goto("/kamera");
    await page.locator(`[data-test="ogret-urun-secenek"][data-urun="${urun!.ad}"]`).click();
    await expect(page.getByTestId("ogret-ilerleme")).toContainText("0 / 5");
    await expect(page.getByTestId("ogret-hazirlik")).toContainText("hazır");

    try {
      await page.getByTestId("ogret-ekle").click();
      await expect(page.getByTestId("ogret-ilerleme")).toContainText("1 / 5");
      await expect(page.getByTestId("ogret-yonerge")).toContainText("ters çevirin");
      await page.getByTestId("ogret-geri-al").click();
      await expect(page.getByTestId("ogret-ilerleme")).toContainText("0 / 5");
      await expect(page.getByTestId("ogret-geri-al")).toBeDisabled();
    } finally {
      await fetch(`${VISION}/ogret/${urun!.id}`, { method: "DELETE" }).catch(() => undefined);
    }
  });

  test("zemin kalibrasyonu: dolu zemin reddedilir, boş zemin kalibre edilip kaldırılır", async ({ page }) => {
    const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
    const JSON_BASLIK = { "Content-Type": "application/json" };
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");
    const sahne = (nesneler: unknown[]) =>
      fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ nesneler }) });

    await fetch(`${VISION}/kaynak`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ tip: "sim" }) });
    await sahne([{ tip: "somun", adet: 2 }]);
    await girisYap(page);
    await page.goto("/kamera");
    try {
      await page.getByTestId("zemin-kalibre-et").click();
      await expect(page.getByText(/Zemin boş değil/)).toBeVisible();
      await expect(page.getByTestId("zemin-kalibrasyon-sil")).toHaveCount(0);

      await sahne([]);
      await page.getByTestId("zemin-kalibre-et").click();
      await expect(page.getByTestId("zemin-kalibrasyon-sil")).toBeVisible();
      await page.getByTestId("zemin-kalibrasyon-sil").click();
      await expect(page.getByTestId("zemin-kalibrasyon-sil")).toHaveCount(0);
    } finally {
      await fetch(`${VISION}/kalibrasyon/zemin`, { method: "DELETE" }).catch(() => undefined);
    }
  });

  test("tartı sayfası gramı ürünün birim ağırlığına bölüp adedi bulur", async ({ page }) => {
    // 300 g ÷ 30 g (somun, tartı kartının birim ağırlığı) = 10 adet.
    await girisYap(page);
    await page.goto("/tarti");
    await expect(page.getByRole("heading", { name: /Tartı & Sayım/ })).toBeVisible();

    await page.getByTestId("tarti-urun-sec").selectOption({ label: "Somun M6 (30 g)" });
    await page.getByTestId("tarti-elle").fill("300");

    await expect(page.getByTestId("tarti-net")).toContainText("300");
    await expect(page.getByTestId("tarti-adet")).toHaveText("10");
    await expect(page.getByTestId("tarti-azalt")).toContainText("−10");

    // Tam sayıda parçaya denk gelmeyen gram (315 g ÷ 30 g = 10,5) şüpheli ölçüm uyarısı verir.
    await expect(page.getByTestId("tarti-uyari-tam")).toHaveCount(0);
    await page.getByTestId("tarti-elle").fill("315");
    await expect(page.getByTestId("tarti-uyari-tam")).toBeVisible();
  });

  test("giriş ekranından oturum açılabilir", async ({ page }) => {
    await girisYapArayuzden(page, "operator", "operator123");

    await expect(page).toHaveURL(/\/siparisler$/);
    await expect(page.locator("aside")).toContainText("Depo Operatörü");
  });

  test("yetkisiz kullanıcı giriş sayfasına yönlendirilir", async ({ page }) => {
    // Çıkış yapılmış sekme: otomatik giriş devreye girmez.
    await page.addInitScript(() => window.sessionStorage.setItem("ptl.cikis", "1"));
    await page.goto("/alarmlar");
    await page.waitForURL("**/giris");
    await expect(page.locator('button:has-text("Giriş yap")')).toBeVisible();
  });
});

test.describe("Ürün seçici (barkod okuyucu dostu)", () => {
  test("SKU yazıp Enter ile ürün seçilir, eşleşmeyen arama uyarı verir", async ({ page }) => {
    await girisYap(page);
    await page.goto("/siparis/yeni");

    const secici = page.getByTestId("urun-secici").first();

    // Ada göre arama
    await secici.click();
    await secici.fill("somun");
    await expect(page.getByTestId("urun-sonuclari").locator("li")).toHaveCount(1);

    // Eşleşmeyen arama
    await secici.fill("zzzz-olmayan-urun");
    await expect(page.getByTestId("urun-sonuclari")).toContainText("eşleşen ürün yok");

    // Barkod okuyucu: tam SKU + Enter
    await secici.fill("CIV-M6");
    await secici.press("Enter");
    await expect(secici).toHaveValue(/CIV-M6/);
    // Seçimden sonra liste kapanır
    await expect(page.getByTestId("urun-sonuclari")).toHaveCount(0);
  });

});

test.describe("Tema", () => {
  test("tema anahtarı seçimi hatırlar ve yenilemede korur", async ({ page }) => {
    await girisYap(page);

    // Varsayılan sade açık (beyaz/gri) tema; koyu tema isteğe bağlıdır.
    await expect(page.locator('[data-test="tema-dugmesi"]')).toHaveAttribute("data-tema", "acik");
    await expect(page.locator("html")).toHaveAttribute("data-tema", "acik");

    await page.click('[data-test="tema-dugmesi"]');
    await expect(page.locator("html")).toHaveAttribute("data-tema", "koyu");

    // Yenilemede korunmalı; ayrıca yanlış tema yanıp sönmemeli (tema <head>'de uygulanır).
    await page.reload({ waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("data-tema", "koyu");

    await page.click('[data-test="tema-dugmesi"]');
    await expect(page.locator("html")).toHaveAttribute("data-tema", "acik");
  });
});

test.describe("ürün doğrulama: tanınca dondur ve onay iste", () => {
  const VISION = process.env.PTL_VISION ?? "http://localhost:5100";

  test("ürün tanınınca görüntü donar, red canlıya döndürür, onay sonraki adıma geçirir", async ({ page }) => {
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");
    test.skip(!(await simTanimaHazirMi()), SIM_YOK);

    await girisYap(page);
    await page.goto("/kamera");
    // Sanal sahne: tek somun
    await fetch(`${VISION}/kaynak`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ tip: "sim" }) });
    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nesneler: [{ tip: "somun", adet: 1 }] }) });

    const profiller: { urunId: number; ad: string }[] = await fetch(`${VISION}/profiller`).then((r) => r.json());
    const somun = profiller.find((p) => /somun/i.test(p.ad));
    test.skip(!somun, "Somun profili öğretilmemiş");

    await page.reload();
    await page.getByTestId("dogrula-urun").selectOption(String(somun!.urunId));

    // 1) tanınınca: görüntü donar, onay istenir
    await expect(page.getByTestId("onay-istegi")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId("onay-istegi")).toContainText(/somun/i);
    await expect(page.getByTestId("donmus-kare")).toBeVisible();

    // 2) onaylanmazsa: kamera canlıya döner, ürün hâlâ görünüyorsa kısa soğumadan sonra yeniden sorar
    await page.getByTestId("reddet").click();
    await expect(page.getByTestId("donmus-kare")).toBeHidden();
    await expect(page.getByTestId("onay-istegi")).toBeHidden();
    await expect(page.getByTestId("onay-istegi")).toBeVisible({ timeout: 15_000 });

    // 3) onaylanırsa: sonraki adıma geçilir
    await page.getByTestId("onayla").click();
    await expect(page.getByTestId("onaylandi")).toBeVisible();
    await expect(page.getByTestId("onaylandi")).toContainText(/somun/i);

    // yeni ürün: sıfırlanır
    await page.getByTestId("yeni-urun").click();
    await expect(page.getByTestId("onaylandi")).toBeHidden();
    await expect(page.getByTestId("donmus-kare")).toBeHidden();

    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ nesneler: [] }) });
  });
});

test.describe("fotoğraf çek", () => {
  const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
  const JSON_BASLIK = { "Content-Type": "application/json" };

  test("fotoğraf çekilir, görüntü donar ve karedeki ürünler adetleriyle listelenir", async ({ page }) => {
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");
    test.skip(!(await simTanimaHazirMi()), SIM_YOK);
    const profiller: { urunId: number; ad: string }[] = await fetch(`${VISION}/profiller`).then((r) => r.json());
    const somun = profiller.find((p) => /somun/i.test(p.ad));
    const civata = profiller.find((p) => /c[iı]vata/i.test(p.ad));
    test.skip(!somun || !civata, "Somun ve Civata profilleri öğretilmemiş");

    await fetch(`${VISION}/kaynak`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ tip: "sim" }) });
    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK,
      body: JSON.stringify({ nesneler: [{ tip: "somun", adet: 2 }, { tip: "civata", adet: 3 }] }) });

    await girisYap(page);
    await page.goto("/kamera");
    await page.getByTestId("fotograf-cek").click();

    await expect(page.getByTestId("fotograf-karesi")).toBeVisible();
    await expect(page.getByTestId("fotograf-sonucu")).toBeVisible();
    await expect(page.locator(`[data-test="fotograf-urun"][data-urun="${somun!.ad}"]`)).toContainText("2 adet");
    await expect(page.locator(`[data-test="fotograf-urun"][data-urun="${civata!.ad}"]`)).toContainText("3 adet");

    // Canlıya dön: dondurulmuş fotoğraf kalkar
    await page.getByTestId("fotograf-kapat").click();
    await expect(page.getByTestId("fotograf-karesi")).toBeHidden();
    await expect(page.getByTestId("fotograf-cek")).toBeVisible();

    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ nesneler: [] }) });
  });
});

test.describe("fotoğraf kaydı: kullanıcı ürün ve adedi doğrular", () => {
  const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
  const JSON_BASLIK = { "Content-Type": "application/json" };

  async function hazirla(page: import("@playwright/test").Page, nesneler: { tip: string; adet: number }[], ad: RegExp) {
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");
    test.skip(!(await simTanimaHazirMi()), SIM_YOK);
    const profiller: { urunId: number; ad: string }[] = await fetch(`${VISION}/profiller`).then((r) => r.json());
    const urun = profiller.find((p) => ad.test(p.ad));
    test.skip(!urun, "Ürün profili öğretilmemiş (bash tools/kamera-demo.sh)");

    await fetch(`${VISION}/kaynak`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ tip: "sim" }) });
    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ nesneler }) });
    await girisYap(page);
    await page.goto("/kamera");
    await page.getByTestId("fotograf-cek").click();
    await expect(page.getByTestId("fotograf-sonucu")).toBeVisible();
    return urun!;
  }

  test("2 civata görünüyorsa kaydet → doğru mu? → evet: 2 civata kaydedilir", async ({ page }) => {
    const civata = await hazirla(page, [{ tip: "civata", adet: 2 }], /civata/i);

    await page.getByTestId("fotograf-kaydet").click();
    await expect(page.getByTestId("kayit-onayi")).toBeVisible();
    await expect(page.getByTestId("kayit-onay-ozet")).toHaveText(`2 adet ${civata.ad}`);
    await expect(page.getByTestId("kayit-onayi")).toContainText("Ürün ve adet doğru mu?");

    // Onaylanmadan kayıt oluşmadı
    await expect(page.getByTestId("kayit-tamam")).toHaveCount(0);

    await page.getByTestId("kayit-dogru").click();
    await expect(page.getByTestId("kayit-tamam")).toContainText(`2 adet ${civata.ad} görüntülendi ve kaydedildi`);
    await expect(page.getByTestId("son-kayitlar")).toContainText(`2 × ${civata.ad}`);

    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ nesneler: [] }) });
  });

  test("adet yanlışsa 'hayır, düzelt' ile kullanıcının girdiği adet kaydedilir", async ({ page }) => {
    const somun = await hazirla(page, [{ tip: "somun", adet: 3 }], /somun/i);

    await page.getByTestId("fotograf-kaydet").click();
    await page.getByTestId("kayit-duzelt").click();
    await page.locator(`[data-test="kayit-adet"][data-urun="${somun.ad}"]`).fill("2");
    await page.getByTestId("kayit-duzeltilmis-kaydet").click();

    await expect(page.getByTestId("kayit-tamam")).toContainText(`2 adet ${somun.ad}`);
    await expect(page.getByTestId("son-kayitlar")).toContainText("düzeltildi");

    await fetch(`${VISION}/sim/sahne`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ nesneler: [] }) });
  });
});

test.describe("sayım alanları", () => {
  const VISION = process.env.PTL_VISION ?? "http://localhost:5100";
  const JSON_BASLIK = { "Content-Type": "application/json" };

  test("görüntü üzerinde kabın içi çizilir, kaydedilir ve servis yalnızca o alanı sayar", async ({ page }) => {
    const saglik = await fetch(`${VISION}/saglik`).then((r) => r.json()).catch(() => null);
    test.skip(!saglik, "Görüntü servisi kapalı");

    // Alanlar kaynağa özeldir: sanal sahnede denenir, gerçek kameranın alanlarına dokunulmaz.
    await fetch(`${VISION}/kaynak`, { method: "POST", headers: JSON_BASLIK, body: JSON.stringify({ tip: "sim" }) });
    await fetch(`${VISION}/alanlar`, { method: "PUT", headers: JSON_BASLIK, body: JSON.stringify({ alanlar: [] }) });

    try {
      await girisYap(page);
      await page.goto("/kamera");
      await page.getByTestId("sayim-alani-duzenle").click();

      const katman = page.getByTestId("sayim-alani-katmani");
      const k = (await katman.boundingBox())!;
      await page.mouse.move(k.x + k.width * 0.1, k.y + k.height * 0.2);
      await page.mouse.down();
      await page.mouse.move(k.x + k.width * 0.45, k.y + k.height * 0.8, { steps: 5 });
      await page.mouse.up();

      await expect(page.getByTestId("sayim-alani")).toHaveCount(1);
      await page.getByLabel("Alan 1 adı").fill("Sol kap");
      await page.getByTestId("sayim-alani-kaydet").click();

      await expect(page.getByTestId("sayim-alanlari")).toContainText("Yalnızca Sol kap içindeki parçalar sayılır");
      const kayitli = await fetch(`${VISION}/alanlar`).then((r) => r.json());
      expect(kayitli.alanlar).toHaveLength(1);
      expect(kayitli.alanlar[0].ad).toBe("Sol kap");
      expect(kayitli.alanlar[0].x).toBeCloseTo(0.1, 1);
      expect(kayitli.alanlar[0].g).toBeCloseTo(0.35, 1);
      expect((await fetch(`${VISION}/saglik`).then((r) => r.json())).sayimAlanlari).toBe(1);
    } finally {
      await fetch(`${VISION}/alanlar`, { method: "PUT", headers: JSON_BASLIK, body: JSON.stringify({ alanlar: [] }) });
    }
  });
});
