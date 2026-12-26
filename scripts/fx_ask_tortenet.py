"""Egyszeri: órás ASK (vagy régiós pár BID) történet a Dukascopyról, a valós spread és a régiós devizák méréséhez.
Használat: python3 scripts/fx_ask_tortenet.py <PÁR> <ASK|BID> [kezdő_év] [utolsó_év] [kimeneti mappa]     Kimenet: gepi/fx/<PÁR>_1h_<ask|bid>.csv (vagy a megadott mappába)
2015 előtti adat a vak teszthez: ... EURHUF BID 2005 2014 gepi/fx_2015_elott"""
import csv, datetime as dt, lzma, os, struct, sys, time
import requests
par, oldal, kezd = sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 2015
ZARO = int(sys.argv[4]) if len(sys.argv) > 4 else 9999
KI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), sys.argv[5] if len(sys.argv) > 5 else "gepi/fx"); os.makedirs(KI, exist_ok=True)
SAV = {"EURHUF": (120, 700), "USDHUF": (120, 700), "EURPLN": (3, 6), "EURCZK": (20, 35)}[par]
ses = requests.Session(); ses.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"})


def get(y, m):
    url = f"https://datafeed.dukascopy.com/datafeed/{par}/{y:04d}/{m - 1:02d}/{oldal}_candles_hour_1.bi5"
    for k in range(6):
        time.sleep(0.7)
        try: r = ses.get(url, timeout=60)
        except requests.RequestException: time.sleep(10 * 2 ** k); continue
        if r.status_code == 404: return b""
        if r.status_code in (429, 503): time.sleep(10 * 2 ** k); continue
        r.raise_for_status(); return lzma.decompress(r.content) if r.content else b""
    raise RuntimeError(url)


sorok, osz = [], None; ma = dt.datetime.now(dt.timezone.utc).date(); y, m = kezd, 1
while dt.date(y, m, 1) <= ma and y <= ZARO:
    b = get(y, m)
    for i in range(0, len(b) - len(b) % 24, 24):
        t, o, c, l, h, v = struct.unpack(">5if", b[i:i + 24])
        if v == 0 and o == c == l == h: continue
        osz = osz or next(z for z in (1000, 100000, 100, 10000, 10) if SAV[0] <= o / z <= SAV[1])
        ido = dt.datetime(y, m, 1) + dt.timedelta(seconds=t)
        if ido.weekday() != 5: sorok.append([ido.strftime("%Y-%m-%d %H:%M")] + [f"{x / osz:.5f}" if SAV[1] < 100 else f"{x / osz:.3f}" for x in (o, h, l, c)])
    print(par, oldal, y, m, len(b) // 24, flush=True); y, m = (y + 1, 1) if m == 12 else (y, m + 1)
with open(os.path.join(KI, f"{par}_1h_{oldal.lower()}.csv"), "w", newline="") as f:
    w = csv.writer(f); w.writerow(["ts_utc", "open", "high", "low", "close"]); w.writerows(sorted(sorok))
print("kész", len(sorok))
