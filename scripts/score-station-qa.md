# Unabhängige Stichprobe: archivierte Ortsprognosen gegen DWD SYNOP

Der geplante, rein lesende Lauf meldet in `inputReadiness` getrennt das
Alter der Modellinitialisierung, das Alter der Archivaufnahme und die Anzahl
unterschiedlicher archivierter Läufe. Für native ICON-D2-Punkte gilt 6 h,
für ICON-EU 12 h. Frische Messdaten oder ein erfolgreicher Workflow machen
ein altes Modell nicht aktuell. Weniger als zwei archivierte Läufe werden
als fehlender Mehrlaufnachweis gekennzeichnet; zwei oder mehr Läufe sind
für sich noch kein Nachweis lückenloser automatischer Aktualisierung.

Der Prüfer arbeitet ausschließlich lokal und liest bereits vorhandene, auf konkrete
GitHub-Commits festgelegte Archive. Er startet keine Importe, veröffentlicht keine
Daten und nimmt keine Kalibrierung vor. Die Ausgabe ist ein QA-Protokoll, keine
Freigabe einer App-Prognose.

```sh
python scripts/score-qa-station-forecasts.py \
  --archive ICON-D2-qa-station-forecasts.json.gz \
  --archive ICON-EU-qa-station-forecasts.json.gz \
  --observations surface-observations.json.gz \
  --as-of 2026-12-03T10:22:00Z \
  --verified-2m-input \
  --out /tmp/qa-verification.json
python scripts/test-score-qa-station-forecasts.py
```

- **Quellen:** `qa-station-forecasts.json.gz` auf
  `generated-points-icon-d2` und `generated-points-icon-eu`;
  `surface-observations.json.gz` auf `mobile-observed-surface` im Mobile-Repo.
  Beide unabhängigen Inputs jeweils per Commit-SHA und UTC-Zeitpunkt belegen.
  Die Feldprovenienz der Forecast-Archive lässt sich zusätzlich gegen den
  jeweiligen SHA-256 des Packindex kontrollieren. Der Prüfer protokolliert die
  Hashes der tatsächlich eingelesenen Dateien.
- **2 m:** Ohne `--verified-2m-input` ist Temperaturbewertung deaktiviert.
  Flag nur verwenden, wenn alle Beobachtungspakete nachweislich mit dem
  höhengeprüften DWD-SYNOP-Decoder erzeugt wurden. Alte Pakete können 5-cm-Werte
  statt 2-m-Werte enthalten, obwohl das Feld ebenfalls `temp2` heißt.
- **Paarung:** Nur gleiche Stations-ID, Koordinatenabstand ≤150 m und exakt
  gleiche UTC-Gültigkeitszeit. Das Prognosepaket muss **vor** der
  Beobachtungsgültigkeit archiviert sein. Aus den zulässigen Läufen je Modell,
  Stations-ID und Zeitpunkt den neuesten verwenden, nicht das „beste“ Resultat.
  Fehlende Messwerte und Modellfelder bleiben fehlend. Weitere
  `--observations`-Pakete können die Abdeckung erhöhen, ohne nachträglich eine
  Modellprognose zu erzeugen.
- **Auswertung:** Mittelwert der absoluten Abweichung, Bias, größter Fehler sowie
  Trefferprobleme bei <0 °C und Sicht <1000 m. Sichtweitemetrik ist kein
  Beleg der Nebelursache. Schneedecke (cm) ist kein Neuschnee; das Verfahren
  verwendet dafür weder Schneedeckenänderung noch Wasseräquivalent.
- **Grenzen:** Kleine Vorauswahl aus 17 festen Stationen, keine
  räumlich repräsentative Stichprobe und keine Unabhängigkeit mehrerer Stunden
  derselben Station. Wiederholungen getrennt nach Vorlauf, Stationshöhe und
  Wetterlage lesen. Fehlende Stunden und nachträglich archivierte Prognosen
  sind separat ausgewiesen. Für echte Langzeitscores zukünftige Archive
  fortlaufend prüfen und mehr unabhängige Wetterlagen abwarten.

## Automatisierte Kontrolle

Der separate Workflow **Independent station forecast verification** nutzt einen
öffentlichen Standard-Runner, maximal drei Minuten, einmal täglich (13:47 UTC)
oder manuell. Er startet keine Modellläufe, verwendet keine Schreibrechte und
legt keine kostenpflichtigen Caches, Artefakte oder Cloudflare-Ressourcen an.
Kennzahlen und exakte unveränderliche Quellen stehen im GitHub-Jobprotokoll.
Sämtliche Dateien werden in ein temporäres Verzeichnis geladen; der geprüfte
Archivstand muss zum Point-Index desselben Commits passen.

```sh
python3 scripts/run-station-forecast-qa.py --benchmark --out /tmp/benchmark.json
python3 scripts/run-station-forecast-qa.py --out /tmp/score.json
```

Der erste Aufruf testet die originale, bereits geprüfte Stichprobe für den
3. Dezember und erwartet die damals belegten 42 Temperaturpaare je Modell.
Die laufende Prüfung akzeptiert die Temperatur nur mit
`temperatureSensorHeightM: 2` des qualifizierten Beobachtungsproduzenten.
Fehlt diese Kennzeichnung, bewertet sie Sichtweite und Schneedecke weiter und
meldet die fehlende 2-m-Provenienz. Der Benchmark ist eine fest gepinnte und
separat ausgewiesene Ausnahme für das bereits überprüfte alte Paket.

Die Tagesauswertung umfasst Modellläufe, Vorlaufzeit, Stationshöhe, feste
Breitenzonen und beobachteten Frost, geringe Sicht oder schwachen Wind.
Die Breitenzonen sind keine Bundesländer; schwacher Wind ist kein Nachweis
einer Inversion. Anzahl der bewertbaren Zeitpaare und tatsächlichen Stationen
je Messgröße sind getrennt ausgewiesen. Fehlende Werte des ausgewählten Laufs
werden nicht aus älteren Läufen aufgefüllt.

Der Workflow bewertet hier native Stationsrastersamples; er ist kein
Nachweis der tatsächlich angezeigten Modellkombination oder UI-Prognose.
