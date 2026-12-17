"""
Görüntü işleme performans ölçümü (kamera gerekmez, sentetik sahneler).

    python performans.py            # varsayılan 40 tekrar
    python performans.py --tekrar 100 --json sonuc.json

Ölçülenler: kare başına tanıma süresi (ortalama / p50 / p95), bundan türeyen azami FPS,
süreç CPU kullanımı ve bellek (psutil kuruluysa) ve tekrarlı çalıştırmada bellek artışı
(sızıntı belirtisi). Sonuçlar SENTETİK sahnelere aittir; gerçek kamerada ayrıca ölçülmelidir.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import time
import tracemalloc

import cv2
import numpy as np

import kaynak
import tanima

try:
    import psutil
except ImportError:   # psutil isteğe bağlıdır
    psutil = None


def _depo() -> tanima.ProfilDeposu:
    d = tanima.ProfilDeposu(None)
    for uid, tip in ((1, "civata"), (2, "somun"), (3, "rondela"), (4, "vida")):
        for t in range(4):
            d.ekle(uid, tip.capitalize(), tanima.ogretme_ornekleri(kaynak.sahne_ciz([{"tip": tip, "adet": 2}], tohum=100 + t)))
    return d


def _sahneler() -> dict[str, np.ndarray]:
    karisik = [{"tip": "civata", "adet": 2}, {"tip": "somun", "adet": 2},
               {"tip": "rondela", "adet": 2}, {"tip": "vida", "adet": 2}]
    sahneler = {
        "bos_640x480": kaynak.sahne_ciz([], tohum=1),
        "tek_somun_640x480": kaynak.sahne_ciz([{"tip": "somun", "adet": 1}], tohum=2),
        "karisik_8_parca_640x480": kaynak.sahne_ciz(karisik, tohum=3),
    }
    # Üst üste / temas eden parçalar: ayırma algoritmalarının en pahalı olduğu durum.
    k = np.full((480, 640, 3), kaynak.ZEMIN, np.uint8)
    kaynak.civata(k, 200, 200, 0)
    kaynak.somun(k, 240, 200, 0)
    kaynak.civata(k, 400, 300, 45)
    kaynak.civata(k, 400, 340, -45)
    kaynak.somun(k, 300, 360, 0)
    kaynak.somun(k, 330, 360, 0)
    kaynak.rondela(k, 480, 150, 0)
    kaynak.vida(k, 465, 150, 0)
    rng = np.random.default_rng(4)
    sahneler["ust_uste_8_parca_640x480"] = np.clip(
        k.astype(np.float32) + rng.normal(0, 3, k.shape), 0, 255).astype(np.uint8)
    sahneler["karisik_8_parca_1280x720"] = cv2.resize(sahneler["karisik_8_parca_640x480"], (1280, 720))
    return sahneler


def olc(tekrar: int = 40) -> dict:
    depo = _depo()
    sonuc: dict = {
        "platform": platform.platform(), "python": platform.python_version(),
        "opencv": cv2.__version__, "cpuSayisi": os.cpu_count(), "sahneler": {},
    }
    surec = psutil.Process() if psutil else None
    for ad, kare in _sahneler().items():
        tanima.tani(kare, depo, 0.5)   # ısınma
        sureler = []
        if surec:
            surec.cpu_percent(None)
        for _ in range(tekrar):
            t0 = time.perf_counter()
            tanima.tani(kare, depo, 0.5)
            sureler.append((time.perf_counter() - t0) * 1000.0)
        cpu = surec.cpu_percent(None) if surec else None
        s = np.array(sureler)
        sonuc["sahneler"][ad] = {
            "ortMs": round(float(s.mean()), 2), "p50Ms": round(float(np.percentile(s, 50)), 2),
            "p95Ms": round(float(np.percentile(s, 95)), 2),
            "azamiFps": round(1000.0 / float(s.mean()), 1),
            "cpuYuzde": None if cpu is None else round(cpu, 1),
        }

    # Bellek sızıntısı denetimi: aynı kareyi çok kez işle, Python yığın artışına bak.
    kare = _sahneler()["ust_uste_8_parca_640x480"]
    gc.collect()
    tracemalloc.start()
    for _ in range(10):
        tanima.tani(kare, depo, 0.5)
    gc.collect()
    ilk, _ = tracemalloc.get_traced_memory()
    for _ in range(max(tekrar, 30)):
        tanima.tani(kare, depo, 0.5)
    gc.collect()
    son, tepe = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    sonuc["bellek"] = {
        "pythonYiginArtisiKB": round((son - ilk) / 1024.0, 1),
        "pythonYiginTepeKB": round(tepe / 1024.0, 1),
        "rssMB": round(surec.memory_info().rss / 1e6, 1) if surec else None,
    }
    return sonuc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tekrar", type=int, default=40)
    ap.add_argument("--json", default=None)
    arg = ap.parse_args()
    r = olc(arg.tekrar)
    print(json.dumps(r, ensure_ascii=False, indent=1))
    if arg.json:
        with open(arg.json, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
