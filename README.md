# fx-arfolyamok

EURHUF és USDHUF árfolyam-idősorok (nyilvános piaci adat, Dukascopy BID), óránként frissítve GitHub Actionsszel.

| Fájl | Tartalom |
|---|---|
| `gepi/fx/<PÁR>_15m.csv` | 15 perces gyertyák |
| `gepi/fx/<PÁR>_1h.csv` | 1 órás gyertyák |
| `gepi/fx/<PÁR>_1d.csv` | napi gyertyák |
| `gepi/fx/letoltes.txt` | az utolsó futás naplója |

Oszlopok: `ts_utc,open,high,low,close` (a gyertya kezdete, UTC). A visszatöltés 2024-11-18-tól indul.
Letöltő: `scripts/fx_letolt.py`, munkafolyamat: `.github/workflows/fx_orankent.yml`.

## Napi részvény- és ETF-árfolyamok

| Fájl | Tartalom |
|---|---|
| `gepi/<TICKER>_ohlcv_<nap>_<y\|p1>.csv` | napi OHLCV (legújabb elöl; `y` = ~1 év, `p1` = rövidebb sor) |
| `gepi/szektor/<ETF>_<nap>.csv` | USA és EU szektor-ETF-ek |
| `gepi/makro/napi/<NÉV>_<nap>.csv` | MBB, IEF, IEI, MOVE |
| `gepi/bennfentes/openinsider_<nap>.csv` | USA bennfentes-ügyletek (pénteken) |
| `gepi/letoltes_<nap>.txt` | a futás naplója |

Lista: `scripts/lista.csv`, letöltő: `scripts/arfolyam_letolt.py`, munkafolyamat: `.github/workflows/arfolyam_napi.yml` (K–Szo 05:00 UTC, P 14:00 UTC).
