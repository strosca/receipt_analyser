# Kassenbons

Selbstgehostete Web-App für **eBons als PDF** (REWE & Co.): PDF hochladen → jede Position wird gelesen und einer
Kategorie zugeordnet → Auswertung nach Woche, Monat, Quartal, Halbjahr oder Jahr
(„REWE im November: 43 € Lebensmittel, 11 € Getränke …“).

Keine KI, keine Texterkennung: Ein eBon-PDF enthält den Text exakt, er wird in Millisekunden gelesen.

## So funktioniert es

1. **Hochladen**: großer Plus-Knopf unten in der Mitte (Handy) bzw. „PDF hinzufügen“ oder einfach PDFs auf die Seite
   ziehen (Rechner). Mehrere auf einmal gehen. Das Ergebnis steht sofort da.
2. **Einlesen** (`app/ebon.py`): `pdftotext -layout`, dann Zeile für Zeile:
   Artikel · Preis · Steuerkennzeichen (A = 19 %, B = 7 %, laut Steuertabelle des Bons), Mengen- und Gewichtszeilen
   („2 Stk x 0,89“, „1,246 kg x 1,50 EUR/kg“), Pfand, Leergut, Rabatte, SUMME, Zahlungsart, Datum, Uhrzeit, Bon-Nr.
3. **Prüfen**: Ergeben die Positionen nicht exakt die SUMME, passt die Steuertabelle nicht, oder gibt es den
   gleichen Einkauf schon, bekommt der Bon den Hinweis **„Prüfen“**.

### Per Teilen-Menü (iOS-Kurzbefehl)

eBon in der REWE-App teilen → **An Kassenbons** → fertig, mit Mitteilung „✓ REWE · 14.12.2026 · 19,87 € · 11 Artikel“.
Einrichten unter **Mehr → Kurzbefehl fürs Teilen-Menü**: Dort wird ein eigener Schlüssel erzeugt und Schritt für
Schritt erklärt, welche Aktionen in der Kurzbefehle-App anzulegen sind. Der Kurzbefehl schickt das PDF per
`POST /api/upload` mit `Authorization: Bearer <Schlüssel>`. Der Schlüssel gilt nur fürs Hochladen und steht unter
„Mehr“ als eigenes Gerät (dort abmeldbar).

## Kategorien – die eigentliche Schwierigkeit

Bon-Texte sind Kürzel: `FLEISCHS.KRAEU`, `LAMIAGRANDEMARGH`, `9 WEIZEN BROETCH`. Eingeordnet wird so:

1. **Von dir**: Einmal zugeordnet, gilt der Bon-Text für immer und für alle Bons. eBons schreiben jeden Artikel
   jedes Mal gleich – nach ein paar Wochen ist fast alles bekannt.
2. **Automatisch** (`app/categories.py`): rund 1.200 Schlagwörter und Marken plus 300 Bon-Kürzel
   („BROETCH“ → Brötchen, „JG.SCHB.“ → jung Scheiben). Bei Komposita entscheidet das Wortende („ERDBEERJOGHURT“ →
   Joghurt), abgeschnittene Wörter werden ergänzt („…MARGH“ → Margherita).
   **Der Steuersatz entscheidet mit**: 7 % = Lebensmittel, 19 % = Getränke und alles, was kein Essen ist.
   So ist „9 WEIZEN BROETCH“ (7 %) kein Bier und „ORANGE+KOFFEIN“ (19 %) kein Obst.
3. **Vorschlag**: Ein unbekanntes Kürzel, das einem schon zugeordneten ähnelt („LAMIAGRANDESALAM“ ~
   „LAMIAGRANDEMARGH“), bekommt dessen Kategorie als Vorschlag – zum Bestätigen, einzeln oder alle auf einmal.

**Zuordnen** (Tab mit Zähler): Jeder offene Artikel ist eine Karte mit vier passenden Kategorien zum Antippen
(nach Regeln, Ähnlichkeit und Steuersatz) plus „Andere …“. Ein Tipp = erledigt. Den lesbaren Namen kann man direkt
in der Karte ändern. Unter „Automatisch“ lassen sich die Regel-Treffer kontrollieren und korrigieren.
In der Bon-Ansicht lässt sich die Kategorie jeder Position direkt ändern.

Pfand und Leergut werden getrennt geführt und zählen nicht als Ausgabe.

## Anmeldung: einmal pro Gerät

Passwort einmal eingeben – danach merkt sich das Gerät die Anmeldung (Cookie mit 400 Tagen Laufzeit, jeder Besuch
verlängert sie). In der Datenbank steht nur ein Hash des Geräte-Tokens; Updates, Neustarts und neue Container
melden niemanden ab. Unter **Mehr** stehen alle angemeldeten Geräte und lassen sich einzeln abmelden.

Für den iCloud-Schlüsselbund ist das Login-Formular so gebaut, dass Safari das Passwort speichern und ausfüllen kann.

## Installation auf wgserver

```bash
cd ~
git clone <REPO-URL> receipt_analyser
cd receipt_analyser
cp .env.example .env
nano .env                              # APP_PASSWORD setzen!
docker compose up -d --build
```

Erreichbar unter **<http://192.168.68.118:8095>** (bzw. `http://wgserver:8095`).

**Auf dem iPhone als App:** Seite in Safari öffnen → Teilen → **„Zum Home-Bildschirm“**. Die App startet im
Vollbild mit eigenem Icon. Hinweis: Die Home-Bildschirm-App hat ihren eigenen Cookie-Speicher – dort einmal
anmelden, danach bleibt sie angemeldet.

## Update

```bash
cd ~/receipt_analyser
git pull
docker compose up -d --build
docker image prune -f
```

Die Datenbank wird beim Start automatisch auf den neuesten Stand gebracht.

**Umstieg von der KI-Version:** Beim ersten Start werden alle vorhandenen PDF-Bons einmal mit dem neuen eBon-Leser
gelesen (damit Steuersatz und Mengen dazukommen). Bons, die er nicht fehlerfrei lesen kann (Fotos, Rechnungen),
bleiben wie sie waren. Deine Zuordnungen bleiben erhalten. Ollama wird nicht mehr gebraucht; das Docker-Netzwerk
`ki` ebenso nicht. Alte Einträge in der `.env` (`LLM_*`, `OCR_*`, `APP_USERNAME`, `SECRET_KEY` …) werden ignoriert
und können weg. Einmal neu anmelden ist nötig, danach nie wieder.

## Backup

Alle Daten liegen in `./data`:

| Pfad | Inhalt |
|---|---|
| `data/db/receipts.sqlite3` | Datenbank (Bons, Positionen, Zuordnungen, Geräte) |
| `data/uploads/` | Original-PDFs |
| `data/logs/` | Protokolle |

```bash
sqlite3 data/db/receipts.sqlite3 ".backup 'data/backup.sqlite3'"
tar czf ~/receipt-backup-$(date +%F).tar.gz data/backup.sqlite3 data/uploads .env
```

## Konfiguration (`.env`)

| Variable | Standard | Bedeutung |
|---|---|---|
| `APP_PORT` | `8095` | Port im Heimnetz |
| `APP_PASSWORD` | – | Passwort (**muss gesetzt sein**) |
| `REMEMBER_DAYS` | `400` | So lange bleibt ein Gerät ohne Besuch angemeldet (Browser erlauben max. 400) |

## Fehlersuche

- **„Prüfen“**: Am Bon steht, was nicht passt. „Text aus dem PDF“ aufklappen zeigt, was gelesen wurde.
- **„Fehler“**: Meist ein PDF ohne Text (eingescannt) – das wird nicht unterstützt.
- **Falsche Kategorie**: In der Bon-Ansicht oder unter „Zuordnen“ antippen und ändern. Gilt sofort überall.
- **Logs**: `docker compose logs -f` oder `data/logs/app.log`

## Entwicklung

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                    # braucht pdftotext (apt install poppler-utils)
```

```
app/
  main.py         App-Start
  auth.py         Anmeldung mit gemerkten Geräten
  web.py          Seiten: Übersicht, Bons, Zuordnen, Mehr
  ebon.py         eBon-PDF einlesen und prüfen
  storage.py      Upload speichern, einlesen, in die DB schreiben
  categories.py   Kategorien, Kürzel-Wörterbuch, Regeln, Steuersatz (reine Logik)
  categorizer.py  Kategorien in der DB: lernen, Vorschläge aus ähnlichen Artikeln
  analytics.py    Zeiträume und Summen für die Übersicht
  db.py           SQLite-Schema und Migrationen
  templates/, static/   Oberfläche (Jinja + HTMX, kein Build-Schritt)
tests/            pytest, inkl. synthetischer REWE-eBon-PDFs (tests/fixtures/make_ebon.py)
```
