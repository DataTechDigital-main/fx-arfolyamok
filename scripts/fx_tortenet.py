"""EURHUF / USDHUF órás TÖRTÉNETI adat egyszeri letöltése (2015-01 → 2024-11-17), a tartós (2022-es típusú) mozgások méréséhez.

Forrás: Dukascopy nyilvános adatfolyam, havi fájl órás gyertyákkal: {PÁR}/{ÉV}/{HÓ-1}/BID_candles_hour_1.bi5 (BID oldal).
Kimenet: gepi/fx/<PÁR>_1h_tortenet.csv és <PÁR>_1d_tortenet.csv (ts_utc,open,high,low,close; UTC; a gyertya kezdete).
A napi összevonás UTC-napokra történik, a hétvégi (szombati) gyertyák kimaradnak.
A folyó gyűjtés (fx_letolt.py) 2024-11-18-tól megy; ez a fájl annak a folytatása visszafelé, nem írja felül.

Használat:  python3 scripts/fx_tortenet.py [kezdő_év]
"""
import os, sys, csv, lzma, struct, time, datetime as dt
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KI = os.path.join(ROOT, "gepi", "fx")
PAROK = ["EURHUF", "USDHUF"]
KEZD = int(sys.argv[1]) if len(sys.argv) > 1 else 2015
VEG = dt.date(2024, 11, 18)
URL = "https://datafeed.dukascopy.com/datafeed/{par}/{y:04d}/{m:02d}/BID_candles_hour_1.bi5"
ses = requests.Session()
ses.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"})


def get(par, y, m):
    url = URL.format(par=par, y=y, m=m - 1)          # a hónap 0-tól számozott
    for k in range(6):
        time.sleep(0.7)
        try:
            r = ses.get(url, timeout=60)
        except requests.RequestException:
            time.sleep(10 * 2 ** k); continue
        if r.status_code == 404:
            return b""
        if r.status_code in (429, 503):
            time.sleep(10 * 2 ** k); continue
        r.raise_for_status()
        return lzma.decompress(r.content) if r.content else b""
    raise RuntimeError(f"{url}: nem sikerült")


def oszto(nyers):
    for o in (1000, 100, 10000, 10, 100000):
        if 150 <= nyers / o <= 700:
            return o
    raise ValueError(f"ismeretlen árskála: {nyers}")


for par in PAROK:
    sorok, osz = [], None
    y, m = KEZD, 1
    while dt.date(y, m, 1) < VEG:
        b = get(par, y, m)
        kezd = dt.datetime(y, m, 1)
        for i in range(0, len(b) - len(b) % 24, 24):
            t, o, c, l, h, v = struct.unpack(">5if", b[i:i + 24])
            if v == 0 and o == c == l == h:
                continue                                  # üres (piaczárás alatti) gyertya
            osz = osz or oszto(o)
            ido = kezd + dt.timedelta(seconds=t)
            if ido.date() >= VEG or ido.weekday() == 5:
                continue
            sorok.append((ido.strftime("%Y-%m-%d %H:%M"), o / osz, h / osz, l / osz, c / osz))
        print(par, y, m, len(b) // 24, flush=True)
        m += 1
        if m == 13:
            y, m = y + 1, 1
    sorok.sort()
    with open(os.path.join(KI, f"{par}_1h_tortenet.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["ts_utc", "open", "high", "low", "close"])
        for s in sorok:
            w.writerow([s[0]] + [f"{x:.4f}" for x in s[1:]])
    napi = {}
    for t, o, h, l, c in sorok:
        k = t[:10]
        if k not in napi:
            napi[k] = [o, h, l, c]
        else:
            n = napi[k]; n[1] = max(n[1], h); n[2] = min(n[2], l); n[3] = c
    with open(os.path.join(KI, f"{par}_1d_tortenet.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["ts_utc", "open", "high", "low", "close"])
        for k in sorted(napi):
            w.writerow([k + " 00:00"] + [f"{x:.4f}" for x in napi[k]])
    print(par, "kész:", len(sorok), "órás gyertya,", len(napi), "nap", flush=True)
