"""
Baut in das exportierte Grafana-Dashboard einen Bereich "Jahresstatistik" mit Jahres-Auswahl ($jahr) ein.

Datenbasis: Measurement `wetter_monat` (ein Punkt pro Monat) + für den laufenden Monat der letzte Wert aus
`weather_monthly_running` (Beschriftung "(lfd.)"). Neue Jahre erscheinen automatisch im Dropdown.

Aufruf:
  python -I tools/grafana_jahresstatistik.py <export.json> <ausgabe.json>

Ein bereits vorhandener Bereich "Jahresstatistik" (erkannt am Row-Titel) wird ersetzt, alles andere bleibt.
"""
import json, sys
sys.stdout.reconfigure(encoding="utf-8")

ROW_TITEL = "Jahresstatistik"

KOPF = """import "date"
import "timezone"
option location = timezone.location(name: "Europe/Berlin")
start = date.truncate(t: time(v: "${jahr}-07-01T00:00:00Z"), unit: 1y)
stop = date.add(d: 1y, to: start)
lfdStart = date.truncate(t: now(), unit: 1mo)
"""

# Balkendiagramm: ein Wert pro Monat (abgeschlossene Monate + laufender Monat)
BALKEN_QUERY = """monate = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
fertig = from(bucket: "iobroker")
  |> range(start: start, stop: stop)
  |> filter(fn: (r) => r._measurement == "wetter_monat" and r._field == "{feld}")
  |> map(fn: (r) => ({{_time: r._time, _value: r._value, lfd: false}}))
lfd = from(bucket: "iobroker")
  |> range(start: lfdStart)
  |> filter(fn: (r) => r._measurement == "weather_monthly_running" and r._field == "{lfd_feld}")
  |> last()
  |> filter(fn: (r) => date.monthDay(t: now()) > 1 and r._time >= start and r._time < stop)
  |> map(fn: (r) => ({{_time: lfdStart, _value: r._value, lfd: true}}))
union(tables: [fertig, lfd])
  |> group()
  |> sort(columns: ["_time"])
  |> map(fn: (r) => ({{Monat: monate[date.month(t: r._time) - 1] + (if r.lfd then " (lfd.)" else ""), Wert: r._value}}))
"""

# Jahreszusammenfassung aus den Monatswerten
JAHR_QUERY = KOPF + """tagNs = 86400000000000
fertig = from(bucket: "iobroker")
  |> range(start: start, stop: stop)
  |> filter(fn: (r) => r._measurement == "wetter_monat")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> map(fn: (r) => ({r with tage: float(v: (int(v: date.add(d: 1mo, to: r._time)) - int(v: r._time) + tagNs / 2) / tagNs)}))
lfd = from(bucket: "iobroker")
  |> range(start: lfdStart)
  |> filter(fn: (r) => r._measurement == "weather_monthly_running")
  |> last()
  |> filter(fn: (r) => date.monthDay(t: now()) > 1 and r._time >= start and r._time < stop)
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> map(fn: (r) => ({_time: lfdStart, tage: float(v: date.monthDay(t: now()) - 1),
      Temperatur_Durchschnitt: r.Temperatur_Durchschnitt, Temperatur_Hoechstwert: r.Temperatur_Max, Temperatur_Tiefstwert: r.Temperatur_Min,
      RegenmengeMonat: r.RegenmengeMonat, RegenmengeTag: r.MaxRegenmengeTag, Regentage: r.Regentage, Windboee_Max: r.Windboee_Max,
      warmeTage: r.WarmeTage, Sommertage: r.Sommertage, heisseTage: r.HeisseTage, Wuestentage: r.Wuestentage, Tropennaechte: r.Tropennaechte,
      kalteTage: r.KalteTage, Frosttage: r.Frosttage, Eistage: r.Eistage, sehrkalteTage: r.SehrKalteTage}))
union(tables: [fertig, lfd])
  |> group()
  |> reduce(
      identity: {tage: 0.0, tsum: 0.0, tmax: -100.0, tmin: 100.0, regen: 0.0, regenTag: 0.0, regenMonat: 0.0, regentage: 0.0, boe: 0.0,
                 warm: 0.0, sommer: 0.0, heiss: 0.0, wueste: 0.0, tropen: 0.0, kalt: 0.0, frost: 0.0, eis: 0.0, sehrkalt: 0.0},
      fn: (r, accumulator) => ({
          tage: accumulator.tage + r.tage,
          tsum: accumulator.tsum + r.Temperatur_Durchschnitt * r.tage,
          tmax: if r.Temperatur_Hoechstwert > accumulator.tmax then r.Temperatur_Hoechstwert else accumulator.tmax,
          tmin: if r.Temperatur_Tiefstwert < accumulator.tmin then r.Temperatur_Tiefstwert else accumulator.tmin,
          regen: accumulator.regen + r.RegenmengeMonat,
          regenTag: if r.RegenmengeTag > accumulator.regenTag then r.RegenmengeTag else accumulator.regenTag,
          regenMonat: if r.RegenmengeMonat > accumulator.regenMonat then r.RegenmengeMonat else accumulator.regenMonat,
          regentage: accumulator.regentage + r.Regentage,
          boe: if r.Windboee_Max > accumulator.boe then r.Windboee_Max else accumulator.boe,
          warm: accumulator.warm + r.warmeTage, sommer: accumulator.sommer + r.Sommertage, heiss: accumulator.heiss + r.heisseTage,
          wueste: accumulator.wueste + r.Wuestentage, tropen: accumulator.tropen + r.Tropennaechte, kalt: accumulator.kalt + r.kalteTage,
          frost: accumulator.frost + r.Frosttage, eis: accumulator.eis + r.Eistage, sehrkalt: accumulator.sehrkalt + r.sehrkalteTage}))
  |> map(fn: (r) => ({r with tmittel: if r.tage > 0.0 then r.tsum / r.tage else 0.0}))
  |> drop(columns: ["tsum", "tage"])
"""

VAR_QUERY = """import "date"
import "array"
import "timezone"
option location = timezone.location(name: "Europe/Berlin")
jahre = from(bucket: "iobroker")
  |> range(start: 2020-01-01T00:00:00Z)
  |> filter(fn: (r) => r._measurement == "wetter_monat" and r._field == "RegenmengeMonat")
  |> map(fn: (r) => ({_value: string(v: date.year(t: r._time))}))
union(tables: [jahre, array.from(rows: [{_value: string(v: date.year(t: now()))}])])
  |> group()
  |> distinct(column: "_value")
  |> sort(columns: ["_value"], desc: true)
"""

# Temperatur-Farben: feste Stufen (gleiche Temperatur = gleiche Farbe in allen Diagrammen und Jahren),
# unabhängig von der Achse
TEMP_STUFEN = [(None, "dark-blue"), (-10, "blue"), (-5, "light-blue"), (0, "super-light-blue"), (5, "super-light-yellow"),
               (10, "light-yellow"), (15, "yellow"), (20, "orange"), (25, "dark-orange"), (30, "red"), (35, "dark-red")]
def TEMP(achse_min, achse_max):
    """Temperatur-Diagramm; Achse weich von achse_min bis achse_max (wächst mit, wenn Werte darüber liegen)."""
    return ("temp", achse_min, achse_max)
REGEN = "l/m²"

# (Titel, Feld wetter_monat, Feld weather_monthly_running, Einheit, Farbe, Beschreibung)
BALKEN = [
    ("Ø Temperatur", "Temperatur_Durchschnitt", "Temperatur_Durchschnitt", "celsius", TEMP(-5, 25), "Mittel der Tagesdurchschnitte (zeitgewichtet)"),
    ("Niederschlag", "RegenmengeMonat", "RegenmengeMonat", REGEN, "blue", "Regenmenge im Monat"),
    ("Höchstwert", "Temperatur_Hoechstwert", "Temperatur_Max", "celsius", TEMP(-5, 40), "Höchste Temperatur im Monat"),
    ("Tiefstwert", "Temperatur_Tiefstwert", "Temperatur_Min", "celsius", TEMP(-15, 20), "Tiefste Temperatur im Monat"),
    ("Größte Regenmenge an einem Tag", "RegenmengeTag", "MaxRegenmengeTag", REGEN, "dark-blue", ""),
    ("Regentage", "Regentage", "Regentage", "none", "light-blue", "Tage mit mindestens 0,1 l/m²"),
    ("Maximale Windböe", "Windboee_Max", "Windboee_Max", "velocitykmh", "purple", ""),
    ("warme Tage", "warmeTage", "WarmeTage", "none", "yellow", "Höchsttemperatur über 20 °C"),
    ("Sommertage", "Sommertage", "Sommertage", "none", "orange", "Höchsttemperatur über 25 °C"),
    ("heiße Tage", "heisseTage", "HeisseTage", "none", "red", "Höchsttemperatur über 30 °C"),
    ("Wüstentage", "Wuestentage", "Wuestentage", "none", "dark-red", "Höchsttemperatur ab 35 °C"),
    ("Tropennächte", "Tropennaechte", "Tropennaechte", "none", "dark-orange", "Tiefsttemperatur ab 20 °C"),
    ("kalte Tage", "kalteTage", "KalteTage", "none", "light-blue", "Höchsttemperatur unter 10 °C"),
    ("Frosttage", "Frosttage", "Frosttage", "none", "blue", "Tiefsttemperatur unter 0 °C"),
    ("Eistage", "Eistage", "Eistage", "none", "dark-blue", "Höchsttemperatur unter 0 °C"),
    ("sehr kalte Tage", "sehrkalteTage", "SehrKalteTage", "none", "purple", "Tiefsttemperatur unter −10 °C"),
]

# Kacheln: (Spalte aus JAHR_QUERY, Anzeigename, Einheit, Farbe, Nachkommastellen)
KACHELN_1 = [
    ("tmittel", "Jahresmittel", "celsius", "green", 2),
    ("tmax", "Höchstwert", "celsius", "red", 1),
    ("tmin", "Tiefstwert", "celsius", "blue", 1),
    ("regen", "Regen", REGEN, "blue", 1),
    ("regenTag", "max. Regen/Tag", REGEN, "blue", 1),
    ("regenMonat", "max. Regen/Monat", REGEN, "blue", 1),
    ("regentage", "Regentage", "none", "light-blue", 0),
    ("boe", "max. Böe", "velocitykmh", "purple", 1),
]
KACHELN_2 = [
    ("warm", "warme Tage", "none", "yellow", 0),
    ("sommer", "Sommertage", "none", "orange", 0),
    ("heiss", "heiße Tage", "none", "red", 0),
    ("wueste", "Wüstentage", "none", "dark-red", 0),
    ("tropen", "Tropennächte", "none", "dark-orange", 0),
    ("kalt", "kalte Tage", "none", "light-blue", 0),
    ("frost", "Frosttage", "none", "blue", 0),
    ("eis", "Eistage", "none", "dark-blue", 0),
    ("sehrkalt", "sehr kalte Tage", "none", "purple", 0),
]


def einheit(u):
    return ("suffix: " + u) if u == REGEN else u


def balken(ds, pid, x, y, titel, feld, lfd_feld, unit, farbe, beschreibung):
    temperatur = isinstance(farbe, tuple)
    color = {"mode": "thresholds"} if temperatur else {"mode": "fixed", "fixedColor": farbe}
    custom = {"fillOpacity": 80, "gradientMode": "none" if temperatur else "hue", "lineWidth": 1,
              "axisPlacement": "auto", "hideFrom": {"legend": False, "tooltip": False, "viz": False}}
    defaults = {
        "color": color, "custom": custom, "displayName": titel, "unit": einheit(unit),
        "decimals": 0 if unit == "none" else 1, "mappings": [],
        "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]},
    }
    if temperatur:
        defaults["thresholds"] = {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in TEMP_STUFEN]}
        custom["axisSoftMin"], custom["axisSoftMax"] = farbe[1], farbe[2]
    else:
        custom["axisSoftMin"] = 0
    optionen_farbe = {"colorByField": "Wert"} if temperatur else {}
    return {
        "datasource": ds, "id": pid, "type": "barchart", "title": titel + " ${jahr}",
        "description": beschreibung + (" — „(lfd.)“ = laufender Monat, vorläufig" if beschreibung else "„(lfd.)“ = laufender Monat, vorläufig"),
        "gridPos": {"h": 8, "w": 12, "x": x, "y": y},
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            **optionen_farbe,
            "barRadius": 0.1, "barWidth": 0.6, "groupWidth": 0.7, "fullHighlight": False,
            "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom", "calcs": []},
            "orientation": "vertical", "showValue": "always", "stacking": "none",
            "tooltip": {"mode": "single", "sort": "none", "hideZeros": False},
            "xField": "Monat", "xTickLabelRotation": 0, "xTickLabelSpacing": 0,
        },
        "targets": [{"datasource": ds, "refId": "A", "query": KOPF + BALKEN_QUERY.format(feld=feld, lfd_feld=lfd_feld)}],
    }


def kacheln(ds, pid, y, h, titel, liste):
    spalten = [k for k, *_ in liste]
    overrides = []
    for k, name, unit, farbe, dez in liste:
        overrides.append({"matcher": {"id": "byName", "options": k}, "properties": [
            {"id": "displayName", "value": name},
            {"id": "unit", "value": einheit(unit)},
            {"id": "decimals", "value": dez},
            {"id": "color", "value": {"mode": "fixed", "fixedColor": farbe}},
        ]})
    return {
        "datasource": ds, "id": pid, "type": "stat", "title": titel,
        "gridPos": {"h": h, "w": 24, "x": 0, "y": y},
        "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": "green"}, "mappings": [],
                                     "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}]}},
                        "overrides": overrides},
        "options": {"colorMode": "value", "graphMode": "none", "justifyMode": "center", "orientation": "vertical",
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "textMode": "value_and_name", "wideLayout": True, "showPercentChange": False,
                    "text": {"titleSize": 16, "valueSize": 32}},
        "transformations": [{"id": "organize", "options": {
            "excludeByName": {}, "includeByName": {k: True for k in spalten},
            "indexByName": {k: i for i, k in enumerate(spalten)}, "renameByName": {}}}],
        "targets": [{"datasource": ds, "refId": "A", "query": JAHR_QUERY}],
    }


def main():
    quelle, ziel = sys.argv[1], sys.argv[2]
    d = json.load(open(quelle, encoding="utf-8"))

    # Datenquelle aus einem vorhandenen Influx-Panel übernehmen
    ds = None
    def suche(panels):
        nonlocal ds
        for p in panels:
            if ds is None and p.get("datasource", {}).get("type") == "influxdb":
                ds = {"type": "influxdb", "uid": p["datasource"]["uid"]}
            suche(p.get("panels", []))
    suche(d["panels"])
    assert ds, "keine InfluxDB-Datenquelle gefunden"

    # alten Bereich entfernen (Row + die Panels bis zur nächsten Row)
    panels, skip = [], False
    for p in d["panels"]:
        if p["type"] == "row":
            skip = p.get("title") == ROW_TITEL
        if not skip:
            panels.append(p)

    max_id = 0
    def ids(ps):
        nonlocal max_id
        for p in ps:
            max_id = max(max_id, p.get("id", 0))
            ids(p.get("panels", []))
    ids(panels)
    pid = max(max_id, 1000)

    # Einfügeposition: vor der ersten "Jahresstatistik <Jahr>"-Row, sonst ans Ende
    pos = next((i for i, p in enumerate(panels) if p["type"] == "row" and p.get("title", "").startswith("Jahresstatistik ")), len(panels))
    y0 = panels[pos]["gridPos"]["y"] if pos < len(panels) else max((p["gridPos"]["y"] + p["gridPos"]["h"] for p in panels), default=0)

    neu = []
    pid += 1
    neu.append({"type": "row", "id": pid, "title": ROW_TITEL, "collapsed": False, "panels": [],
                "gridPos": {"h": 1, "w": 24, "x": 0, "y": y0}})
    y = y0 + 1
    pid += 1; neu.append(kacheln(ds, pid, y, 4, "Jahr ${jahr}", KACHELN_1)); y += 4
    pid += 1; neu.append(kacheln(ds, pid, y, 4, "Kenntage ${jahr}", KACHELN_2)); y += 4
    for i, (titel, feld, lfd_feld, unit, farbe, beschr) in enumerate(BALKEN):
        pid += 1
        neu.append(balken(ds, pid, 0 if i % 2 == 0 else 12, y + (i // 2) * 8, titel, feld, lfd_feld, unit, farbe, beschr))
    hoehe = 1 + 8 + (len(BALKEN) + 1) // 2 * 8

    for p in panels[pos:]:
        p["gridPos"]["y"] += hoehe
    d["panels"] = panels[:pos] + neu + panels[pos:]

    # Variable $jahr
    var = {"name": "jahr", "label": "Jahr", "type": "query", "datasource": ds,
           "query": VAR_QUERY, "definition": VAR_QUERY, "refresh": 1, "sort": 0,
           "includeAll": False, "multi": False, "hide": 0, "options": [], "regex": "",
           "current": {"selected": True, "text": "2026", "value": "2026"}}
    liste = [v for v in d.get("templating", {}).get("list", []) if v.get("name") != "jahr"]
    d["templating"] = {"list": [var] + liste}

    with open(ziel, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    print(f"{len(neu)} Panels eingefügt (Row y={y0}, Höhe {hoehe}) -> {ziel}")


if __name__ == "__main__":
    main()
