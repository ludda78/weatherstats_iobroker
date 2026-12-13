// ============================================================
//  Einmalig ausführen: Korrektur August 2026 + Jahreswerte 2026
//
//  Hintergrund: Am 21., 22., 24. und 25.08.2026 ist weatherStats nicht gelaufen. Dadurch fehlen im August
//  4 warme Tage, 1 Sommertag, 1 Regentag und 1,1 l/m² Regen; der Monatsdurchschnitt ist zu hoch.
//  Die richtigen Werte stehen im Influx-Measurement `wetter_monat` (aus den Rohdaten neu berechnet).
//
//  Das Script
//   1. setzt August 2026 in Data.2026.08 (JSON) und Data.2026.August.* auf die Werte aus `wetter_monat`,
//   2. berechnet die Jahreswerte 2026 neu: Kenntage und Regentage = Summe der Monate aus `wetter_monat`
//      + aktueller_Monat; Jahresdurchschnitt = Mittel der Tagesdurchschnitte (Monate nach Tagen gewichtet).
//  Es rechnet die Zielwerte jedes Mal neu aus, ein zweiter Lauf ändert also nichts mehr.
//  Höchst-/Tiefstwerte, Regen-Maxima und Böe werden nur verglichen und gemeldet, nicht geändert.
//
//  Ablauf: erst mit TROCKENLAUF = true starten und das Log prüfen ("alt -> neu"),
//          dann TROCKENLAUF = false, erneut starten, danach Script deaktivieren.
//  Nicht zwischen 00:50 und 01:15 Uhr starten (dann laufen weatherStats und der Influx-Writer).
// ============================================================

const TROCKENLAUF      = true;
const INFLUXDB_INSTANZ = '0';
const INFLUXDB_BUCKET  = 'iobroker';
const PRE_DP           = '0_userdata.0.Statistik.Wetter';
const JAHR             = 2026;
const MONAT            = 8;            // August

// wetter_monat-Feld -> [Monats-DP (Data/aktueller_Monat), Jahres-DP]
const ZAEHLER = {
    warmeTage:     ['warme_Tage',      'Gradtage_warmeTage'],
    Sommertage:    ['Sommertage',      'Gradtage_Sommertage'],
    heisseTage:    ['heisse_Tage',     'Gradtage_heisseTage'],
    Wuestentage:   ['Wuestentage',     'Gradtage_Wuestentage'],
    Tropennaechte: ['Tropennaechte',   'Gradtage_Tropennaechte'],
    kalteTage:     ['kalte_Tage',      'Gradtage_kalteTage'],
    Frosttage:     ['Frost_Tage',      'Gradtage_Frosttage'],
    Eistage:       ['Eistage',         'Gradtage_Eistage'],
    sehrkalteTage: ['sehr_kalte_Tage', 'Gradtage_sehrkalteTage'],
    Regentage:     ['Regentage',       'Regentage'],
};

// wetter_monat-Feld -> Feld in Data.<Jahr>.<MM> / Data.<Jahr>.<Monatsname>
const MONATSFELDER = Object.assign(
    { Temperatur_Durchschnitt: 'Temp_Durchschnitt', Temperatur_Hoechstwert: 'Hoechstwert', Temperatur_Tiefstwert: 'Tiefstwert',
      RegenmengeMonat: 'Regenmenge_Monat', RegenmengeTag: 'Max_Regenmenge', Windboee_Max: 'Max_Windboee' },
    Object.fromEntries(Object.entries(ZAEHLER).map(([k, v]) => [k, v[0]]))
);

const monatsname = ['Januar','Februar','März','April','Mai','Juni','Juli','August','September','Oktober','November','Dezember'];
const pad = (n) => String(n).padStart(2, '0');
const r2 = (v) => Math.round(v * 100) / 100;
const gleich = (a, b) => Math.abs(Number(a) - Number(b)) < 0.005;

const meldungen = [];
let aenderungen = 0;

async function setzen(id, alt, neu) {
    if (gleich(alt, neu)) return;
    aenderungen++;
    meldungen.push(`${id.replace(PRE_DP + '.', '')}: ${alt} -> ${neu}`);
    if (!TROCKENLAUF) await setStateAsync(id, neu, true);
}

function influxQuery(query) {
    return new Promise((resolve, reject) => {
        sendTo('influxdb.' + INFLUXDB_INSTANZ, 'query', query, (res) => {
            if (res.error) { reject(res.error); return; }
            const rows = res.result || [];
            resolve((rows.length && Array.isArray(rows[0])) ? rows[0] : rows);
        });
    });
}

async function korrektur() {
    const jetzt = new Date();
    const minuten = jetzt.getHours() * 60 + jetzt.getMinutes();
    if (minuten >= 50 && minuten <= 75) { console.error('[Korrektur] Nicht zwischen 00:50 und 01:15 starten - abgebrochen.'); return; }
    if (jetzt.getFullYear() !== JAHR) { console.error(`[Korrektur] Nur im Jahr ${JAHR} sinnvoll (Jahreswerte) - abgebrochen.`); return; }

    // weatherStats muss heute schon gelaufen sein (sonst fehlt gestern in aktueller_Monat)
    const vorTag = await getStateAsync(PRE_DP + '.VorTag.Temperatur_Durchschnitt');
    if (!vorTag || new Date(vorTag.ts).toDateString() !== jetzt.toDateString()) {
        console.error('[Korrektur] weatherStats ist heute noch nicht gelaufen (VorTag nicht von heute) - abgebrochen.');
        return;
    }

    // abgeschlossene Monate des Jahres aus wetter_monat
    const start = Math.floor(new Date(JAHR, 0, 1).getTime() / 1000);
    const stop  = Math.floor(new Date(JAHR, jetzt.getMonth(), 1).getTime() / 1000);
    const rows = await influxQuery(`from(bucket: "${INFLUXDB_BUCKET}") |> range(start: ${start}, stop: ${stop})`
        + ` |> filter(fn: (r) => r._measurement == "wetter_monat")`
        + ` |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")`);
    const monate = {};
    for (const r of rows) {
        const d = new Date(r.ts !== undefined ? r.ts : Date.parse(r._time));
        monate[d.getMonth() + 1] = r;
    }
    const fehlend = [];
    for (let m = 1; m <= jetzt.getMonth(); m++) if (!monate[m]) fehlend.push(monatsname[m - 1]);
    if (fehlend.length) { console.error('[Korrektur] wetter_monat unvollständig, es fehlt: ' + fehlend.join(', ') + ' - abgebrochen.'); return; }
    const aug = monate[MONAT];

    // ---- 1. August in Data.<Jahr>.<MM> (JSON) und Data.<Jahr>.<Monatsname>.* ----
    const jsonId = `${PRE_DP}.Data.${JAHR}.${pad(MONAT)}`;
    const jsonState = await getStateAsync(jsonId);
    if (jsonState && jsonState.val) {
        const arr = JSON.parse(jsonState.val);
        const obj = Array.isArray(arr) ? arr[0] : arr;
        const vorher = JSON.stringify(obj);
        for (const [feld, key] of Object.entries(MONATSFELDER)) {
            if (aug[feld] === undefined || !(key in obj)) continue;
            if (!gleich(obj[key], aug[feld])) {
                meldungen.push(`Data.${JAHR}.${pad(MONAT)}.${key}: ${obj[key]} -> ${aug[feld]}`);
                obj[key] = aug[feld];
            }
        }
        if (JSON.stringify(obj) !== vorher) {
            aenderungen++;
            if (!TROCKENLAUF) await setStateAsync(jsonId, JSON.stringify(Array.isArray(arr) ? [obj] : obj), true);
        }
    } else {
        meldungen.push(`${jsonId} nicht vorhanden (AutoDelete?) - übersprungen`);
    }
    for (const [feld, key] of Object.entries(MONATSFELDER)) {
        const id = `${PRE_DP}.Data.${JAHR}.${monatsname[MONAT - 1]}.${key}`;
        if (aug[feld] === undefined || !(await existsStateAsync(id))) continue;
        await setzen(id, (await getStateAsync(id)).val, aug[feld]);
    }

    // ---- 2. Jahreswerte ----
    const lfdTage = jetzt.getDate() - 1;   // aktueller_Monat enthält die Tage bis gestern
    const aktuell = async (dp) => Number((await getStateAsync(`${PRE_DP}.aktueller_Monat.${dp}`)).val) || 0;

    for (const [feld, [monatDp, jahrDp]] of Object.entries(ZAEHLER)) {
        let summe = 0;
        for (const r of Object.values(monate)) summe += Number(r[feld]) || 0;
        summe += await aktuell(monatDp);
        const id = `${PRE_DP}.Jahreswerte.${jahrDp}`;
        await setzen(id, (await getStateAsync(id)).val, summe);
    }

    let tsum = 0, tage = 0;
    for (const [m, r] of Object.entries(monate)) {
        const n = new Date(JAHR, Number(m), 0).getDate();
        tsum += Number(r.Temperatur_Durchschnitt) * n; tage += n;
    }
    if (lfdTage > 0) { tsum += (await aktuell('Temperatur_Durchschnitt')) * lfdTage; tage += lfdTage; }
    const idAvg = `${PRE_DP}.Jahreswerte.Temperatur_Durchschnitt`;
    await setzen(idAvg, (await getStateAsync(idAvg)).val, r2(tsum / tage));

    // nur prüfen: Extremwerte
    const werte = Object.values(monate);
    const pruefen = [
        ['Temperatur_Hoechstwert', Math.max(...werte.map(r => r.Temperatur_Hoechstwert), await aktuell('Hoechstwert'))],
        ['Temperatur_Tiefstwert', Math.min(...werte.map(r => r.Temperatur_Tiefstwert), await aktuell('Tiefstwert'))],
        ['Regenmengetag', Math.max(...werte.map(r => r.RegenmengeTag), await aktuell('Max_Regenmenge'))],
        ['Regenmengemonat', Math.max(...werte.map(r => r.RegenmengeMonat))],
        ['Windboee_max', Math.max(...werte.map(r => r.Windboee_Max), await aktuell('Max_Windboee'))],
    ];
    for (const [dp, soll] of pruefen) {
        const ist = (await getStateAsync(`${PRE_DP}.Jahreswerte.${dp}`)).val;
        if (!gleich(ist, soll)) meldungen.push(`HINWEIS (nicht geändert) Jahreswerte.${dp}: ist ${ist}, aus Monaten ${soll}`);
    }

    console.log(`[Korrektur] ${TROCKENLAUF ? 'TROCKENLAUF - nichts geschrieben' : 'geschrieben'}: ${aenderungen} Änderung(en), `
        + `${Object.keys(monate).length} Monate aus wetter_monat + ${lfdTage} Tage aktueller Monat | ` + meldungen.join(' | '));
}

korrektur().catch(e => console.error('[Korrektur] Fehler: ' + e));
