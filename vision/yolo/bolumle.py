"""
Sızıntısız (scene-grouped) Train / Val / Test bölümleyici.

Aynı sahnenin ardışık veya birbirine çok yakın karelerinin (dHash mesafesi <= 8)
hem eğitim hem doğrulama/test kümesine düşmesini engeller: benzer kareler aynı
kümede (grup) toplanır ve grup bazında %70 train / %15 val / %15 test olarak dağıtılır.

Kullanım (vision klasöründe):
    python yolo/bolumle.py --kaynak yolo/dataset_gercek --cikti yolo/dataset_bolunmus
"""
from __future__ import annotations

import argparse
import random
import shutil
from pathlib import Path

import cv2
import numpy as np


def _dhash(yol: Path) -> int:
    """64-bit fark özeti (dHash): benzer kamera karelerini hızla gruplamak için."""
    gri = cv2.imread(str(yol), cv2.IMREAD_GRAYSCALE)
    if gri is None:
        return 0
    kucuk = cv2.resize(gri, (9, 8), interpolation=cv2.INTER_AREA)
    fark = kucuk[:, 1:] > kucuk[:, :-1]
    h = 0
    for b in fark.flatten():
        h = (h << 1) | int(b)
    return h


def _hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def bolumle(
    kaynak: Path,
    cikti: Path,
    *,
    train_oran: float = 0.70,
    val_oran: float = 0.15,
    benzerlik_esigi: int = 8,
    tohum: int = 42,
) -> dict[str, int]:
    """
    `kaynak` içindeki tüm etiketli görüntüleri (images/*) benzerlik gruplarına ayırır ve
    sızıntısız olarak `cikti` altında train / val / test klasörlerine kopyalar.
    """
    onay_dosyasi = kaynak / "onaylar.json"
    onaylar: dict[str, bool] | None = None
    if onay_dosyasi.is_file():
        import json as _json
        try:
            ham_onay = _json.loads(onay_dosyasi.read_text(encoding="utf-8"))
            if isinstance(ham_onay, dict):
                onaylar = {str(k): bool(v) for k, v in ham_onay.items()}
        except ValueError:
            onaylar = None

    pozitif_ciftler: list[tuple[Path, Path | None]] = []
    negatif_ciftler: list[tuple[Path, Path | None]] = []
    for bolum in ("train", "val", "test", "havuz"):
        img_d = kaynak / "images" / bolum
        lbl_d = kaynak / "labels" / bolum
        if not img_d.is_dir():
            continue
        for img in sorted(list(img_d.glob("*.jpg")) + list(img_d.glob("*.png"))):
            # Onay dosyası varsa YALNIZCA kullanıcı tarafından doğrulanmış ("onayli": True) görüntüler
            # eğitime alınır; doğrulanmamış yapay zekâ taslakları dışarıda bırakılır.
            if onaylar is not None and not onaylar.get(f"{bolum}/{img.name}", False):
                continue
            lbl = lbl_d / f"{img.stem}.txt"
            if lbl.is_file():
                dolu = bool(lbl.read_text(encoding="utf-8").strip())
                if dolu:
                    pozitif_ciftler.append((img, lbl))
                elif onaylar is not None:
                    # 0 poligonlu, kullanıcı tarafından onaylanmış negatif (boş tabak/kap/gölge) örneği!
                    negatif_ciftler.append((img, lbl))
            elif onaylar is not None:
                # Onaylı 0-poligonlu negatif görüntüde .txt henüz oluşmamışsa boş .txt ile dahil edilir.
                negatif_ciftler.append((img, None))

    ciftler = pozitif_ciftler + negatif_ciftler
    if not ciftler:
        mesaj = (
            "Onaylı etiketli görüntü bulunamadı. Önce otomatik taslakları kontrol edip 'Onayla & Kaydet' ile doğrulayın."
            if onaylar is not None else f"Etiketli görüntü bulunamadı: {kaynak}"
        )
        raise FileNotFoundError(mesaj)

    def _grupla(liste: list[tuple[Path, Path | None]]) -> list[list[tuple[Path, Path | None]]]:
        gr: list[tuple[int, list[tuple[Path, Path | None]]]] = []
        for img, lbl in liste:
            h = _dhash(img)
            eklendi = False
            for gh, uyeler in gr:
                if _hamming(h, gh) <= benzerlik_esigi:
                    uyeler.append((img, lbl))
                    eklendi = True
                    break
            if not eklendi:
                gr.append((h, [(img, lbl)]))
        return [u for _, u in gr]

    rng = random.Random(tohum)
    poz_gruplar = _grupla(pozitif_ciftler)
    neg_gruplar = _grupla(negatif_ciftler)
    rng.shuffle(poz_gruplar)
    rng.shuffle(neg_gruplar)

    # Eski bölünmüş dosyaları temizle (kaynak klasörüne asla dokunmaz).
    for bolum in ("train", "val", "test"):
        for alt in ("images", "labels"):
            d = cikti / alt / bolum
            if d.is_dir():
                for eski in d.iterdir():
                    if eski.is_file():
                        eski.unlink(missing_ok=True)
            d.mkdir(parents=True, exist_ok=True)

    sayac = {
        "train": 0, "val": 0, "test": 0,
        "grupSayisi": len(poz_gruplar) + len(neg_gruplar),
        "negatifSayisi": len(negatif_ciftler),
    }

    def _dagit(grup_listesi: list[list[tuple[Path, Path | None]]]) -> None:
        toplam_g = sum(len(u) for u in grup_listesi)
        if toplam_g == 0:
            return
        hedef_tr = max(1, int(round(toplam_g * train_oran)))
        hedef_va = max(1, int(round(toplam_g * val_oran))) if toplam_g >= 3 else 0
        yerel = {"train": 0, "val": 0, "test": 0}
        for uyeler in grup_listesi:
            if yerel["train"] < hedef_tr:
                hedef = "train"
            elif yerel["val"] < hedef_va:
                hedef = "val"
            else:
                hedef = "test"
            for img, lbl in uyeler:
                shutil.copy2(img, cikti / "images" / hedef / img.name)
                hedef_lbl = cikti / "labels" / hedef / f"{img.stem}.txt"
                if lbl is not None and lbl.is_file():
                    shutil.copy2(lbl, hedef_lbl)
                else:
                    hedef_lbl.write_text("", encoding="utf-8")
                yerel[hedef] += 1
                sayac[hedef] += 1

    # Pozitif ve negatif (boş kap/tabak) grupları ayrı ayrı dağıtarak negatiflerin train'e mutlaka girmesini sağla.
    _dagit(poz_gruplar)
    _dagit(neg_gruplar)

    (cikti / "dataset.yaml").write_text(
        f"path: {cikti.resolve().as_posix()}\n"
        "train: images/train\nval: images/val\ntest: images/test\n\n"
        "names:\n  0: civata\n  1: somun\n  2: vida\n  3: rondela\n",
        encoding="utf-8",
    )
    return sayac


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--kaynak", default="yolo/dataset_gercek")
    ap.add_argument("--cikti", default="yolo/dataset_bolunmus")
    ap.add_argument("--tohum", type=int, default=42)
    arg = ap.parse_args()
    print("Sızıntısız bölümleme tamamlandı:", bolumle(Path(arg.kaynak), Path(arg.cikti), tohum=arg.tohum))
