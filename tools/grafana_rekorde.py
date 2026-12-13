"""
Erzeugt das Grafana-Dashboard "Wetter-Rekorde" (eigenständiges Dashboard, Import über Dashboards -> New -> Import).

Datenbasis:
  wetter_tag    ein Punkt pro Tag (Tagesrekorde mit Datum, Top 10, Perioden, Monatsrekorde je Kalendermonat)
                Tage mit Teiltag=1 (große Datenlücke) werden nur dort ignoriert, wo die Lücke den Rekord verfälschen
                kann (Tagesmittel, wärmste Nacht, kältester Höchstwert). Gemessene Höchst-/Tiefstwerte, Regen und
                Böen eines Teiltags sind echte Messwerte und zählen.
  wetter_monat  ein Punkt pro Monat (Monats- und Jahresrekorde, Jahresvergleich)
  weather_monthly_running  laufender Monat im Jahresvergleich (wie im Bereich "Jahresstatistik")

Variable $zeitraum: "alle" oder ein Jahr. Rekordtabelle und Top 10 richten sich danach,
Monatsrekorde je Kalendermonat und Jahresvergleich zeigen immer alle Jahre.

Aufruf:
  python -I tools/grafana_rekorde.py grafana/Wetter-Rekorde.json
"""
import json, sys
sys.stdout.reconfigure(encoding="utf-8")

DS = {"type": "influxdb", "uid": "b1593f92-ab1f-413e-8786-af6f05295e55"}
UID = "wetter-rekorde"

KOPF = """import "date"
import "math"
import "strings"
import "timezone"
option location = timezone.location(name: "Europe/Berlin")
alle = "${zeitraum}" == "alle"
start = if alle then 2023-01-01T00:00:00Z else date.truncate(t: time(v: (if alle then "2023" else "${zeitraum}") + "-07-01T00:00:00Z"), unit: 1y)
stop = if alle then now() else date.add(d: 1y, to: start)
monate = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
pad = (n) => if n < 10 then "0" + string(v: n) else string(v: n)
tagStr = (t) => pad(n: date.monthDay(t: t)) + "." + pad(n: date.month(t: t)) + "." + string(v: date.year(t: t))
monatStr = (t) => monate[date.month(t: t) - 1] + " " + string(v: date.year(t: t))
zahl = (v, d) => strings.replaceAll(v: string(v: math.round(x: v * d) / d), t: ".", u: ",")
"""

# Tageswerte (wird für Tests ersetzt)
TAG_QUELLE = """tagAlle = from(bucket: "iobroker")
  |> range(start: start, stop: stop)
  |> filter(fn: (r) => r._measurement == "wetter_tag")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> group()
  |> sort(columns: ["_time"])
"""
TAG_FILTER = """tag = tagAlle |> filter(fn: (r) => not exists r.Teiltag or r.Teiltag != 1.0)
"""

MONAT_QUELLE = """tagNs = 86400000000000
mon = from(bucket: "iobroker")
  |> range(start: start, stop: stop)
  |> filter(fn: (r) => r._measurement == "wetter_monat")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> group()
  |> sort(columns: ["_time"])
  |> map(fn: (r) => ({r with tage: float(v: (int(v: date.add(d: 1mo, to: r._time)) - int(v: r._time) + tagNs / 2) / tagNs)}))
monVoll = mon |> filter(fn: (r) => not exists r.Teilmonat or r.Teilmonat != 1.0)
"""

# ---------- Rekordtabelle ----------
# Tagesrekorde: (Name, Feld, max/min, Einheit, Nachkommastellen, Teiltage ausschließen)
TAG_REKORDE = [
    ("Höchste Temperatur", "Temperatur_Hoechstwert", "max", "°C", 10, False),
    ("Wärmster Tag (Tagesmittel)", "Temperatur_Durchschnitt", "max", "°C", 100, True),
    ("Wärmste Nacht (höchster Tiefstwert)", "Temperatur_Tiefstwert", "max", "°C", 10, True),
    ("Tiefste Temperatur", "Temperatur_Tiefstwert", "min", "°C", 10, False),
    ("Kältester Tag (Tagesmittel)", "Temperatur_Durchschnitt", "min", "°C", 100, True),
    ("Kältester Tag (niedrigster Höchstwert)", "Temperatur_Hoechstwert", "min", "°C", 10, True),
    ("Meister Regen an einem Tag", "Regenmenge", "max", "l/m²", 10, False),
    ("Stärkste Windböe", "Windboee_Max", "max", "km/h", 10, False),
]
# Perioden: (Name, Bedingung je Tag)
PERIODEN = [
    ("Längste Trockenperiode (Tage ohne Regen)", "r.Regenmenge < 0.1"),
    ("Längste Regenperiode (Tage mit Regen in Folge)", "r.Regenmenge >= 0.1"),
    ("Längste Hitzeperiode (Tage über 25 °C in Folge)", "r.Temperatur_Hoechstwert > 25.0"),
    ("Längste Frostperiode (Tage unter 0 °C in Folge)", "r.Temperatur_Tiefstwert < 0.0"),
]
# Monatsrekorde: (Name, Feld, max/min, Einheit, Nachkommastellen, nur vollständige Monate)
MONAT_REKORDE = [
    ("Wärmster Monat", "Temperatur_Durchschnitt", "max", "°C", 100, True),
    ("Kältester Monat", "Temperatur_Durchschnitt", "min", "°C", 100, True),
    ("Nassester Monat", "RegenmengeMonat", "max", "l/m²", 10, False),
    ("Trockenster Monat", "RegenmengeMonat", "min", "l/m²", 10, True),
    ("Meiste Sommertage in einem Monat", "Sommertage", "max", "Tage", 1, False),
    ("Meiste Frosttage in einem Monat", "Frosttage", "max", "Tage", 1, False),
]
# Jahresrekorde (nur bei "alle", nur Jahre mit 12 vollständigen Monaten): (Name, Spalte, max/min, Einheit, Nachkommastellen)
JAHR_REKORDE = [
    ("Wärmstes Jahr", "tmittel", "max", "°C", 100),
    ("Kältestes Jahr", "tmittel", "min", "°C", 100),
    ("Nassestes Jahr", "regen", "max", "l/m²", 10),
    ("Trockenstes Jahr", "regen", "min", "l/m²", 10),
]


def rekord_query():
    q = KOPF + TAG_QUELLE + TAG_FILTER + MONAT_QUELLE
    teile, nr = [], 0
    for name, feld, art, unit, d, ohne_teil in TAG_REKORDE:
        nr += 1
        q += (f'x{nr} = {"tag" if ohne_teil else "tagAlle"} |> filter(fn: (r) => exists r.{feld}) |> {art}(column: "{feld}")\n'
              f'  |> map(fn: (r) => ({{Nr: {nr}, Art: "Tag", Rekord: "{name}", Wert: zahl(v: r.{feld}, d: {d}.0) + " {unit}", '
              f'Datum: tagStr(t: r._time)}}))\n')
        teile.append(f"x{nr}")
    for name, bed in PERIODEN:
        nr += 1
        q += (f'x{nr} = tagAlle |> stateCount(fn: (r) => {bed}, column: "n") |> max(column: "n") |> filter(fn: (r) => r.n > 0)\n'
              f'  |> map(fn: (r) => ({{Nr: {nr}, Art: "Periode", Rekord: "{name}", Wert: string(v: r.n) + (if r.n == 1 then " Tag" else " Tage"), '
              f'Datum: tagStr(t: date.sub(d: duration(v: string(v: r.n - 1) + "d"), from: r._time)) + " – " + tagStr(t: r._time)}}))\n')
        teile.append(f"x{nr}")
    for name, feld, art, unit, d, voll in MONAT_REKORDE:
        nr += 1
        quelle = "monVoll" if voll else "mon"
        q += (f'x{nr} = {quelle} |> filter(fn: (r) => exists r.{feld}) |> {art}(column: "{feld}")\n'
              f'  |> map(fn: (r) => ({{Nr: {nr}, Art: "Monat", Rekord: "{name}", Wert: zahl(v: r.{feld}, d: {d}.0) + " {unit}", '
              f'Datum: monatStr(t: r._time)}}))\n')
        teile.append(f"x{nr}")
    q += """jahre = monVoll
  |> map(fn: (r) => ({jahr: date.year(t: r._time), tage: r.tage, tsum: r.Temperatur_Durchschnitt * r.tage, regen: r.RegenmengeMonat}))
  |> group(columns: ["jahr"])
  |> reduce(identity: {n: 0, tage: 0.0, tsum: 0.0, regen: 0.0},
      fn: (r, accumulator) => ({n: accumulator.n + 1, tage: accumulator.tage + r.tage, tsum: accumulator.tsum + r.tsum, regen: accumulator.regen + r.regen}))
  |> filter(fn: (r) => r.n == 12 and alle)
  |> map(fn: (r) => ({jahr: r.jahr, tmittel: r.tsum / r.tage, regen: r.regen}))
  |> group()
"""
    for name, spalte, art, unit, d in JAHR_REKORDE:
        nr += 1
        q += (f'x{nr} = jahre |> {art}(column: "{spalte}")\n'
              f'  |> map(fn: (r) => ({{Nr: {nr}, Art: "Jahr", Rekord: "{name}", Wert: zahl(v: r.{spalte}, d: {d}.0) + " {unit}", '
              f'Datum: string(v: r.jahr)}}))\n')
        teile.append(f"x{nr}")
    q += f'union(tables: [{", ".join(teile)}])\n  |> group()\n  |> sort(columns: ["Nr"])\n'
    return q


# ---------- Top 10 ----------
def top10_query(feld, desc):
    return (KOPF + TAG_QUELLE +
            f'tagAlle\n  |> filter(fn: (r) => exists r.{feld})\n'
            f'  |> sort(columns: ["{feld}"], desc: {"true" if desc else "false"})\n'
            f'  |> limit(n: 10)\n'
            f'  |> map(fn: (r) => ({{Platz: 1, Datum: tagStr(t: r._time), Wert: r.{feld}}}))\n'
            f'  |> cumulativeSum(columns: ["Platz"])\n')

TOP10 = [
    ("Heißeste Tage", "Temperatur_Hoechstwert", True, "celsius", "red"),
    ("Kälteste Nächte", "Temperatur_Tiefstwert", False, "celsius", "blue"),
    ("Regenreichste Tage", "Regenmenge", True, "suffix: l/m²", "blue"),
    ("Stärkste Böen", "Windboee_Max", True, "velocitykmh", "purple"),
]


# ---------- Monatsrekorde je Kalendermonat (immer alle Jahre) ----------
KOPF_ALLE = KOPF.replace('alle = "${zeitraum}" == "alle"', 'alle = true')

def kalendermonat_tag_query():
    spalten = [("Höchstwert", "Temperatur_Hoechstwert", "max", "°C", 10, False),
               ("Tiefstwert", "Temperatur_Tiefstwert", "min", "°C", 10, False),
               ("wärmste Nacht", "Temperatur_Tiefstwert", "max", "°C", 10, True),
               ("kältester Tag", "Temperatur_Hoechstwert", "min", "°C", 10, True),
               ("max. Regen/Tag", "Regenmenge", "max", "l/m²", 10, False),
               ("max. Böe", "Windboee_Max", "max", "km/h", 10, False)]
    q = (KOPF_ALLE + TAG_QUELLE + TAG_FILTER
         + 'tagM = tag |> map(fn: (r) => ({r with m: date.month(t: r._time)})) |> group(columns: ["m"])\n'
         + 'tagAlleM = tagAlle |> map(fn: (r) => ({r with m: date.month(t: r._time)})) |> group(columns: ["m"])\n')
    teile = []
    for i, (name, feld, art, unit, d, ohne_teil) in enumerate(spalten):
        q += (f'k{i} = {"tagM" if ohne_teil else "tagAlleM"} |> filter(fn: (r) => exists r.{feld}) |> {art}(column: "{feld}")\n'
              f'  |> map(fn: (r) => ({{m: r.m, k: "{i} {name}", v: zahl(v: r.{feld}, d: {d}.0) + " {unit}  (" + tagStr(t: r._time) + ")"}}))\n')
        teile.append(f"k{i}")
    q += (f'union(tables: [{", ".join(teile)}])\n  |> group()\n'
          '  |> pivot(rowKey: ["m"], columnKey: ["k"], valueColumn: "v")\n'
          '  |> sort(columns: ["m"])\n'
          '  |> map(fn: (r) => ({r with Monat: monate[r.m - 1]}))\n')
    return q, [f"{i} {s[0]}" for i, s in enumerate(spalten)]

def kalendermonat_monat_query():
    spalten = [("wärmster", "Temperatur_Durchschnitt", "max", "°C", 100, True),
               ("kältester", "Temperatur_Durchschnitt", "min", "°C", 100, True),
               ("nassester", "RegenmengeMonat", "max", "l/m²", 10, False),
               ("trockenster", "RegenmengeMonat", "min", "l/m²", 10, True)]
    q = KOPF_ALLE + MONAT_QUELLE
    q += 'monM = mon |> map(fn: (r) => ({r with m: date.month(t: r._time)})) |> group(columns: ["m"])\n'
    q += 'monVollM = monVoll |> map(fn: (r) => ({r with m: date.month(t: r._time)})) |> group(columns: ["m"])\n'
    teile = []
    for i, (name, feld, art, unit, d, voll) in enumerate(spalten):
        quelle = "monVollM" if voll else "monM"
        q += (f'k{i} = {quelle} |> {art}(column: "{feld}")\n'
              f'  |> map(fn: (r) => ({{m: r.m, k: "{i} {name}", v: zahl(v: r.{feld}, d: {d}.0) + " {unit}  (" + string(v: date.year(t: r._time)) + ")"}}))\n')
        teile.append(f"k{i}")
    q += (f'union(tables: [{", ".join(teile)}])\n  |> group()\n'
          '  |> pivot(rowKey: ["m"], columnKey: ["k"], valueColumn: "v")\n'
          '  |> sort(columns: ["m"])\n'
          '  |> map(fn: (r) => ({r with Monat: monate[r.m - 1]}))\n')
    return q, [f"{i} {s[0]}" for i, s in enumerate(spalten)]


# ---------- Jahresvergleich (immer alle Jahre, laufendes Jahr inkl. laufendem Monat) ----------
JAHRESVERGLEICH = KOPF_ALLE + MONAT_QUELLE + """lfdStart = date.truncate(t: now(), unit: 1mo)
lfd = from(bucket: "iobroker")
  |> range(start: lfdStart)
  |> filter(fn: (r) => r._measurement == "weather_monthly_running")
  |> last()
  |> filter(fn: (r) => date.monthDay(t: now()) > 1)
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> map(fn: (r) => ({_time: lfdStart, tage: float(v: date.monthDay(t: now()) - 1), teil: 1.0,
      Temperatur_Durchschnitt: r.Temperatur_Durchschnitt, RegenmengeMonat: r.RegenmengeMonat,
      warmeTage: r.WarmeTage, Sommertage: r.Sommertage, heisseTage: r.HeisseTage, Tropennaechte: r.Tropennaechte,
      kalteTage: r.KalteTage, Frosttage: r.Frosttage, Eistage: r.Eistage}))
fertig = mon
  |> map(fn: (r) => ({_time: r._time, tage: r.tage, teil: if exists r.Teilmonat then r.Teilmonat else 0.0,
      Temperatur_Durchschnitt: r.Temperatur_Durchschnitt, RegenmengeMonat: r.RegenmengeMonat,
      warmeTage: r.warmeTage, Sommertage: r.Sommertage, heisseTage: r.heisseTage, Tropennaechte: r.Tropennaechte,
      kalteTage: r.kalteTage, Frosttage: r.Frosttage, Eistage: r.Eistage}))
union(tables: [fertig, lfd])
  |> map(fn: (r) => ({r with jahr: date.year(t: r._time)}))
  |> group(columns: ["jahr"])
  |> reduce(identity: {n: 0, teil: 0.0, tage: 0.0, tsum: 0.0, regen: 0.0, warm: 0.0, sommer: 0.0, heiss: 0.0, tropen: 0.0,
                       kalt: 0.0, frost: 0.0, eis: 0.0},
      fn: (r, accumulator) => ({n: accumulator.n + 1, teil: accumulator.teil + r.teil, tage: accumulator.tage + r.tage,
          tsum: accumulator.tsum + r.Temperatur_Durchschnitt * r.tage, regen: accumulator.regen + r.RegenmengeMonat,
          warm: accumulator.warm + r.warmeTage, sommer: accumulator.sommer + r.Sommertage, heiss: accumulator.heiss + r.heisseTage,
          tropen: accumulator.tropen + r.Tropennaechte, kalt: accumulator.kalt + r.kalteTage, frost: accumulator.frost + r.Frosttage,
          eis: accumulator.eis + r.Eistage}))
  |> group()
  |> sort(columns: ["jahr"])
  |> map(fn: (r) => ({Jahr: string(v: r.jahr) + (if r.n < 12 or r.teil > 0.0 then " *" else ""),
      Jahresmittel: math.round(x: r.tsum / r.tage * 100.0) / 100.0, Niederschlag: math.round(x: r.regen * 10.0) / 10.0,
      "warme Tage": r.warm, Sommertage: r.sommer, "heiße Tage": r.heiss, "Tropennächte": r.tropen,
      "kalte Tage": r.kalt, Frosttage: r.frost, Eistage: r.eis}))
"""

VAR_QUERY = """import "date"
import "array"
import "timezone"
option location = timezone.location(name: "Europe/Berlin")
jahre = from(bucket: "iobroker")
  |> range(start: 2020-01-01T00:00:00Z)
  |> filter(fn: (r) => r._measurement == "wetter_monat" and r._field == "RegenmengeMonat")
  |> map(fn: (r) => ({_value: string(v: date.year(t: r._time))}))
union(tables: [jahre, array.from(rows: [{_value: string(v: date.year(t: now()))}, {_value: "alle"}])])
  |> group()
  |> distinct(column: "_value")
  |> sort(columns: ["_value"], desc: true)
"""


# ---------- Panels ----------
def tabelle(pid, titel, query, x, y, w, h, spalten, beschreibung="", breiten=None, overrides=None):
    ov = list(overrides or [])
    for name, breite in (breiten or {}).items():
        ov.append({"matcher": {"id": "byName", "options": name}, "properties": [{"id": "custom.width", "value": breite}]})
    return {
        "datasource": DS, "id": pid, "type": "table", "title": titel, "description": beschreibung,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": {"custom": {"align": "center", "cellOptions": {"type": "auto"}, "inspect": False},
                                     "mappings": [], "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]}},
                        "overrides": ov},
        "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False, "reducer": ["sum"], "countRows": False, "fields": ""}},
        "transformations": [{"id": "organize", "options": {
            "excludeByName": {}, "includeByName": {s: True for s, _ in spalten},
            "indexByName": {s: i for i, (s, _) in enumerate(spalten)},
            "renameByName": {s: n for s, n in spalten if n}}}],
        "targets": [{"datasource": DS, "refId": "A", "query": query}],
    }


def balken(pid, titel, felder, x, y, w, h, unit, farben, beschreibung="", dez=0, temp=False, breite=0.7, achse_max=None):
    overrides = [{"matcher": {"id": "byName", "options": f}, "properties": [
        {"id": "color", "value": {"mode": "fixed", "fixedColor": c}},
        {"id": "unit", "value": unit}, {"id": "decimals", "value": dez}]} for f, c in zip(felder, farben)]
    defaults = {"color": {"mode": "fixed", "fixedColor": farben[0]},
                "custom": {"fillOpacity": 80, "gradientMode": "hue", "lineWidth": 1, "axisPlacement": "auto",
                           "hideFrom": {"legend": False, "tooltip": False, "viz": False}},
                "mappings": [],
                "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]}}
    defaults["custom"]["axisSoftMin"] = 0
    if achse_max is not None:
        defaults["custom"]["axisSoftMax"] = achse_max   # Luft über den Balken für die Wertanzeige
    if len(felder) == 1:
        defaults["custom"]["gradientMode"] = "none"
    return {
        "datasource": DS, "id": pid, "type": "barchart", "title": titel, "description": beschreibung,
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": defaults, "overrides": overrides},
        "options": {"barRadius": 0.1, "barWidth": breite, "groupWidth": 0.7, "fullHighlight": False,
                    "legend": {"showLegend": len(felder) > 1, "displayMode": "list", "placement": "bottom", "calcs": []},
                    "orientation": "vertical", "showValue": "always", "stacking": "none",
                    "tooltip": {"mode": "multi", "sort": "none", "hideZeros": False},
                    "xField": "Jahr", "xTickLabelRotation": 0, "xTickLabelSpacing": 0},
        "transformations": [{"id": "organize", "options": {
            "excludeByName": {}, "includeByName": {f: True for f in ["Jahr"] + felder},
            "indexByName": {f: i for i, f in enumerate(["Jahr"] + felder)}, "renameByName": {}}}],
        "targets": [{"datasource": DS, "refId": "A", "query": JAHRESVERGLEICH}],
    }


def dashboard():
    panels, pid, y = [], 0, 0

    def row(titel):
        nonlocal pid, y
        pid += 1
        panels.append({"type": "row", "id": pid, "title": titel, "collapsed": False, "panels": [],
                       "gridPos": {"h": 1, "w": 24, "x": 0, "y": y}})
        y += 1

    row("Rekorde")
    pid += 1
    panels.append(tabelle(pid, "Rekordwerte – ${zeitraum}", rekord_query(), 0, y, 14, 26,
                          [("Art", ""), ("Rekord", ""), ("Wert", ""), ("Datum", "")],
                          "Tagesmittel, wärmste Nacht und kältester Höchstwert ohne Teiltage (Datenlücke ≥ 3 h). Perioden: aufeinanderfolgende Tage. "
                          "Monatsrekorde aus abgeschlossenen Monaten (Ø und trockenster Monat nur vollständige Monate). "
                          "Jahresrekorde nur bei „alle“ und nur vollständige Jahre. Bei Gleichstand zählt das erste Auftreten.",
                          breiten={"Art": 80, "Wert": 110},
                          overrides=[{"matcher": {"id": "byName", "options": "Rekord"},
                                      "properties": [{"id": "custom.align", "value": "left"}]}]))
    # Top 10 rechts daneben (2 x 2)
    for i, (titel, feld, desc, unit, farbe) in enumerate(TOP10):
        pid += 1
        panels.append(tabelle(pid, f"{titel} – ${{zeitraum}}", top10_query(feld, desc), 14 + (i % 2) * 5, y + (i // 2) * 13, 5, 13,
                              [("Platz", "#"), ("Datum", ""), ("Wert", "")],
                              breiten={"Platz": 36},
                              overrides=[{"matcher": {"id": "byName", "options": "Wert"}, "properties": [
                                  {"id": "unit", "value": unit}, {"id": "decimals", "value": 1},
                                  {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                                  {"id": "color", "value": {"mode": "fixed", "fixedColor": farbe}}]}]))
    y += 26

    row("Monatsrekorde je Kalendermonat (alle Jahre)")
    q, sp = kalendermonat_tag_query()
    pid += 1
    panels.append(tabelle(pid, "Tageswerte je Kalendermonat", q, 0, y, 14, 14, [("Monat", "")] + [(s, s.split(" ", 1)[1]) for s in sp],
                          "Extremwerte aller Tage des jeweiligen Kalendermonats über alle Jahre, mit Datum. Wärmste Nacht / kältester Tag ohne Teiltage."))
    q, sp = kalendermonat_monat_query()
    pid += 1
    panels.append(tabelle(pid, "Monatswerte je Kalendermonat", q, 14, y, 10, 14, [("Monat", "")] + [(s, s.split(" ", 1)[1]) for s in sp],
                          "Wärmster/kältester Monat (Ø) und nassester/trockenster Monat je Kalendermonat, mit Jahr. "
                          "Ø und trockenster nur vollständige Monate."))
    y += 14

    row("Jahresvergleich")
    hinweis = "* = unvollständiges Jahr (Stationsstart 06.2023 bzw. laufendes Jahr inkl. laufendem Monat)"
    pid += 1; panels.append(balken(pid, "Jahresmittel", ["Jahresmittel"], 0, y, 12, 8, "celsius", ["orange"], hinweis, dez=2, temp=True,
                                   breite=0.35, achse_max=16))
    pid += 1; panels.append(balken(pid, "Niederschlag", ["Niederschlag"], 12, y, 12, 8, "suffix: l/m²", ["blue"], hinweis,
                                   breite=0.35, achse_max=1000))
    y += 8
    pid += 1; panels.append(balken(pid, "Warme Kenntage", ["warme Tage", "Sommertage", "heiße Tage", "Tropennächte"], 0, y, 12, 9,
                                   "none", ["yellow", "orange", "red", "dark-orange"], hinweis))
    pid += 1; panels.append(balken(pid, "Kalte Kenntage", ["kalte Tage", "Frosttage", "Eistage"], 12, y, 12, 9,
                                   "none", ["light-blue", "blue", "dark-blue"], hinweis))

    var = {"name": "zeitraum", "label": "Zeitraum", "type": "query", "datasource": DS,
           "query": VAR_QUERY, "definition": VAR_QUERY, "refresh": 1, "sort": 0,
           "includeAll": False, "multi": False, "hide": 0, "options": [], "regex": "",
           "current": {"selected": True, "text": "alle", "value": "alle"}}
    return {
        "uid": UID, "title": "Wetter-Rekorde", "tags": ["wetter"], "editable": True, "graphTooltip": 0,
        "timezone": "browser", "schemaVersion": 41, "version": 1, "refresh": "",
        "time": {"from": "now-1y", "to": "now"}, "timepicker": {"hidden": True},
        "templating": {"list": [var]}, "annotations": {"list": []}, "links": [],
        "panels": panels,
    }


def main():
    ziel = sys.argv[1]
    with open(ziel, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dashboard(), f, ensure_ascii=False, indent=2)
    print(f"-> {ziel}")


if __name__ == "__main__":
    main()
