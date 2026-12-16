"""
YOLO Instance Segmentation için SENTETİK veri seti üreticisi (polygon etiket formatı).

Kullanım (vision klasöründe):
    python yolo/veri_uret.py --cikti yolo/dataset_sentetik --train 120 --val 30 --test 30

ÖNEMLİ: Üretilen görüntüler tamamen SENTETİKTİR. Gerçek kamera doğruluğu için
`yolo/README.md` içinde açıklanan gerçek metal parça fotoğrafları çekilip
etiketlenmelidir.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sentetik

SINIF_ID = {"civata": 0, "buyuk_civata": 0, "somun": 1, "gri_somun": 1, "vida": 2, "rondela": 3}
TURLER = ["civata", "somun", "gri_somun", "vida", "rondela"]


def _maske_poligonlari(maske: np.ndarray) -> list[np.ndarray]:
    yuk, gen = maske.shape[:2]
    konturlar, _ = cv2.findContours(maske.astype(np.uint8) * 255, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    sonuc = []
    for k in konturlar:
        if cv2.contourArea(k) < 40:
            continue
        eps = 0.01 * cv2.arcLength(k, True)
        yak = cv2.approxPolyDP(k, eps, True).reshape(-1, 2)
        if len(yak) < 3:
            continue
        norm = np.column_stack([yak[:, 0] / float(gen), yak[:, 1] / float(yuk)])
        sonuc.append(np.clip(norm, 0.0, 1.0))
    return sonuc


def _rastgele_sahne(rng: np.random.Generator, tohum: int) -> sentetik.SentetikSahne:
    mod = int(rng.integers(0, 4))
    parcalar: list[sentetik.Parca] = []
    if mod == 0:
        # Ayrı duran 1-4 parça
        for _ in range(int(rng.integers(1, 5))):
            parcalar.append(sentetik.Parca(
                str(rng.choice(TURLER)), float(rng.uniform(90, 550)),
                float(rng.uniform(90, 390)), float(rng.uniform(0, 360)),
            ))
    elif mod == 1:
        # Civata + somun üst üste / temas
        cx, cy = float(rng.uniform(180, 460)), float(rng.uniform(150, 330))
        parcalar.append(sentetik.Parca("civata", cx, cy, float(rng.uniform(0, 360))))
        somun_tip = "gri_somun" if rng.random() < 0.5 else "somun"
        parcalar.append(sentetik.Parca(somun_tip, cx + float(rng.uniform(-35, 35)), cy + float(rng.uniform(-25, 25)), float(rng.uniform(0, 360))))
    elif mod == 2:
        # Çapraz iki civata veya temas eden 2-3 somun
        cx, cy = float(rng.uniform(200, 440)), float(rng.uniform(160, 320))
        if rng.random() < 0.5:
            parcalar.append(sentetik.Parca("civata", cx, cy - 20, 45.0))
            parcalar.append(sentetik.Parca("civata", cx, cy + 20, -45.0))
        else:
            somun_tip = "gri_somun" if rng.random() < 0.5 else "somun"
            for i in range(int(rng.integers(2, 4))):
                parcalar.append(sentetik.Parca(somun_tip, cx + i * 36, cy + (i % 2) * 18, float(rng.uniform(0, 60))))
    else:
        # Vida + rondela üst üste
        cx, cy = float(rng.uniform(180, 460)), float(rng.uniform(150, 330))
        p1 = sentetik.Parca("vida", cx, cy, float(rng.uniform(0, 360)))
        p2 = sentetik.Parca("rondela", cx + float(rng.uniform(-18, 18)), cy + float(rng.uniform(-12, 12)), 0.0)
        parcalar = [p1, p2] if rng.random() < 0.5 else [p2, p1]

    sahne = sentetik.sahne_olustur(
        parcalar, tohum=tohum, metal=bool(rng.random() < 0.5), golge=bool(rng.random() < 0.4),
    )
    kare = sahne.kare
    if rng.random() < 0.25:
        kare = sentetik.dusuk_isik(kare, katsayi=float(rng.uniform(0.5, 0.8)), tohum=tohum + 1)
    if rng.random() < 0.25:
        kare = sentetik.yogun_yansima(kare, tohum=tohum + 2)
    if rng.random() < 0.2:
        kare = sentetik.golge_bandi(kare, oran=float(rng.uniform(0.25, 0.42)))
    if rng.random() < 0.15:
        kare = sentetik.bulaniklik(kare, sigma=float(rng.uniform(0.8, 1.4)))
    sahne.kare = kare
    return sahne


def uret(cikti: Path, train: int, val: int, test: int, tohum: int = 42) -> dict[str, int]:
    rng = np.random.default_rng(tohum)
    sayac = {"train": 0, "val": 0, "test": 0}
    idx = 0
    for bolum, adet in (("train", train), ("val", val), ("test", test)):
        img_dir = cikti / "images" / bolum
        lbl_dir = cikti / "labels" / bolum
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)
        for i in range(adet):
            sahne = _rastgele_sahne(rng, tohum + idx * 17)
            idx += 1
            ad = f"{bolum}_{i:05d}"
            cv2.imwrite(str(img_dir / f"{ad}.jpg"), sahne.kare, [cv2.IMWRITE_JPEG_QUALITY, 92])
            satirlar: list[str] = []
            for pi, p in enumerate(sahne.parcalar):
                if sahne.gorunurluk(pi) < 0.15 or p.tip not in SINIF_ID:
                    continue
                cid = SINIF_ID[p.tip]
                for poly in _maske_poligonlari(sahne.gorunur_maskeler[pi]):
                    koord = " ".join(f"{x:.6f} {y:.6f}" for x, y in poly)
                    satirlar.append(f"{cid} {koord}")
            (lbl_dir / f"{ad}.txt").write_text("\n".join(satirlar), encoding="utf-8")
            sayac[bolum] += 1

    (cikti / "dataset.yaml").write_text(
        f"path: {cikti.resolve().as_posix()}\ntrain: images/train\nval: images/val\ntest: images/test\n\n"
        "names:\n  0: civata\n  1: somun\n  2: vida\n  3: rondela\n",
        encoding="utf-8",
    )
    (cikti / "SENTETIK_UYARI.txt").write_text(
        "BU VERI SETI TAMAMEN SENTETIKTIR.\nGercek kamera performansi icin gercek fotograf veri seti gereklidir.\n",
        encoding="utf-8",
    )
    return sayac


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cikti", default="yolo/dataset_sentetik")
    ap.add_argument("--train", type=int, default=60)
    ap.add_argument("--val", type=int, default=15)
    ap.add_argument("--test", type=int, default=15)
    ap.add_argument("--tohum", type=int, default=42)
    arg = ap.parse_args()
    sonuc = uret(Path(arg.cikti), arg.train, arg.val, arg.test, arg.tohum)
    print("Sentetik YOLO-seg veri seti üretildi:", sonuc)
