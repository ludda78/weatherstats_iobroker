"""
Backfill für das Measurement `wetter_monat` (ein Punkt pro Monat, Zeitstempel = Monatserster 00:00 Europe/Berlin).

Schreibt NICHT nach Influx, sondern erzeugt eine Line-Protocol-Datei zum Prüfen und Importieren
(Influx-UI: Load Data -> Buckets -> iobroker -> Add Data -> Line Protocol, Precision: ns).

Quellen:
  03.06.–05.08.2023  Ecowitt-Export (Tageswerte)         Temperatur, Wind, Regen
  ab 06.08.2023      Influx-Rohdaten `wetterstation`      Temperatur (Aussentemperatur), Wind (Wind_max)
  06.08.–20.09.2023  Ecowitt-Export                       Regen (Influx hat Regen erst ab 21.09.2023)
  ab 21.09.2023      Influx-Rohdaten `Regen_Tag`          Regen
Die alte Monatsstatistik `wetterstatistik_<Jahr>` wird NICHT übernommen: bis Mitte 2025 fehlen dort Tage
(Regen/Zähltage zu niedrig) und der Durchschnitt ist noch ein einfacher Mittelwert. Ab 07.2025 stimmt sie mit
der Neuberechnung überein. Mit --vergleich werden beide nebeneinander ausgegeben.

Tageslogik wie im Hauptscript / Ausfall_Nachholen.js (siehe docs/Berechnungslogik.md).

Influx wird lesend per SSH abgefragt (Token liegt auf dem Pi in ~/.influx-read, wird nie ausgegeben).

Aufruf:
  python -I tools/wetter_monat_backfill.py --ssh <user@pi> --org <Influx-Org> --ecowitt <Ordner mit Ecowitt-xlsx> --out <datei.lp>
"""
import argparse, csv, datetime as dt, glob, io, json, os, re, subprocess, sys, tempfile, zipfile
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")

MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]
MONATS_ALIAS = {"Maerz": "März"}

# Feldnamen wie in writeMonthlyStats2InfluxDB_v2.js (rawTemplate-Werte)
FELDER = ["Eistage", "Frosttage", "Sommertage", "Tropennaechte", "Wuestentage", "heisseTage", "kalteTage",
          "sehrkalteTage", "warmeTage", "RegenmengeMonat", "RegenmengeTag", "Regentage",
          "Temperatur_Durchschnitt", "Temperatur_Hoechstwert", "Temperatur_Tiefstwert", "Windboee_Max"]

INFLUX_START = dt.date(2023, 8, 6)    # erster vollständiger Tag in Influx
INFLUX_REGEN = dt.date(2023, 9, 21)   # erster Tag mit Regen_Tag in Influx


# ---------- Zeitzone Europe/Berlin (ohne tzdata) ----------
def _letzter_sonntag(jahr, monat):
    d = dt.date(jahr, monat, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)

def berlin_offset(utc):
    """Offset Europe/Berlin für einen UTC-Zeitpunkt (EU-Regel: Sommerzeit ab letztem So. im März 01:00 UTC
    bis letztem So. im Oktober 01:00 UTC)."""
    j = utc.year
    beginn = dt.datetime.combine(_letzter_sonntag(j, 3), dt.time(1), dt.timezone.utc)
    ende = dt.datetime.combine(_letzter_sonntag(j, 10), dt.time(1), dt.timezone.utc)
    return dt.timedelta(hours=2 if beginn <= utc < ende else 1)

def lokal_mitternacht_utc(tag):
    """UTC-Zeitpunkt von 00:00 Uhr Berliner Zeit am gegebenen Tag."""
    probe = dt.datetime.combine(tag, dt.time(), dt.timezone.utc)
    return probe - berlin_offset(probe - dt.timedelta(hours=1))

def lokales_datum(utc):
    return (utc + berlin_offset(utc)).date()


# ---------- Ecowitt-Export (xlsx ohne openpyxl lesen) ----------
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

def xlsx_zeilen(pfad):
    z = zipfile.ZipFile(pfad)
    ss = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(_NS + "si"):
            ss.append("".join(t.text or "" for t in si.iter(_NS + "t")))
    zeilen = []
    for row in ET.fromstring(z.read("xl/worksheets/sheet1.xml")).iter(_NS + "row"):
        werte = {}
        for c in row.iter(_NS + "c"):
            spalte = re.match(r"[A-Z]+", c.get("r")).group()
            idx = sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(spalte))) - 1
            v, t = c.find(_NS + "v"), c.get("t")
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(_NS + "t"))
            elif v is None:
                val = None
            else:
                val = ss[int(v.text)] if t == "s" else v.text
            werte[idx] = val
        zeilen.append([werte.get(i) for i in range(max(werte) + 1)] if werte else [])
    return zeilen

def ecowitt_tage(ordner):
    tage = {}
    for f in sorted(glob.glob(os.path.join(ordner, "*.xlsx"))):
        z = xlsx_zeilen(f)
        kopf = z[1]
        def spalte(name, gruppe_ab=0):
            for i in range(gruppe_ab, len(kopf)):
                if kopf[i] and kopf[i].startswith(name):
                    return i
            raise ValueError(f"{f}: Spalte {name} fehlt")
        i_tavg, i_tmin, i_tmax = 1, 2, 3   # Gruppe "Outdoor" (Indoor hat dieselben Namen weiter rechts)
        assert kopf[i_tavg].startswith("Temperature(") and kopf[i_tmin].startswith("Temperature Low") \
            and kopf[i_tmax].startswith("Temperature High"), f"{f}: unerwartete Spalten"
        i_regen, i_boe = spalte("Daily(mm)"), spalte("Wind Gust(km/h)")
        for r in z[2:]:
            if not r or not r[0]:
                continue
            tag = dt.date.fromisoformat(r[0][:10])
            tage[tag] = dict(tavg=float(r[i_tavg]), tmin=float(r[i_tmin]), tmax=float(r[i_tmax]),
                             regen=float(r[i_regen]), boe=float(r[i_boe]))
    return tage


# ---------- Influx lesend per SSH ----------
ORG = None   # Influx-Organisation, wird per --org gesetzt

def flux(ssh, query):
    with tempfile.NamedTemporaryFile("w", suffix=".flux", delete=False, encoding="utf-8") as tf:
        tf.write(query)
        lokal = tf.name
    remote = "/tmp/wetter_monat_backfill.flux"
    try:
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", lokal, f"{ssh}:{remote}"], check=True)
        cmd = (f'curl -s -f -X POST "localhost:8086/api/v2/query?org={ORG}" '
               f'-H "Authorization: Token $(cat ~/.influx-read)" -H "Content-Type: application/vnd.flux" '
               f'-H "Accept: application/csv" --data-binary @{remote}; rc=$?; rm -f {remote}; exit $rc')
        out = subprocess.run(["ssh", "-o", "BatchMode=yes", ssh, cmd], check=True, capture_output=True)
    finally:
        os.unlink(lokal)
    rows = []
    for r in csv.DictReader(io.StringIO(out.stdout.decode("utf-8"))):
        if r.get("_value") not in (None, "", "_value"):
            rows.append(r)
    return rows

def utc(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))

def influx_tage(ssh, von, bis):
    """Tageswerte aus den Rohdaten für [von, bis) (lokale Tage)."""
    start = lokal_mitternacht_utc(von).strftime("%Y-%m-%dT%H:%M:%SZ")
    stop = lokal_mitternacht_utc(bis).strftime("%Y-%m-%dT%H:%M:%SZ")
    kopf = (f'from(bucket: "iobroker") |> range(start: {start}, stop: {stop}) '
            f'|> filter(fn: (r) => r._measurement == "wetterstation" and r._field == ')
    temp = flux(ssh, kopf + '"Aussentemperatur") |> keep(columns: ["_time","_value"])')
    wind = flux(ssh, kopf + '"Wind_max") |> keep(columns: ["_time","_value"])')
    regen = flux(ssh, kopf + '"Regen_Tag") |> keep(columns: ["_time","_value"])')

    tage = {}
    def tag_von(r):
        return lokales_datum(utc(r["_time"]))

    # Temperatur: Min/Max + zeitgewichteter Durchschnitt; letzter Wert gilt bis 23:59:59 (wie Hauptscript)
    nach_tag = {}
    for r in temp:
        nach_tag.setdefault(tag_von(r), []).append((utc(r["_time"]), float(r["_value"])))
    for tag, pkt in nach_tag.items():
        pkt.sort()
        ende = lokal_mitternacht_utc(tag + dt.timedelta(days=1)) - dt.timedelta(seconds=1)
        summe = dauer = 0.0
        for i, (t, v) in enumerate(pkt):
            bis_t = pkt[i + 1][0] if i + 1 < len(pkt) else ende
            d = (bis_t - t).total_seconds()
            summe += v * d
            dauer += d
        werte = [v for _, v in pkt]
        # größte Datenlücke des Tages in Stunden (inkl. Mitternacht -> erster Wert, letzter Wert -> Mitternacht)
        zeiten = [lokal_mitternacht_utc(tag)] + [t for t, _ in pkt] + [ende]
        luecke = max((b - a).total_seconds() for a, b in zip(zeiten, zeiten[1:])) / 3600
        tage[tag] = dict(tmin=min(werte), tmax=max(werte), tavg=round(summe / dauer, 2), n=len(pkt),
                         luecke=round(luecke, 1))

    for r in wind:
        t = tage.get(tag_von(r))
        if t is not None:
            t["boe"] = max(t.get("boe", 0.0), float(r["_value"]))

    # Regen: letzter Regen_Tag-Wert des Tages, ab 00:01:12 (Rest vom Vortag vor dem Zähler-Reset ignorieren)
    for r in sorted(regen, key=lambda r: r["_time"]):
        zeit = utc(r["_time"])
        tag = lokales_datum(zeit)
        if zeit < lokal_mitternacht_utc(tag) + dt.timedelta(seconds=72):
            continue
        if tag in tage:
            tage[tag]["regen"] = float(r["_value"])
    return tage


# ---------- Monatswerte aus Tageswerten ----------
def monat_aus_tagen(tage):
    """tage: Liste von dicts mit tmin, tmax, tavg, boe, regen (regen None = kein Regenwert)."""
    zaehl = lambda bed: float(sum(1 for t in tage if bed(t)))
    regen = [t["regen"] for t in tage if t["regen"] is not None]
    return {
        "Temperatur_Tiefstwert": min(t["tmin"] for t in tage),
        "Temperatur_Hoechstwert": max(t["tmax"] for t in tage),
        "Temperatur_Durchschnitt": round(sum(t["tavg"] for t in tage) / len(tage), 2),
        "Windboee_Max": max(t["boe"] for t in tage),
        "RegenmengeMonat": round(sum(regen), 2),
        "RegenmengeTag": max(regen) if regen else 0.0,
        "Regentage": zaehl(lambda t: t["regen"] is not None and t["regen"] >= 0.1),
        "warmeTage": zaehl(lambda t: t["tmax"] > 20),
        "Sommertage": zaehl(lambda t: t["tmax"] > 25),
        "heisseTage": zaehl(lambda t: t["tmax"] > 30),
        "Frosttage": zaehl(lambda t: t["tmin"] < 0),
        "kalteTage": zaehl(lambda t: t["tmax"] < 10),
        "Eistage": zaehl(lambda t: t["tmax"] < 0),
        "sehrkalteTage": zaehl(lambda t: t["tmin"] < -10),
        "Wuestentage": zaehl(lambda t: t["tmax"] >= 35),
        "Tropennaechte": zaehl(lambda t: t["tmin"] >= 20),
    }

def tag_wert(tag, eco, inf):
    """Tageswerte eines Tages (dict mit tmin, tmax, tavg, boe, regen) oder None, wenn keine Daten."""
    if tag >= INFLUX_START:
        t = inf.get(tag)
        if t is None:
            return None
        t = dict(t)
        t["regen"] = t.get("regen", 0.0) if tag >= INFLUX_REGEN else (eco[tag]["regen"] if tag in eco else None)
        t.setdefault("boe", 0.0)
        return t
    return dict(eco[tag]) if tag in eco else None

def monate(eco, inf, bis):
    """Alle Monate ab Juni 2023 bis vor `bis` (Monatserster)."""
    ergebnis, hinweise = {}, []
    erster = dt.date(2023, 6, 1)
    while erster < bis:
        jahr, monat = erster.year, erster.month
        tag = erster
        tage = []
        while tag.month == monat:
            t = tag_wert(tag, eco, inf)
            if t is not None:
                tage.append(t)
            elif tag >= INFLUX_START:
                hinweise.append(f"{tag}: keine Influx-Temperatur -> Tag fehlt")
            tag += dt.timedelta(days=1)
        naechster = dt.date(jahr + monat // 12, monat % 12 + 1, 1)
        werte = monat_aus_tagen(tage)
        soll = (naechster - erster).days
        if len(tage) < soll:
            werte["Teilmonat"] = 1.0
            hinweise.append(f"{MONATE[monat-1]} {jahr}: nur {len(tage)} von {soll} Tagen -> Teilmonat=1")
        ergebnis[(jahr, monat)] = werte
        erster = naechster
    return ergebnis, hinweise


# ---------- alte Monatsstatistik (nur zum Vergleich) ----------
def monate_alt(ssh, bis_jahr):
    ergebnis = {}
    for jahr in range(2024, bis_jahr + 1):
        rows = flux(ssh, f'from(bucket: "iobroker") |> range(start: 2020-01-01T00:00:00Z) '
                         f'|> filter(fn: (r) => r._measurement == "wetterstatistik_{jahr}") '
                         f'|> last() |> keep(columns: ["_field","_value"])')
        muster = re.compile(r"^(%s)_([A-Za-zä]+)_%d$" % ("|".join(FELDER), jahr))
        for r in rows:
            m = muster.match(r["_field"])
            if not m:
                continue
            name = MONATS_ALIAS.get(m.group(2), m.group(2))
            if name not in MONATE:
                continue
            ergebnis.setdefault((jahr, MONATE.index(name) + 1), {})[m.group(1)] = float(r["_value"])
    return ergebnis


# Feldnamen wetter_tag (wie Wetter_aktuell_Monat_Jahr.js / Ausfall_Nachholen.js)
TAG_FELDER = [("tavg", "Temperatur_Durchschnitt"), ("tmin", "Temperatur_Tiefstwert"),
              ("tmax", "Temperatur_Hoechstwert"), ("regen", "Regenmenge"), ("boe", "Windboee_Max")]
TEILTAG_LUECKE_H = 3    # größte Datenlücke ab der ein Tag als Teiltag markiert wird (Rekorde ignorieren ihn)

def tag_zeile(tag, t):
    ns = int(lokal_mitternacht_utc(tag).timestamp()) * 1_000_000_000
    felder = [f"{feld}={round(t[k], 2):g}" for k, feld in TAG_FELDER if t.get(k) is not None]
    if t.get("luecke", 0) >= TEILTAG_LUECKE_H:
        felder.append("Teiltag=1")
    return f"wetter_tag {','.join(felder)} {ns}"

def zeile(jahr, monat, werte):
    ts = lokal_mitternacht_utc(dt.date(jahr, monat, 1))
    ns = int(ts.timestamp()) * 1_000_000_000
    felder = ",".join(f"{k}={werte[k]:g}" for k in FELDER + ["Teilmonat"] if k in werte)
    return f"wetter_monat {felder} {ns}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ssh", required=True, help="SSH-Ziel des Pi, z. B. user@host")
    ap.add_argument("--org", required=True, help="InfluxDB-Organisation")
    ap.add_argument("--ecowitt", required=True, help="Ordner mit den Ecowitt-Exporten (xlsx)")
    ap.add_argument("--out", required=True, help="Ausgabedatei (Line Protocol)")
    ap.add_argument("--bis", help="erster NICHT berechneter Monat, JJJJ-MM (Standard: aktueller Monat)")
    ap.add_argument("--vergleich", action="store_true", help="alte Monatsstatistik daneben ausgeben")
    ap.add_argument("--json", help="optional: Monatswerte zusätzlich als JSON")
    ap.add_argument("--tage-out", help="optional: Tageswerte (Measurement wetter_tag) als Line Protocol")
    ap.add_argument("--tage-bis", help="erster NICHT ausgegebener Tag, JJJJ-MM-TT (Standard: heute)")
    a = ap.parse_args()
    global ORG
    ORG = a.org

    heute = dt.date.today()
    bis = dt.date.fromisoformat(a.bis + "-01") if a.bis else dt.date(heute.year, heute.month, 1)
    eco = ecowitt_tage(a.ecowitt)
    inf = {}
    tage_bis = dt.date.fromisoformat(a.tage_bis) if a.tage_bis else heute
    inf_bis = max(bis, tage_bis) if a.tage_out else bis
    jahr = INFLUX_START.year
    while dt.date(jahr, 1, 1) < inf_bis:         # jahresweise abfragen (Datenmenge)
        inf.update(influx_tage(a.ssh, max(INFLUX_START, dt.date(jahr, 1, 1)), min(inf_bis, dt.date(jahr + 1, 1, 1))))
        jahr += 1

    # Plausibilität Regen: Tage, die in beiden Quellen vorhanden sind
    vergleich = [(t, eco[t]["regen"], inf[t].get("regen", 0.0)) for t in sorted(eco)
                 if t >= INFLUX_REGEN and t in inf]
    if vergleich:
        print("Regen-Vergleich Ecowitt / Influx (Überlappung):")
        for t, e, i in vergleich:
            print(f"  {t}  {e:6.1f} / {i:6.1f}" + ("   <-- Abweichung" if abs(e - i) > 0.5 else ""))

    ergebnis, hinweise = monate(eco, inf, bis)
    if a.vergleich:
        alt = monate_alt(a.ssh, bis.year)
        print("\nMonat    | Regen neu/alt | Regentage | Ø-Temp | warm | Sommer | Frost | kalt")
        for (j, m), n in sorted(ergebnis.items()):
            o = alt.get((j, m))
            if not o:
                continue
            f = lambda k: f"{n[k]:g}/{o.get(k, float('nan')):g}"
            print(f"{j}-{m:02d}  | {f('RegenmengeMonat')} | {f('Regentage')} | {f('Temperatur_Durchschnitt')} | "
                  f"{f('warmeTage')} | {f('Sommertage')} | {f('Frosttage')} | {f('kalteTage')}")

    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        for (jahr, monat) in sorted(ergebnis):
            f.write(zeile(jahr, monat, ergebnis[(jahr, monat)]) + "\n")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({f"{j}-{m:02d}": v for (j, m), v in sorted(ergebnis.items())}, f, ensure_ascii=False, indent=1)

    print(f"\n{len(ergebnis)} Monate -> {a.out}")
    if a.tage_out:
        n, teiltage = 0, []
        with open(a.tage_out, "w", encoding="utf-8", newline="\n") as f:
            tag = dt.date(2023, 6, 3)
            while tag < tage_bis:
                t = tag_wert(tag, eco, inf)
                if t is not None:
                    f.write(tag_zeile(tag, t) + "\n")
                    n += 1
                    if t.get("luecke", 0) >= TEILTAG_LUECKE_H:
                        teiltage.append(f"{tag} (Lücke {t['luecke']} h, {t['n']} Werte, "
                                        f"min {t['tmin']:g} / max {t['tmax']:g} / Ø {t['tavg']:g})")
                tag += dt.timedelta(days=1)
        print(f"{n} Tage -> {a.tage_out}")
        for x in teiltage:
            print("Teiltag:", x)
    for h in hinweise:
        print("Hinweis:", h)


if __name__ == "__main__":
    main()
