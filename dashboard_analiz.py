# dashboard_analiz.py
# Dashboard aktif gun ve analiz raporu
import json
import csv
from pathlib import Path
from collections import defaultdict

try:
    from config import Config
    BASE = Path(Config.APP_ROOT)
except Exception:
    BASE = Path(__file__).resolve().parent

CACHE_FILE = BASE / "cache" / "dashboard_shared_cache.json"
PERF_FILE = BASE / "logs" / "dashboard_query_perf.csv"

def load_cache():
    if not CACHE_FILE.exists():
        return {}
    with open(CACHE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def load_perf():
    if not PERF_FILE.exists():
        return []
    with open(PERF_FILE, "r", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f, delimiter=";"))

def analiz():
    data = load_cache()
    perf = load_perf()

    print("=" * 70)
    print("DASHBOARD AKTIF GUN & ANALIZ RAPORU")
    print("=" * 70)

    # 1. CACHE YAPISI ANALIZI
    print("\n[1] CACHE YAPISI")
    print("-" * 50)
    by_prefix = defaultdict(list)
    for k in data.keys():
        prefix = json.loads(k)[0] if k.startswith("[") else "unknown"
        by_prefix[prefix].append(k)
    if by_prefix:
        for prefix, keys in by_prefix.items():
            print(f"  {prefix}: {len(keys)} entry")
    else:
        print(f"  Cache dosyasi bulunamadi veya bos: {CACHE_FILE}")

    # 2. AKTIF GUN ANALIZI (NISAN 2026 AYLIK - v27)
    print("\n[2] AKTIF GUN ANALIZI — NISAN 2026 (dashboard_shared_v27)")
    print("-" * 50)
    key_v27 = '["dashboard_shared_v27_dash_fast_waiting", "stage_stats", "2026-04-01", "2026-04-30"]'
    if key_v27 in data:
        val = data[key_v27]["value"]
        toplam_m2 = 0
        toplam_count = 0
        toplam_adet = 0
        print(f"  {'Asama':<10} {'m2':>10} {'Siparis':>8} {'Adet':>8} {'AktifGun':>9} {'Hiz(m2/s)':>10}")
        print("  " + "-" * 60)
        for stage, info in val.items():
            m2 = info["m2"]
            count = info["count"]
            adet = info["adet"]
            days = info["active_days"]
            speed = info["speed"]
            toplam_m2 += m2
            toplam_count += count
            toplam_adet += adet
            print(f"  {stage:<10} {m2:>10.2f} {count:>8} {adet:>8} {days:>9} {speed:>10.2f}")
        print("  " + "-" * 60)
        print(f"  {'TOPLAM':<10} {toplam_m2:>10.2f} {toplam_count:>8} {toplam_adet:>8}")

        print("\n  AKTIF GUN YORUMU:")
        for stage, info in val.items():
            days = info["active_days"]
            if days < 15:
                print(f"    [!] {stage}: Sadece {days} aktif gun (diger asamalardan az)")
            else:
                print(f"    [OK] {stage}: {days} aktif gun (normal)")

    # 3. BEKLEYEN ANALIZI
    print("\n[3] BEKLEYEN SIPARIS ANALIZI — NISAN 2026")
    print("-" * 50)
    key_wait = '["dashboard_shared_v27_dash_fast_waiting", "waiting_stats", "2026-04-01", "2026-04-30"]'
    if key_wait in data:
        val = data[key_wait]["value"]
        print(f"  {'Asama':<15} {'m2':>10} {'Siparis':>8} {'Adet':>8}")
        print("  " + "-" * 45)
        for stage, info in val.items():
            m2 = info["total_m2"]
            count = info["total_count"]
            adet = info["total_adet"]
            print(f"  {stage:<15} {m2:>10.2f} {count:>8} {adet:>8}")

    # 4. PERFORMANS ANALIZI
    print("\n[4] DASHBOARD PERFORMANS ANALIZI (Query Log)")
    print("-" * 50)
    by_dash = defaultdict(list)
    for r in perf:
        by_dash[r["dashboard"]].append(r)

    if by_dash:
        for dash, rows in by_dash.items():
            times = [float(r["elapsed_ms"]) for r in rows if r.get("elapsed_ms")]
            avg_t = sum(times)/len(times) if times else 0
            max_t = max(times) if times else 0
            cache_hits = sum(1 for r in rows if r["event"] == "cache")
            queries = sum(1 for r in rows if r["event"] == "query")
            print(f"  {dash}:")
            print(f"    Toplam kayit: {len(rows)}")
            print(f"    Cache hit: {cache_hits}, DB query: {queries}")
            print(f"    Ort. sorgu suresi: {avg_t:.2f} ms, Max: {max_t:.2f} ms")
    else:
        print(f"  Performans logu bulunamadi veya bos: {PERF_FILE}")

    # 5. GUNLUK vs AYLIK KARSILASTIRMA
    print("\n[5] GUNLUK (29 NISAN) vs AYLIK KARSILASTIRMA")
    print("-" * 50)
    key_day = '["dashboard_shared_v27_dash_fast_waiting", "stage_stats", "2026-04-29", "2026-04-29"]'
    key_month = '["dashboard_shared_v27_dash_fast_waiting", "stage_stats", "2026-04-01", "2026-04-30"]'
    if key_day in data and key_month in data:
        day_val = data[key_day]["value"]
        month_val = data[key_month]["value"]
        print(f"  {'Asama':<10} {'Gunluk m2':>10} {'Aylik m2':>10} {'Gunluk%':>10}")
        print("  " + "-" * 45)
        for stage in ["ONAY", "KESIM", "ETIKET", "MEMBRAN", "PAKET", "SEVK"]:
            d_m2 = day_val.get(stage, {}).get("m2", 0)
            m_m2 = month_val.get(stage, {}).get("m2", 0)
            pct = (d_m2 / m_m2 * 100) if m_m2 else 0
            print(f"  {stage:<10} {d_m2:>10.2f} {m_m2:>10.2f} {pct:>9.1f}%")

    print("\n" + "=" * 70)
    print("RAPOR SONU")
    print("=" * 70)

if __name__ == "__main__":
    analiz()
