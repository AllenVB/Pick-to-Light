using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging;
using PickToLight.Application.Abstractions;
using PickToLight.Domain.Entities;
using PickToLight.Domain.Enums;

namespace PickToLight.Infrastructure.Persistence;

/// <summary>
/// Boş veritabanı için başlangıç verisi: 2 personel ve depodaki ürünler (Civata M6, Somun M6, Pil, Kancalı Vida).
/// Entegrasyon testleri (<c>testVerisi</c>) kendi geçici veritabanlarında genel bir test seti kullanır.
/// </summary>
public static class VeriTohumlama
{
    public static async Task CalistirAsync(AppDbContext db, IParolaHasleyici hasleyici, ILogger logger,
        bool testVerisi = false, CancellationToken ct = default)
    {
        if (await db.Personeller.AnyAsync(ct))
        {
            logger.LogInformation("Tohum verisi zaten mevcut, atlanıyor.");
            return;
        }

        db.Personeller.AddRange(
            new Personel
            {
                AdSoyad = "Depo Yöneticisi",
                KullaniciAdi = "admin",
                ParolaHash = hasleyici.Hasle("admin123"),
                Rol = PersonelRolu.Admin
            },
            new Personel
            {
                AdSoyad = "Depo Operatörü",
                KullaniciAdi = "operator",
                ParolaHash = hasleyici.Hasle("operator123"),
                Rol = PersonelRolu.Operator
            });

        if (testVerisi)
            await TestSetiAsync(db, ct);
        else
            await DepoSetiAsync(db, ct);

        await db.SaveChangesAsync(ct);
        logger.LogInformation("Tohum verisi yüklendi: {Urun} ürün, {Kutu} kutu.",
            await db.Urunler.CountAsync(ct), await db.Kutular.CountAsync(ct));
    }

    /// <summary>
    /// Depodaki gerçek ürünler: Civata M6 ve Somun M6 tek cihazlı K-01 kutusunda iki bölme; Pil ve Kancalı Vida kutusuz.
    /// Yeni ürün eklendiğinde buraya da eklenir. Birim ağırlıklar tartı kartının (ESP32 v3) değerleridir; kart
    /// esas kaynaktır, değerler değişirse Donanım sayfasındaki "Kartla eşitle" ile sisteme aktarılır.
    /// </summary>
    private static async Task DepoSetiAsync(AppDbContext db, CancellationToken ct)
    {
        var civata = new Urun { Sku = "CIV-M6", Ad = "Civata M6", BirimAgirlikG = 41m, GuvenlikStogu = 10 };
        var somun = new Urun { Sku = "SOM-M6", Ad = "Somun M6", BirimAgirlikG = 30m, GuvenlikStogu = 10 };
        db.Urunler.AddRange(civata, somun,
            // Henüz kutuya yerleştirilmedi.
            new Urun { Sku = "PIL", Ad = "Pil", BirimAgirlikG = 11m, GuvenlikStogu = 10 },
            new Urun { Sku = "VID-KNC", Ad = "Kancalı Vida", BirimAgirlikG = 10m, GuvenlikStogu = 10 });
        await db.SaveChangesAsync(ct);

        var ana = YeniKutu("K-01", civata.Id, "A0:B1:C2:D3:E4:01", "C1-R1");
        db.Kutular.Add(ana);
        await db.SaveChangesAsync(ct);

        ana.MqttTopic = $"depo/kutu/{ana.Id}";
        // Bölme ana kutunun cihazını (ESP32, LED, baskül, kamera) paylaşır.
        var bolme = YeniKutu("K-01-S", somun.Id, $"{ana.CihazMac}#B1", ana.RafKonumu);
        bolme.AnaKutuId = ana.Id;
        bolme.MqttTopic = ana.MqttTopic;
        db.Kutular.Add(bolme);
        await db.SaveChangesAsync(ct);

        db.Stoklar.AddRange(new Stok { KutuId = ana.Id, Adet = 100 }, new Stok { KutuId = bolme.Id, Adet = 100 });
    }

    /// <summary>
    /// Yalnızca entegrasyon testlerinin geçici veritabanları için: sarı/kırmızı ışık, kilit ve
    /// paketleme senaryolarını farklı ağırlık ve stok seviyeleriyle sınayan genel bir set.
    /// </summary>
    private static async Task TestSetiAsync(AppDbContext db, CancellationToken ct)
    {
        var urunler = new List<Urun>
        {
            new() { Sku = "KBL-2M",   Ad = "Kablo 2 m",        BirimAgirlikG = 48.5m,  GuvenlikStogu = 5 },
            new() { Sku = "ADP-5V",   Ad = "Adaptör 5 V 2 A",  BirimAgirlikG = 120m,   GuvenlikStogu = 4 },
            new() { Sku = "SNS-IR",   Ad = "IR Sensör TCRT5000", BirimAgirlikG = 6.2m, GuvenlikStogu = 6 },
            new() { Sku = "ESP-32",   Ad = "ESP32 DevKit",     BirimAgirlikG = 28m,    GuvenlikStogu = 3 },
            new() { Sku = "LED-RGB",  Ad = "WS2812B RGB LED",  BirimAgirlikG = 1.1m,   GuvenlikStogu = 10 }
        };

        db.Urunler.AddRange(urunler);
        await db.SaveChangesAsync(ct);

        var kutular = new List<(string Kod, int UrunSira, string Raf, int Adet)>
        {
            ("K-01", 0, "A1-R1", 25),
            ("K-02", 1, "A1-R2", 6),   // sarı ışık senaryosu için kritik seviyeye yakın
            ("K-03", 2, "A2-R1", 2),   // kırmızı senaryo için düşük
            ("K-04", 3, "A2-R2", 14),
            ("K-05", 4, "B1-R1", 60)
        };

        var sira = 1;
        foreach (var (kod, urunSira, raf, adet) in kutular)
        {
            var kutu = YeniKutu(kod, urunler[urunSira].Id, $"A0:B1:C2:D3:E4:{sira:X2}", raf);
            db.Kutular.Add(kutu);
            await db.SaveChangesAsync(ct);

            kutu.MqttTopic = $"depo/kutu/{kutu.Id}";
            db.Stoklar.Add(new Stok { KutuId = kutu.Id, Adet = adet });
            sira++;
        }
    }

    private static Kutu YeniKutu(string kod, long urunId, string mac, string? raf) => new()
    {
        Kod = kod,
        UrunId = urunId,
        CihazMac = mac,
        MqttTopic = string.Empty, // kimlik oluştuktan sonra depo/kutu/{id} olarak atanır
        RafKonumu = raf,
        BaglantiDurumu = BaglantiDurumu.Offline
    };
}
