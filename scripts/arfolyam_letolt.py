"""Napi árfolyam-letöltés a gepi/ alá (OHLCV, szektor-ETF-ek, makro-sorok; pénteken OpenInsider).
A letöltendő papírok: scripts/lista.csv (ticker,szimbolum,usa,ar,bennfentes) — egyszerű, ábécérendes lista.
Forrás-sorrend: nasdaq (USA) / Yahoo / stockanalysis / stooq; az ismétlődő OHLC-napokat pótolja.
Kimenet:
  gepi/<TICKER>_ohlcv_<ma>_<y|p1>.csv     napi sorok, legújabb elöl
  gepi/szektor/<ETF>_<ma>.csv            szektor-ETF-ek
  gepi/makro/napi/<NÉV>_<nap>.csv        MBB, IEF, IEI, MOVE
  gepi/bennfentes/openinsider_<ma>.csv   pénteken
  gepi/letoltes_<ma>.txt                 napló
"""
import os, sys, re, glob, time, json, signal, datetime as dt
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MA = dt.datetime.now(dt.timezone.utc).date().isoformat()
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
TOZSDE = {"etr": ".DE", "epa": ".PA", "ams": ".AS", "vie": ".VI", "bud": ".BD", "lon": ".L", "hel": ".HE"}
USA_ETF = ["SPY", "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC"]
MAKRO = [("MBB", True), ("IEF", True), ("IEI", True), ("^MOVE", False)]
EU_ETF = ["EXSA", "EXV1", "EXH5", "EXH1", "EXV3", "EXV4", "EXH4", "EXV6", "EXV7", "EXV5", "EXH9", "EXI5", "EXV2"]
log = []

# 2026-12-18 (két egymás utáni futás 40 percnél kilőve, kimenet nélkül): időkeret + papíronkénti kemény plafon.
# A requests timeout-ja csak a kapcsolódásra/olvasási szünetre vonatkozik, a csepegtetett választ nem korlátozza;
# a SIGALRM papíronként legfeljebb PAPIR_MP másodpercet enged. Az időkeret (KERET_MP) letelte után a hátralévő
# tételek kimaradnak, de a napló és a commit lefut (a workflow-plafon 40 perc).
START = time.time()
KERET_MP = int(os.environ.get("KERET_MP", "1950"))   # ~32,5 perc
PAPIR_MP = int(os.environ.get("PAPIR_MP", "90"))


class _Idotullepes(Exception):
    pass


def _riaszt(signum, frame):
    raise _Idotullepes(f"papíronkénti plafon ({PAPIR_MP} s) túllépve")


signal.signal(signal.SIGALRM, _riaszt)


def _keret_lejart():
    return time.time() - START > KERET_MP


def _korlatos(f, *a, **k):
    signal.alarm(PAPIR_MP)
    try:
        return f(*a, **k)
    finally:
        signal.alarm(0)


def lista():
    """(ticker, szimbólum, USA-e, ár kell-e, bennfentes kell-e) a scripts/lista.csv-ből."""
    import csv
    with open(os.path.join(ROOT, "scripts", "lista.csv"), encoding="utf-8") as f:
        return [(r["ticker"], r["szimbolum"], r["usa"] == "1", r["ar"] == "1", r["bennfentes"] == "1")
                for r in csv.DictReader(f)]


STOOQ = {".DE": ".de", ".PA": ".fr", ".AS": ".nl", ".VI": ".at", ".BD": ".hu", "": ".us"}


def stooq(sym):
    """Tartalék forrás: stooq napi CSV (Date,Open,High,Low,Close,Volume, a legrégebbi elöl)."""
    alap, utotag = (sym.rsplit(".", 1)[0], "." + sym.rsplit(".", 1)[1]) if "." in sym else (sym, "")
    if utotag not in STOOQ:   # 2026-11-07: ismeretlen tőzsdénél ne a .us-t kérje (rossz papírt adhatna: NDA-FI.HE, .L, .SS, .T)
        raise ValueError(f"stooq: nincs leképezés a(z) {utotag} tőzsdére")
    s = alap.lower() + STOOQ[utotag]
    r = requests.get(f"https://stooq.com/q/d/l/?s={s}&i=d", headers=UA, timeout=30)
    r.raise_for_status()
    if not r.text.lstrip().lower().startswith("date"):   # F223 (2026-11-15): JS-kihívás / HTML jön CSV helyett
        raise ValueError(f"stooq {s}: nem CSV (JS-kihívás / HTML: {r.text.lstrip()[:40]!r})")
    sorok = []
    hatar = dt.date.today() - dt.timedelta(days=380)
    for l in r.text.strip().splitlines()[1:]:
        c = l.split(",")
        if len(c) < 5:
            continue
        nap = dt.date.fromisoformat(c[0])
        if nap < hatar:
            continue
        sorok.append((nap, float(c[1]), float(c[2]), float(c[3]), float(c[4]), int(float(c[5])) if len(c) > 5 and c[5] else 0))
    if not sorok:
        raise ValueError(f"stooq {s}: üres ({r.text[:80]!r})")
    sorok.sort(reverse=True)
    return sorok, "stooq"


_YS = {"s": None, "crumb": None, "tiltva": None}
_NQ = {"tiltva": None}
# 2026-11-20 (Actions-perc takarékosság): a Yahoo a GitHub-gépeket 429-cel tiltja; papíronként 2 kérés + 2×3 s várakozás
# ~110 papíron ~12–15 perc/futás volt. Az ELSŐ 429 után a futás hátralévő részében a Yahoo kimarad (a többi forrás jön).


def _yahoo_session():
    """Süti + crumb (a csupasz kérésre a Yahoo a felhős futtatókról 429-et ad)."""
    if _YS["s"] is None:
        s = requests.Session(); s.headers.update(UA)
        try:
            s.get("https://fc.yahoo.com", timeout=20, allow_redirects=True)
            c = s.get("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=20)
            _YS["crumb"] = c.text.strip() if c.status_code == 200 and len(c.text) < 40 else None
        except Exception:
            pass
        _YS["s"] = s
    return _YS["s"], _YS["crumb"]


def yahoo(sym, tartomany="1y"):
    if _YS["tiltva"]:
        raise RuntimeError(f"yahoo kihagyva ebben a futásban ({_YS['tiltva']})")
    utolso = None
    ses, crumb = _yahoo_session()
    for host in ("query1", "query2"):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{sym}?range={tartomany}&interval=1d&includePrePost=false"
        if crumb:
            url += f"&crumb={crumb}"
        r = ses.get(url, timeout=30)
        if r.status_code == 200:
            break
        utolso = f"HTTP {r.status_code} {r.text[:120]!r}"
        if r.status_code == 429:
            _YS["tiltva"] = f"429 először: {sym}"
            raise RuntimeError(f"yahoo {sym}: {utolso}")
        time.sleep(3)
    else:
        raise RuntimeError(f"yahoo {sym}: {utolso}")
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    sorok = []
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c):
            continue
        # a tőzsde helyi napja (gmtoffset), nem az UTC-nap
        nap = dt.datetime.fromtimestamp(ts + res["meta"].get("gmtoffset", 0), dt.timezone.utc).date()
        sorok.append((nap, o, h, l, c, int(v or 0)))
    sorok.sort(reverse=True)
    return sorok, res["meta"].get("currency")


def _szam(x):
    x = x.replace("$", "").replace(",", "").strip()
    return float(x) if x not in ("", "-", "N/A") else None


def nasdaq(sym, eszkoz="stocks"):
    """Tartalék (csak USA): api.nasdaq.com historikus napi adat (eszkoz: stocks | etf)."""
    ma = dt.date.today()
    url = (f"https://api.nasdaq.com/api/quote/{sym}/historical?assetclass={eszkoz}"
           f"&fromdate={(ma - dt.timedelta(days=380)).isoformat()}&todate={ma.isoformat()}&limit=400")
    if _NQ["tiltva"]:
        raise RuntimeError(f"nasdaq kihagyva ebben a futásban ({_NQ['tiltva']})")
    h = dict(UA, Accept="application/json, text/plain, */*", Origin="https://www.nasdaq.com", Referer="https://www.nasdaq.com/")
    try:
        r = requests.get(url, headers=h, timeout=(10, 20))
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
        # 2026-12-18: 56 nasdaq-timeout × 30 s ≈ 28 perc/futás → 40 perces korlát. Az ELSŐ időtúllépés után a futás
        # hátralévő részében a nasdaq kimarad (a stockanalysis jön), mint a Yahoo 429-nél.
        _NQ["tiltva"] = f"időtúllépés először: {sym}"
        raise
    r.raise_for_status()
    rows = (((r.json() or {}).get("data") or {}).get("tradesTable") or {}).get("rows") or []
    sorok = []
    for x in rows:
        o, hi, lo, c = (_szam(x.get(k, "")) for k in ("open", "high", "low", "close"))
        if None in (o, hi, lo, c):
            continue
        sorok.append((dt.datetime.strptime(x["date"], "%m/%d/%Y").date(), o, hi, lo, c, int(_szam(x.get("volume", "0")) or 0)))
    if not sorok:
        raise ValueError(f"nasdaq {sym}: üres")
    sorok.sort(reverse=True)
    return sorok, "nasdaq"


SA_TOZSDE = {".DE": "etr", ".PA": "epa", ".AS": "ams", ".VI": "vie", ".BD": "bud", ".HE": "hel", ".MI": "bit", ".L": "lon",
             ".SS": "sha", ".T": "tyo", ".TO": "tsx"}   # F132 (11-07): sha/688825 (CXMT), tyo/285A (Kioxia) — a 10-20-i jelentés címei


SA_ALIAS = {"RICHT.BD": "RICHTER", "U-UN.TO": "U.UN"}   # 2026-12-18: Sprott Physical Uranium Trust (Toronto)   # Yahoo-szimbólum → stockanalysis-ticker, ahol eltér


def stockanalysis(sym, lapok=6):
    """Tartalék: a stockanalysis history-lap HTML-táblája, lapozva (lapon ~50 sor; 6 lap ≈ 1 év)."""
    if "." in sym:
        alap, ut = sym.rsplit(".", 1)
        if ut == "HE":  # Helsinki: Yahoo NDA-FI.HE ↔ stockanalysis hel/NDA.FI (2026-10-15)
            alap = alap.replace("-", ".")
        alap = SA_ALIAS.get(sym, alap)  # 2026-12-03: Yahoo RICHT.BD ↔ stockanalysis bud/RICHTER
        url = f"https://stockanalysis.com/quote/{SA_TOZSDE['.' + ut]}/{alap}/history/"
    else:
        url = f"https://stockanalysis.com/stocks/{sym.lower()}/history/"
    sorok, latott = [], set()
    for lap in range(1, lapok + 1):
        r = requests.get(url + (f"?page={lap}" if lap > 1 else ""), headers=UA, timeout=30)
        if r.status_code != 200:
            if lap == 1:
                r.raise_for_status()
            break
        uj = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S):
            c = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(c) < 6:
                continue
            try:
                nap = dt.datetime.strptime(c[0], "%b %d, %Y").date()
            except ValueError:
                continue
            o, hi, lo, cl = (_szam(x) for x in c[1:5])
            if None in (o, hi, lo, cl) or nap in latott:
                continue
            latott.add(nap); uj += 1
            sorok.append((nap, o, hi, lo, cl, int(_szam(c[-1]) or 0)))
        if uj == 0:
            break
        time.sleep(0.5)
    if not sorok:
        raise ValueError(f"stockanalysis {sym}: nincs sor")
    sorok.sort(reverse=True)
    return sorok, "stockanalysis"


def cnbc_index(sym):
    """Tartalék indexre (pl. .MOVE): CNBC quote-webszolgáltatás, csak az utolsó bar (F78, 2026-10-26)."""
    url = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
           f"?symbols={sym}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1")
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    q = r.json()["FormattedQuoteResult"]["FormattedQuote"][0]
    f = lambda k: float(str(q[k]).replace(",", ""))
    nap = dt.date.fromisoformat(str(q["last_time"])[:10])
    return [(nap, f("open"), f("high"), f("low"), f("last"), 0)], f"cnbc ({q.get('last_time')})"


def ismetlodo(sorok):
    """F151 (2026-11-07): a forrás „ismétlődő OHLC” hibája — két egymást követő bar pontosan azonos O/H/L/C-vel
    (H != L), ahol a RÉGEBBI nap az újabb másolata. Megfigyelve (gepi/*_2026-11-0*_y.csv) csak a nasdaq-ágon, csak a
    kanadai kettős listázású papírokon (AEM, B, IAG, LAC, LAR), és eddig minden esetben az ÚJABB nap kanadai tőzsdei
    ünnep volt (TSX zárva, NYSE nyitva): 2025-12-26 Boxing Day, 2026-05-18 Victoria Day, 2026-07-01 Canada Day,
    2026-10-12 Thanksgiving (de nem minden papíron minden ünnep, és a 2026-08-03-i Civic Holiday-n egyiken sem).
    A régebbi nap volumene saját. A nasdaq() a sort a saját dátumával veszi át (nincs eltolás, nincs újrarendezés
    az összehasonlítás előtt) → a hiba a forrásban van. Visszaad: a hibásnak vett (régebbi) napok listája."""
    s = sorted(sorok)                         # régi → új
    return [a[0] for a, b in zip(s, s[1:]) if a[1:5] == b[1:5] and a[2] != a[3]]


def ismetlodo_potol(sym, sorok, tartalek):
    """A hibás (régebbi) napokat a következő forrásból pótolja; ha ott sincs jó érték, a sor kimarad
    (egy hiányzó bar kisebb hiba, mint egy hamis — ugyanaz a szabály, mint a szerkezet.py szűrőjében).
    Visszaad: (sorok, jelentés-szöveg vagy None)."""
    rossz = ismetlodo(sorok)
    if not rossz:
        return sorok, None
    ujabb = {a[0]: b for a, b in zip(sorted(sorok), sorted(sorok)[1:])}
    potlas, hibak = {}, []
    for nev, f in tartalek:
        if len(potlas) == len(rossz):
            break
        try:
            masik = {x[0]: x for x in f(sym)[0]}
        except Exception as e:
            hibak.append(f"{nev}: {str(e)[:60]}"); continue
        for d in rossz:
            x = masik.get(d)
            # a pótló sor nem lehet maga is az újabb nap másolata
            if d not in potlas and x and x[1:5] != ujabb[d][1:5]:
                potlas[d] = (x, nev)
    ki = []
    for x in sorok:
        if x[0] not in rossz:
            ki.append(x)
        elif x[0] in potlas:                      # a hibás sor helyett a pótló O/H/L/C, a saját volumen marad
            y = potlas[x[0]][0]
            ki.append((x[0], y[1], y[2], y[3], y[4], x[5] or y[5]))
        # különben: a hibás sor kimarad
    ki.sort(reverse=True)
    sz = "; ".join(f"{d} → " + (f"pótolva ({potlas[d][1]}: záró {potlas[d][0][4]:.4f})" if d in potlas else "kihagyva")
                   for d in sorted(rossz))
    return ki, f"ismétlődő OHLC ({len(rossz)}): {sz}" + (f" [pótló hibák: {' | '.join(hibak)}]" if hibak else "")


def letolt(sym, usa, etf=False):
    """Sorrend: Yahoo → (USA) Nasdaq → stockanalysis (lapozva) → stooq. Visszaad: sorok, forrás, hibák.
    F223 (2026-11-15): a stooq JS-kihívást ad (HTML a CSV helyett) → pótlóként nem használjuk, csak utolsó
    tartalékként marad, és nem-CSV válasznál tiszta hibával kilép; az ismétlődő napot így a stockanalysis pótolja,
    ha ott sincs: a sor kimarad (egy hiányzó bar kisebb hiba, mint egy hamis).
    Az ismétlődő-OHLC hibát (F151) a sorrendben következő forrásokból pótolja; a jelzés a letöltési naplóba
    (gepi/letoltes_<nap>.txt, „ISMÉTLŐDŐ” sor) kerül."""
    hibak = []
    nq = (lambda x: nasdaq(x, "etf")) if etf else nasdaq
    forrasok = [("yahoo", yahoo)] + ([("nasdaq", nq)] if usa else []) + [("stockanalysis", stockanalysis), ("stooq", stooq)]
    for i, (nev, f) in enumerate(forrasok):
        try:
            sorok, _ = f(sym)
            if len(sorok) >= 20:
                sorok, j = ismetlodo_potol(sym, sorok, [x for x in forrasok[i + 1:] if x[0] not in ("yahoo", "stooq")])
                if j:
                    log.append(f"ISMÉTLŐDŐ {sym} ({nev}): {j}")
                return sorok, nev, hibak
            hibak.append(f"{nev}: csak {len(sorok)} sor")
        except Exception as e:
            hibak.append(f"{nev}: {str(e)[:100]}")
    raise RuntimeError(" | ".join(hibak))


def ir(path, sorok):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for nap, o, h, l, c, v in sorok:
            f.write(f"{nap.strftime('%b')} {nap.day} {nap.year},{o:.4f},{h:.4f},{l:.4f},{c:.4f},{v}\n")


def openinsider(tickerek):
    """Az utolsó 30 nap Form 4-ügyletei a megadott USA-tickerekre (OpenInsider screener, http)."""
    sorok = []
    for t in tickerek:
        url = f"http://openinsider.com/screener?s={t}&fd=30&cnt=100"
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
        except Exception as e:
            log.append(f"BENNFENTES {t}: HIBA {e}")
            continue
        tabla = re.search(r'<table[^>]*class="tinytable"[^>]*>(.*?)</table>', r.text, re.S)
        if not tabla:
            log.append(f"BENNFENTES {t}: nincs ügylet / nincs tábla")
            continue
        db = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tabla.group(1), re.S)[1:]:
            # az onmouseover="Tip('<b>…')" attribútumban '>' is van — előbb az eseménykezelők törlése
            tr = re.sub(r'\son\w+="[^"]*"', "", tr)
            cellak = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(cellak) >= 12:
                sorok.append([t] + cellak[1:13]); db += 1
        log.append(f"BENNFENTES {t}: {db} sor")
        time.sleep(1)
    p = os.path.join(ROOT, "gepi", "bennfentes", f"openinsider_{MA}.csv")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write("ticker;filing;trade_date;ticker2;insider;title;type;price;qty;owned;delta_own;value\n")
        for s in sorok:
            f.write(";".join(x.replace(";", ",") for x in s) + "\n")


def main():
    ok = hiba = 0
    kihagyva = []
    for t, sym, us, ar, _ in lista():
        if not ar:
            continue
        if _keret_lejart():
            kihagyva.append(t); continue
        try:
            sorok, forras, hibak = _korlatos(letolt, sym, us)
            ir(os.path.join(ROOT, "gepi", f"{t}_ohlcv_{MA}_{'y' if len(sorok) >= 120 else 'p1'}.csv"), sorok)
            log.append(f"AR {t} ({sym}, {forras}): {len(sorok)} sor, utolsó {sorok[0][0]} záró {sorok[0][4]:.4f}"
                       + (f"  [előtte: {' | '.join(hibak)}]" if hibak else ""))
            ok += 1
        except (Exception, _Idotullepes) as e:
            log.append(f"AR {t} ({sym}): HIBA {e}"); hiba += 1
        print(log[-1], flush=True)
        time.sleep(0.7)
    for etf in USA_ETF + EU_ETF:
        sym = etf if etf in USA_ETF else etf + ".DE"
        if _keret_lejart():
            kihagyva.append(etf); continue
        try:
            sorok, forras, hibak = _korlatos(letolt, sym, etf in USA_ETF, etf=True)
            ir(os.path.join(ROOT, "gepi", "szektor", f"{etf}_{MA}.csv"), sorok)
            log.append(f"SZEKTOR {etf} ({sym}, {forras}): {len(sorok)} sor, utolsó {sorok[0][0]}")
        except Exception as e:
            log.append(f"SZEKTOR {etf} ({sym}): HIBA {e}")
        except _Idotullepes as e:
            log.append(f"SZEKTOR {etf} ({sym}): HIBA {e}")
        time.sleep(0.7)
    os.makedirs(os.path.join(ROOT, "gepi", "makro", "napi"), exist_ok=True)
    for sym, etf in MAKRO:
        nev = sym.lstrip("^")
        try:
            if etf:
                sorok, forras, hibak = letolt(sym, True, etf=True)
            else:  # index: csak Yahoo, 3 próbálkozás (429 ellen)
                hibak = []
                for k in range(3):
                    try:
                        sorok, forras = yahoo(sym)[0], "yahoo"
                        break
                    except Exception as e:
                        hibak.append(str(e)[:80])
                        if _YS["tiltva"]:
                            continue  # 429-tiltás: nincs 20 s-os várakozás; a for-else tartaléka (CNBC) így lefut
                        time.sleep(20)
                else:
                    try:  # tartalék: CNBC (.MOVE), csak az utolsó bar
                        sorok, forras = cnbc_index("." + nev)
                    except Exception as e:
                        hibak.append(f"cnbc: {str(e)[:80]}")
                        raise RuntimeError(" | ".join(hibak))
            if forras.startswith("cnbc"):
                # F923 (2026-11-23): a CNBC egyetlen bart ad, napközben részlegeset. A fájlnév a BAR dátuma (nem a
                # futásé), és egy napra csak a későbbi CNBC-időbélyegű érték írhat felül (a dátum nélküli
                # last_time = a nap lezárt értéke, a legkésőbbinek számít) → a záró nem cserélődik napközbenire.
                bar = sorok[0][0]
                ido = forras[forras.find("(") + 1:forras.rfind(")")]
                ido = ido if "T" in ido else ido + "T23:59:59"
                jp = os.path.join(ROOT, "gepi", "makro", "napi", f"_{nev}_cnbc_ido.json")
                try:
                    idok = json.load(open(jp))
                except Exception:
                    idok = {}
                if ido[:19] >= idok.get(bar.isoformat(), "")[:19]:
                    ir(os.path.join(ROOT, "gepi", "makro", "napi", f"{nev}_{bar.isoformat()}.csv"), sorok)
                    idok[bar.isoformat()] = ido
                    json.dump(idok, open(jp, "w"), indent=0, sort_keys=True)
                else:
                    log.append(f"MAKRO {nev}: a {bar} bar korábbi CNBC-értéke ({ido}) nem írja felül a későbbit")
            else:
                ir(os.path.join(ROOT, "gepi", "makro", "napi", f"{nev}_{MA}.csv"), sorok)
            log.append(f"MAKRO {nev} ({sym}, {forras}): {len(sorok)} sor, utolsó {sorok[0][0]} záró {sorok[0][4]:.4f}")
        except Exception as e:
            log.append(f"MAKRO {nev} ({sym}): HIBA {e}")
        time.sleep(0.7)
    if kihagyva:
        log.append(f"IDŐKERET ({KERET_MP} s) lejárt — kihagyva {len(kihagyva)}: {' '.join(kihagyva)}")
    if "--bennfentes" in sys.argv and not _keret_lejart():
        openinsider(sorted(t for t, _, us, _, b in lista() if us and b))
    log.insert(0, f"Letöltés {MA} (UTC) — árlap: {ok} ok, {hiba} hiba")
    with open(os.path.join(ROOT, "gepi", f"letoltes_{MA}.txt"), "w") as f:
        f.write("\n".join(log) + "\n")
    print("\n".join(log))


if __name__ == "__main__":
    main()
