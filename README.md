# Kassenbon-Auswertung

Selbstgehostete Web-App, die Kassenbons und Rechnungen (Fotos und PDFs) einliest, jede einzelne Position
per KI erfasst und daraus Auswertungen erstellt („REWE im November: 34 € Süßigkeiten, 120 € Lebensmittel …“).

**Stand:** Upload → Texterkennung → Positionen → **Kategorien** → **Auswertung** (Woche bis Jahr).

## So funktioniert es

1. **Upload** über die Weboberfläche (Foto, Galerie oder PDF, mehrere auf einmal).
2. **Texterkennung**
   - PDFs mit Textebene (eBons, Amazon-Rechnungen): Der Text wird direkt ausgelesen (`pdftotext`).
   - Fotos und gescannte PDFs: Das Bild wird aufbereitet (Bon finden und entzerren, Schatten entfernen,
     Kontrast, Schärfen, Begradigen) und dann mit Tesseract (Deutsch und Englisch) gelesen.
3. **Positionen per Regel** (schnell, ohne KI): Zeilen der Form „Name … Preis“ werden direkt gelesen,
   Mengenzeilen („2 Stk x 1,29 … 2,58“) dem richtigen Artikel zugeordnet. **Nur wenn die Positionen
   exakt die SUMME ergeben**, wird dieses Ergebnis übernommen. Dann ist der Bon in Sekunden fertig.
4. **KI-Auswertung**, wenn die Regeln nicht aufgehen: über das vorhandene Ollama (`qwen-bons`, Qwen3 4B Instruct). Es läuft immer nur **eine** Anfrage
   gleichzeitig, und eine Anfrage darf bis zu 20 Minuten dauern.
5. **Plausibilitätsprüfung**: Ergeben die Positionen nicht die Gesamtsumme (±5 ct), oder fehlen Datum
   oder Händler, bekommt der Bon den Status **„Prüfen“** mit Begründung.

Status eines Bons: *In Warteschlange → Wird verarbeitet → Fertig / Prüfen / Fehler*

## Kategorien und Auswertung

Jede Position bekommt eine Kategorie (z. B. *Lebensmittel › Milch, Käse & Eier*, *Süßes & Snacks*, *Getränke ›
Alkohol*, *Drogerie*, *Haushalt*, *Mobilität*). Pfand und Leergut werden getrennt geführt und zählen nicht als
Ausgabe. Die Einordnung läuft in dieser Reihenfolge:

1. **Von dir gelernt:** Hast du einen Bon-Text („KNOBLAUCHBAG.“) einmal zugeordnet, gilt das für alle alten
   und künftigen Bons. Bei eBons steht jeder Artikel jedes Mal gleich da – nach ein paar Wochen ist fast alles bekannt.
2. **Regeln** (`app/categories.py`): rund 1.000 Schlagwörter und Marken plus ein Wörterbuch typischer
   Bon-Abkürzungen („VOLLM.“ → Vollmilch, „JG.SCHB.“ → jung Scheiben). Bei zusammengesetzten Wörtern entscheidet
   das Ende („ERDBEERJOGHURT“ → Joghurt), Marken schlagen Gattungen („MILKA ALPENMILCH“ → Süßes).
   Rabatte gehören zum genannten bzw. vorherigen Artikel.
3. **Laden:** Was keine Regel trifft, ordnet der Laden ein (Tankstelle, Apotheke, dm, Restaurant …).
4. **KI im Leerlauf:** Unbekannte Artikel schickt die App gesammelt an Ollama (`CATEGORY_BATCH` Stück pro
   Anfrage), aber nur, wenn keine Bons warten. Die KI liefert Kategorie **und** einen lesbaren Namen.
   Das Ergebnis ist ein *Vorschlag*.

**Zuordnen** (Menüpunkt): offene Artikel, KI-Vorschläge und Laden-Vermutungen – einzeln korrigieren (inkl.
lesbarem Namen) oder alle Vorschläge auf einmal übernehmen. In der Bon-Ansicht lässt sich die Kategorie jeder
Position direkt ändern.

**Auswertung** (Menüpunkt): Woche, Monat, Quartal, Halbjahr oder Jahr, mit Blättern.
- Kennzahlen: Ausgaben, Vergleich zur Vorperiode (bei laufendem Zeitraum fair mit dem gleichen Abschnitt
  der Vorperiode), Schnitt pro Woche, Einkäufe und Ø pro Bon.
- Verlauf der letzten 12 Wochen/Monate (8 Quartale, 6 Halbjahre, 5 Jahre), gestapelt nach Kategorie.
  Ein Tipp auf eine Säule springt in diesen Zeitraum.
- **Wofür:** Kategorien → antippen → Unterkategorien → antippen → einzelne Artikel.
- **Wo:** Händler, jeder Balken nach Kategorien aufgeteilt. Antippen filtert alles auf diesen Händler.
- Top-Artikel, Pfand-Saldo und Hinweise auf noch nicht zugeordnete Beträge.

Gezählt werden Bons mit Status „Fertig“ und „Prüfen“. Händlernamen werden vereinheitlicht
(„REWE Markt GmbH“ = „REWE“).

## Installation auf wgserver

Voraussetzung: Docker mit Compose, und das Docker-Netzwerk `ki` mit Ollama läuft bereits.

```bash
cd ~                                   # oder ein anderer Ordner deiner Wahl
git clone <REPO-URL> receipt_analyser
cd receipt_analyser
cp .env.example .env
nano .env                              # mindestens APP_PASSWORD ändern!
docker compose up -d --build
```

Der erste Build dauert einige Minuten. Danach ist die App erreichbar unter:
**<http://192.168.68.118:8095>** (bzw. `http://wgserver:8095`).

### Auf dem iPhone als App

Seite in Safari öffnen → Teilen-Symbol → **„Zum Home-Bildschirm“**. Die App startet dann im Vollbild ohne Adressleiste.

## Update

```bash
cd ~/receipt_analyser
git pull
docker compose up -d --build
docker image prune -f                  # entfernt alte, unbenutzte Images dieses Builds (spart Platz)
```

Die Datenbank wird beim Start automatisch auf den neuesten Stand gebracht.

> Hinweis: `docker image prune -f` löscht nur Images **ohne Namen**, die von keinem Container benutzt
> werden. Laufende Dienste in anderen Stacks sind davon nicht betroffen.

## Backup

Alle Daten liegen in `./data`:

| Pfad | Inhalt |
|---|---|
| `data/db/receipts.sqlite3` | Datenbank (Bons, Positionen) |
| `data/uploads/` | Original-Fotos und PDFs |
| `data/logs/` | Protokolle (nicht sichernswert) |
| `data/secret_key` | Schlüssel für das Login-Cookie |

Sicherung im laufenden Betrieb:

```bash
cd ~/receipt_analyser
sqlite3 data/db/receipts.sqlite3 ".backup 'data/backup.sqlite3'"   # konsistente Kopie der DB
tar czf ~/receipt-backup-$(date +%F).tar.gz data/backup.sqlite3 data/uploads .env
```

(Falls `sqlite3` fehlt: `sudo apt install sqlite3`, oder die App kurz mit `docker compose stop` anhalten und
`data/` einfach kopieren.)

## Konfiguration (`.env`)

| Variable | Standard | Bedeutung |
|---|---|---|
| `APP_PORT` | `8095` | Port im Heimnetz |
| `APP_USERNAME` / `APP_PASSWORD` | `admin` / – | Zugangsdaten (**Passwort muss gesetzt sein**) |
| `SECRET_KEY` | leer | Leer = wird automatisch erzeugt |
| `LLM_BASE_URL` | `http://ollama:11434` | Adresse des lokalen Ollama |
| `LLM_MODEL` | `qwen-bons` | Modellname |
| `LLM_TIMEOUT` | `1200` | Maximale Wartezeit pro KI-Anfrage in Sekunden |
| `LLM_NUM_CTX` | leer | Kontextlänge für Ollama. Leer = Wert aus dem Modelfile |
| `LLM_NUM_THREAD` | leer | CPU-Threads für Ollama. Leer = Wert aus dem Modelfile |
| `LLM_THINK` | `false` | Denkmodus des Modells abschalten (spart viel Zeit) |
| `LLM_MAX_INPUT_CHARS` | `12000` | Längere Bontexte werden gekürzt (Bon wird dann „Prüfen“) |
| `OWN_NAMES` | leer | Dein Name und deine Adresse(n), mit `;` getrennt. Werden nie als Händler übernommen. |
| `OCR_LANG` | `deu+eng` | Sprachen für Tesseract |
| `OCR_THREADS` | `3` | Kerne für die Texterkennung (Bon wird zwischen Textzeilen in Streifen geteilt) |
| `RULE_PARSER` | `true` | Positionen zuerst per Regel lesen; `false` = immer die KI fragen |
| `SUM_TOLERANCE` | `0.05` | Erlaubte Abweichung Positionen ↔ Summe in Euro |
| `CATEGORY_LLM` | `true` | Unbekannte Artikel im Leerlauf von der KI einordnen lassen |
| `CATEGORY_BATCH` | `12` | Artikel pro KI-Anfrage (~2 Minuten KI-Zeit auf dem J5005) |

Nach Änderungen an der `.env`: `docker compose up -d` (ohne `--build` reicht).

### Ollama-Modell

Die App ist auf ein eigenes Ollama-Modell `qwen-bons` abgestimmt (Basis `qwen3:4b-instruct-2507-q4_K_M`,
Modelfile mit `num_ctx 8192`, `num_thread 3`, `temperature 0`). Ollama läuft mit
`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_KEEP_ALIVE=10m`.

Auf dem J5005 schreibt das Modell knapp 2 Token pro Sekunde. Deshalb:
- Die meisten Bons werden per Regel gelesen, ohne KI.
- Die KI antwortet in einem kompakten, per JSON-Schema erzwungenen Format (`{"n":…,"p":…}`).
- An die KI geht nur der Text bis kurz nach der Summenzeile.

Die Dauer jeder KI-Anfrage steht im Log (`tokens_per_s`, `seconds`).

## Fehlersuche

- **Bon bleibt „In Warteschlange“**: Ein anderer Bon wird gerade verarbeitet, oder Ollama ist durch
  Paperless belegt. Der Status in der Liste zeigt den aktuellen Schritt.
- **Status „Fehler“**: Die Fehlermeldung steht am Bon. Häufig ist Ollama nicht erreichbar.
  Prüfen mit: `docker compose exec receipt-analyser python -c "import httpx; print(httpx.get('http://ollama:11434/api/tags').text)"`
- **Positionen falsch**: In der Bon-Ansicht „Erkannter Rohtext“ aufklappen. Ist schon der Text schlecht,
  liegt es an Foto oder OCR. Ist der Text gut, liegt es an der KI. Danach „Neu verarbeiten“.
- **Logs**: `docker compose logs -f` oder `data/logs/app.log`

## Entwicklung

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt     # Windows: .venv\Scripts\pip
.venv/bin/pytest
```

Aufbau:

```
app/
  main.py         App-Start, Login
  web.py          Seiten (Upload, Liste, Detail)
  worker.py       Warteschlange im Hintergrund (ein Bon zur Zeit)
  pipeline.py     Ablauf pro Bon: Text → KI → Prüfung → Speichern
  ocr.py          pdftotext, Bildaufbereitung, Tesseract
  extraction.py   Prompt, Einlesen der KI-Antwort, Plausibilitätsprüfung
  lineparser.py   Positionen per Regel (ohne KI), Ladenname/Filiale/Zahlungsart
  categories.py   Kategorien, Abkürzungs-Wörterbuch, Schlagwort-Regeln, Händler (reine Logik)
  categorizer.py  Kategorien in der DB: lernen, neu einordnen, KI im Leerlauf
  analytics.py    Zeiträume und Summen für die Auswertung
  llm/            Anbindung an das lokale Ollama (bewusst keine Cloud-KI)
  db.py           SQLite-Schema und Migrationen
tests/            pytest, inkl. Beispiel-Bontexte von REWE und dm
```

## Rechnungen statt Kassenbons

- **Netto-Rechnungen** (Handwerker, Firmen): Sind die Positionen netto und wird die MwSt erst darunter
  aufgeschlagen, rechnet die App die Positionen anteilig auf brutto hoch. So zeigt die Auswertung,
  was du wirklich bezahlt hast. Am Bon steht dann ein Hinweis „Netto-Rechnung: …“.
- **Absender statt Empfänger**: Händler ist immer der Aussteller. Die Absenderzeile über dem Adressfeld
  („Firma · Straße · PLZ Ort“) hat Vorrang vor der KI. Trag zusätzlich deinen Namen in `OWN_NAMES` ein.
