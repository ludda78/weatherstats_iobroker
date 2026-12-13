# Changelog

## [Unreleased]
### Added
- `writeMonthlyStats2InfluxDB_v2.js` V0.3: schreibt zusätzlich das Measurement `wetter_monat`
  (ein Punkt pro Monat, Zeitstempel = Monatserster, feste Feldnamen) für Grafana-Dashboards mit Jahres-Auswahl
- `tools/wetter_monat_backfill.py`: erzeugt `wetter_monat` für 06.2023 bis Vormonat als Line-Protocol-Datei
  (Ecowitt-Export + Influx-Rohdaten, Tageslogik wie im Hauptscript)
- `tools/grafana_jahresstatistik.py`: baut in den Dashboard-Export den Bereich „Jahresstatistik“ mit Jahres-Auswahl
  (Kacheln + 16 Monatsdiagramme aus `wetter_monat`, laufender Monat als „(lfd.)“) → `grafana/Wetterstatistik.json`
- `Korrektur_2026-08.js` (einmalig): August 2026 in `Data.2026.08`/`Data.2026.August.*` und die Jahreswerte 2026
  aus `wetter_monat` korrigieren (weatherStats lief am 21., 22., 24. und 25.08.2026 nicht); mit Trockenlauf
- Measurement `wetter_tag` (ein Punkt pro Tag, Zeitstempel = Tag 00:00 Ortszeit; Felder Temperatur_Durchschnitt,
  Temperatur_Tiefstwert, Temperatur_Hoechstwert, Regenmenge, Windboee_Max, ab V0.4 auch Sonnenscheindauer, Solarenergie;
  Teiltag=1 nur im Backfill bei Datenlücke ≥ 3 h)
  - `Wetter_aktuell_Monat_Jahr.js` V0.4: schreibt um 01:05 den Vortag (nur wenn weatherStats heute gelaufen ist)
  - `Ausfall_Nachholen.js`: schreibt beim Nachholen auch `wetter_tag`
  - `tools/wetter_monat_backfill.py`: neue Option `--tage-out` (Tageswerte ab 03.06.2023)
- `tools/grafana_rekorde.py` → `grafana/Wetter-Rekorde.json`: Dashboard „Wetter-Rekorde“ mit Auswahl Zeitraum
  (alle/Jahr): Rekordtabelle (Tag, Perioden, Monat, Jahr) mit Datum, Top 10, Monatsrekorde je Kalendermonat,
  Jahresvergleich

## [2.3.3] – 2026-11-05
### Changed
- Log gekürzt: Trockenperiode (vorher 8 Zeilen) und Jahresdurchschnitt (`[JAHRES-DEBUG]`) je 1 Zeile;
  die ausführlichen Rechenschritte nur noch mit neuer Einstellung `DEBUG_LOG = true`

### Fixed
- Log-Meldungen ohne Wert: ioBroker-`console.log/warn/error` gibt nur das **erste** Argument aus →
  `[Jahreswerte] Regenmenge gesetzt:` und `Daily weather statistics written:` waren leer, in
  `monthlyStatsCreateApply_V1.js` fehlte der Fehlertext. Jetzt als ein zusammengesetzter Text.

### Added
- `Wetter_Watchdog.js` V0.1: Sofort-Alarm per Telegram (oder Pushover) bei Fehlern/Warnungen der Wetter-Scripte
  und Fehlern des influxdb-Adapters; gebündelt (2 Min), gleiche Meldung max. alle 6 h; DPs unter `Statistik.Wetter.Watchdog`
- `Wetter_Watchdog.js` V0.2: Nachtruhe 22–7 Uhr (Meldungen werden gesammelt und um 7 Uhr als „Nachtbericht“ geschickt);
  Verbindungsfehler des influxdb-Adapters (ECONNREFUSED, Timeout, …) werden ignoriert — bleibt Influx wirklich weg,
  melden die Wetter-Scripte selbst einen Fehler

## [2.3.2] – 2026-11-04
### Fixed
- Regentage: An Tagen ohne `Regen_Tag`-Punkte in Influx wurde `Regentage` nicht zurückgesetzt und behielt den
  Wert des Vortags (nach dem Hochzählen die Monatssumme, also > 0) → es wurde fälschlich ein Regentag gezählt
  (Monat + Jahr). Jetzt `Regentage = 0` in diesem Fall.
- Update-Check: `v` wird jetzt bei Release-Tag **und** Script-Version entfernt. Vorher wurde `2.3.1` mit `V2.3.1`
  verglichen → „Neue Script-Version verfügbar“ bei jeder Version (gesehen am 03.11.2026).

## [2.3.1] – 2026-11-02
### Fixed
- Kompatibilität mit influxdb-Adapter 5.x: Multi-Query wird einzeln abgesetzt (`influxMultiQuery()`),
  vorher Fehler `invalid statement: ,` und keine Tagesauswertung → [Störung Oktober 2026](Stoerung_2026-10.md)
- `global_influx.js`: `influxWrite()` gibt `true`/`false` zurück (vorher Fehlalarm + 3-fache Writes)

### Added
- `Ausfall_Nachholen.js`: ausgefallene Tagesläufe nachholen inkl. Influx-Korrektur
- Influx-Hilfsscripte ins Repo aufgenommen: `global_influx.js`, `monthlyStatsCreateApply_V1.js`, `writeMonthlyStats2InfluxDB_v2.js`

### Security
- Hartkodierten Token aus `Wetter_aktuell_Monat_Jahr.js` entfernt (alter Token muss in InfluxDB widerrufen werden)

---

## [2.3.0] – 2026-06-29
- Tagestemperatur-Extremwerte (warmste Nacht, niedrigster Höchstwert, höchster/niedrigster Tagesdurchschnitt) als Jahres- und Rekordwert

## [2.2.0] – 2026-05-04
- Aktuelle Trockenperiode als eigener Datenpunkt (`Info.Trockenperiode_aktuell`)

## [2.1.x] – 2026-04
- Sonnenscheindauer und Solarenergie, diverse Fixes (Details im Script-Kopf)

---

## [2.0.7] – 2026-01-05
### Changed
- Tagesdurchschnitt jetzt zeitgewichtet (Influx-Timestamps)
- Initialwert des Jahresdurchschnitts am 01.01. auf ersten Tageswert gesetzt

### Fixed
- Abweichung zwischen Monats- und Jahresdurchschnitt im Januar

---

## [2.0.6] – 2025-02-02
- Anpassung Monatsdurchschnittsberechnung
