"""Kategorien für Bon-Positionen: Taxonomie, Abkürzungen entziffern, Regeln.

Dieses Modul ist reine Logik ohne Datenbank (gut testbar). Der Ablauf pro Position ist:

  1. Gelernt:   Hast du einen Artikelnamen schon einmal zugeordnet, gilt das (siehe categorizer.py).
  2. Regel:     Schlagwörter und Marken im Namen, nachdem Abkürzungen aufgelöst wurden.
  3. Händler:   Nichts gefunden, aber der Laden ist eindeutig (Tankstelle, Apotheke, dm …).
  4. KI:        Was dann noch übrig ist, sortiert die lokale KI im Leerlauf ein (Vorschlag zum Bestätigen).

Deutsche Produktnamen sind Komposita: Bei ERDBEERJOGHURT bestimmt das Ende des Wortes (JOGHURT)
die Art, der Anfang (ERDBEER) nur den Geschmack. Deshalb gewinnt innerhalb eines Wortes der Treffer,
der am weitesten hinten endet. Über mehrere Wörter hinweg gewinnt das erste Wort ("KARTOFFELCHIPS
PAPRIKA" → Chips). Geschmacksrichtungen und Obst/Gemüse sind schwache Treffer, Produktarten
("PIZZA", "SAFT", "CHIPS") und Marken starke.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

# --------------------------------------------------------------------------- Taxonomie

# Reihenfolge = Farbreihenfolge im Dashboard. Farbe gehört fest zur Kategorie, nie zur Rangfolge.
MAIN_CATEGORIES: dict[str, str] = {
    "lebensmittel": "Lebensmittel",
    "suess": "Süßes & Snacks",
    "getraenke": "Getränke",
    "drogerie": "Drogerie & Gesundheit",
    "haushalt": "Haushalt & Wohnen",
    "freizeit": "Freizeit & Technik",
    "mobilitaet": "Mobilität",
    "dienstleistung": "Gastro & Dienstleistungen",
    "sonstiges": "Sonstiges",
}
# Pfand ist kein Ausgabe-Posten (bekommt man zurück) und wird in der Auswertung gesondert gezeigt.
PFAND_MAIN = "pfand"

# Unterkategorie: Kurzcode -> (Hauptkategorie, Bezeichnung). Die Kurzcodes stehen in der DB
# und werden auch der KI genannt (kurze Codes = weniger Token).
SUBCATEGORIES: dict[str, tuple[str, str]] = {
    "og": ("lebensmittel", "Obst & Gemüse"),
    "bb": ("lebensmittel", "Brot & Backwaren"),
    "mk": ("lebensmittel", "Milch, Käse & Eier"),
    "fw": ("lebensmittel", "Fleisch, Wurst & Fisch"),
    "vr": ("lebensmittel", "Vorrat (Nudeln, Reis, Konserven, Backen, Gewürze)"),
    "au": ("lebensmittel", "Brotaufstriche (Marmelade, Nutella, Honig …)"),
    "sd": ("lebensmittel", "Saucen, Dips & Feinkost (Aioli, Ketchup, Salate …)"),
    "fr": ("lebensmittel", "Müsli & Frühstücksflocken"),
    "tk": ("lebensmittel", "Tiefkühl & Fertiggerichte"),
    "sw": ("suess", "Süßigkeiten & Eis"),
    "sn": ("suess", "Knabbereien & Nüsse"),
    "ws": ("getraenke", "Wasser, Saft & Softdrinks"),
    "kt": ("getraenke", "Kaffee & Tee"),
    "al": ("getraenke", "Alkohol"),
    "kp": ("drogerie", "Körperpflege & Kosmetik"),
    "ge": ("drogerie", "Gesundheit & Apotheke"),
    "ba": ("drogerie", "Baby"),
    "re": ("haushalt", "Putz- & Waschmittel"),
    "vb": ("haushalt", "Haushaltsbedarf (Papier, Folien, Batterien)"),
    "wo": ("haushalt", "Wohnen, Baumarkt & Garten"),
    "ti": ("haushalt", "Tierbedarf"),
    "el": ("freizeit", "Elektronik"),
    "kl": ("freizeit", "Kleidung & Schuhe"),
    "me": ("freizeit", "Bücher, Zeitschriften & Spiele"),
    "kr": ("mobilitaet", "Kraftstoff & Laden"),
    "oe": ("mobilitaet", "ÖPNV, Parken & Auto"),
    "ga": ("dienstleistung", "Restaurant, Café & Imbiss"),
    "hw": ("dienstleistung", "Handwerk & Dienstleistungen"),
    "ta": ("sonstiges", "Tabak"),
    "so": ("sonstiges", "Sonstiges"),
    "pf": (PFAND_MAIN, "Pfand & Leergut"),
}


# Kurze Namen für Auswahl-Chips (Handy)
SHORT_LABELS: dict[str, str] = {
    "og": "Obst & Gemüse", "bb": "Brot & Backwaren", "mk": "Milch & Käse", "fw": "Fleisch & Fisch", "vr": "Vorrat",
    "au": "Aufstriche", "sd": "Saucen & Feinkost", "fr": "Müsli & Flocken",
    "tk": "TK & Fertig", "sw": "Süßes", "sn": "Snacks & Nüsse", "ws": "Getränke", "kt": "Kaffee & Tee",
    "al": "Alkohol", "kp": "Pflege", "ge": "Gesundheit", "ba": "Baby", "re": "Putzmittel", "vb": "Haushalt",
    "wo": "Wohnen & Garten", "ti": "Tierbedarf", "el": "Elektronik", "kl": "Kleidung", "me": "Medien & Spiele",
    "kr": "Tanken", "oe": "ÖPNV & Auto", "ga": "Gastro", "hw": "Dienstleistung", "ta": "Tabak", "so": "Sonstiges",
    "pf": "Pfand",
}


def short_of(code: str | None) -> str:
    return SHORT_LABELS.get(code or "", "Offen")


def main_of(code: str | None) -> str:
    if not code or code not in SUBCATEGORIES:
        return "sonstiges"
    return SUBCATEGORIES[code][0]


def label_of(code: str | None) -> str:
    if not code or code not in SUBCATEGORIES:
        return "Nicht zugeordnet"
    return SUBCATEGORIES[code][1]


def main_label(main: str) -> str:
    return MAIN_CATEGORIES.get(main) or ("Pfand" if main == PFAND_MAIN else main)


# --------------------------------------------------------------------------- Normalisieren

_UMLAUTS = str.maketrans({"Ä": "AE", "Ö": "OE", "Ü": "UE", "ß": "SS", "ä": "AE", "ö": "OE", "ü": "UE"})
_SIZE_TOKEN = re.compile(
    r"^(\d+[.,]?\d*)(G|GR|KG|ML|L|LTR|CL|ER|STK|ST|%|X|M|CM|MM|W|V|MAH|BL|TAB|TABS|ROLLEN|RL)?$|^\d+X\d+[.,]?\d*\w*$"
)


def normalize(name: str) -> str:
    """'Bio Vollm. 3,8% 1L' -> 'BIO VOLLM 3,8% 1L' (Großbuchstaben, Umlaute ausgeschrieben)."""
    s = name.translate(_UMLAUTS).upper()
    s = re.sub(r"[^A-Z0-9%,.]+", " ", s)
    s = re.sub(r"(?<![0-9])[.,]|[.,](?![0-9])", " ", s)  # Satzzeichen, aber keine Dezimalkommas
    return re.sub(r"\s+", " ", s).strip()


def product_key(name: str) -> str:
    """Schlüssel, unter dem ein Artikel gelernt wird. Gleicher Bon-Text -> gleicher Schlüssel."""
    return normalize(name)


def _tokens(normalized: str) -> list[str]:
    return [t for t in normalized.split() if not _SIZE_TOKEN.match(t)]


# --------------------------------------------------------------------------- Abkürzungen

# Typische Kürzel auf Kassenbons (REWE, EDEKA, Lidl, Aldi, Kaufland …), Schlüssel normalisiert.
ABBREVIATIONS: dict[str, str] = {
    # Milch & Molkerei
    "VOLLM": "VOLLMILCH", "VOLLMI": "VOLLMILCH", "VOLLMIL": "VOLLMILCH", "FR": "FRISCHE", "FRI": "FRISCHE",
    "HMILCH": "H-MILCH", "JOGH": "JOGHURT", "JOG": "JOGHURT", "JOGHT": "JOGHURT", "JOGHU": "JOGHURT",
    "BUTTERM": "BUTTERMILCH", "SCHLAGS": "SCHLAGSAHNE", "SCHLAGSA": "SCHLAGSAHNE", "SCHL": "SCHLAG",
    "SAHNEJ": "SAHNEJOGHURT", "MOZZ": "MOZZARELLA", "MOZZA": "MOZZARELLA", "MOZZAR": "MOZZARELLA",
    "FRISCHK": "FRISCHKAESE", "FRKAESE": "FRISCHKAESE", "SCHMELZK": "SCHMELZKAESE", "PARMIG": "PARMIGIANO",
    "EMMENT": "EMMENTALER", "EMMENTH": "EMMENTALER", "GOUDA": "GOUDA", "KAES": "KAESE", "KSE": "KAESE",
    "QUA": "QUARK", "MAGERQ": "MAGERQUARK", "LF": "LAKTOSEFREI", "LAKTF": "LAKTOSEFREI",
    "FETTA": "FETTARM", "FETTARMEM": "FETTARM", "SKYR": "SKYR",
    # Backwaren
    "BROET": "BROETCHEN", "BRTCH": "BROETCHEN", "BROETCH": "BROETCHEN", "BRÖ": "BROETCHEN",
    "VK": "VOLLKORN", "VOLLK": "VOLLKORN", "ROGG": "ROGGEN", "WEIZ": "WEIZEN", "TOASTBR": "TOASTBROT",
    "BAG": "BAGUETTE", "BAGU": "BAGUETTE", "BAGUET": "BAGUETTE", "CROISS": "CROISSANT", "BREZ": "BREZEL",
    "LAUGENBR": "LAUGENBREZEL", "LAUGENST": "LAUGENSTANGE", "KNOBLAUCHBAG": "KNOBLAUCHBAGUETTE",
    # Fleisch & Fisch
    "HAEHN": "HAEHNCHEN", "HAEHNCH": "HAEHNCHEN", "HAEHNCHENBR": "HAEHNCHENBRUST", "HAEHNBR": "HAEHNCHENBRUST",
    "HAEHNCHENBRU": "HAEHNCHENBRUST", "GEFL": "GEFLUEGEL", "GEFLUEG": "GEFLUEGEL", "PUTENBR": "PUTENBRUST",
    "SCHW": "SCHWEIN", "SCHWEINEF": "SCHWEINEFILET", "RINDERH": "RINDERHACK", "HACKFL": "HACKFLEISCH",
    "GEM": "GEMISCHT", "GEMHACK": "GEMISCHTES HACK", "LACHSF": "LACHSFILET", "SCHINKENW": "SCHINKENWURST",
    "KOCHSCH": "KOCHSCHINKEN", "SALAMIS": "SALAMI", "WUERSTCH": "WUERSTCHEN", "WIENER": "WIENER WUERSTCHEN",
    "BRATW": "BRATWURST", "RUEGENW": "RUEGENWALDER", "BRUSTFIL": "BRUSTFILET",
    "HAEHNCHENBRUSTFIL": "HAEHNCHENBRUSTFILET", "PUTENBRUSTFIL": "PUTENBRUSTFILET", "LEBERW": "LEBERWURST", "AUFSCHN": "AUFSCHNITT", "GEKOCHT": "GEKOCHT",
    # Obst & Gemüse
    "KART": "KARTOFFELN", "KARTOFF": "KARTOFFELN", "SPEISEKART": "SPEISEKARTOFFELN", "ZWIEB": "ZWIEBELN",
    "ZWIEBEL": "ZWIEBELN", "KNOBL": "KNOBLAUCH", "TOM": "TOMATEN", "TOMAT": "TOMATEN", "RISPENTOM": "RISPENTOMATEN",
    "CHERRYTOM": "CHERRYTOMATEN", "CHERRYT": "CHERRYTOMATEN", "GURK": "GURKE", "SALATGURK": "SALATGURKE",
    "PAPR": "PAPRIKA", "KAROT": "KAROTTEN", "MOEHR": "MOEHREN", "ERDB": "ERDBEER", "HEIDELB": "HEIDELBEEREN",
    "HIMB": "HIMBEER", "BAN": "BANANEN", "AEPF": "AEPFEL", "TAFELAEPF": "TAFELAEPFEL", "ZITR": "ZITRONEN",
    "CHAMP": "CHAMPIGNONS", "CHAMPIG": "CHAMPIGNONS", "ROMANA": "ROMANASALAT", "EISBERG": "EISBERGSALAT",
    "AVOC": "AVOCADO", "MANDARIN": "MANDARINEN", "CLEMENT": "CLEMENTINEN", "TRAUB": "TRAUBEN",
    "SUPPENGR": "SUPPENGRUEN", "FRUEHLINGSZW": "FRUEHLINGSZWIEBELN", "LAUCHZW": "LAUCHZWIEBELN",
    # Vorrat & Fertiges
    "SPAGH": "SPAGHETTI", "SPAGHET": "SPAGHETTI", "NUD": "NUDELN", "PENNE": "PENNE", "FUSILL": "FUSILLI",
    "BASMATI": "BASMATIREIS", "PASS": "PASSIERTE", "PASSIERT": "PASSIERTE TOMATEN", "GEHACKTE": "GEHACKTE TOMATEN",
    "KETCH": "KETCHUP", "MAYO": "MAYONNAISE", "MAYON": "MAYONNAISE", "SENF": "SENF", "OEL": "OEL",
    "SONNENBL": "SONNENBLUMENOEL", "OLIVENOEL": "OLIVENOEL", "RAPSOEL": "RAPSOEL", "ESSIG": "ESSIG",
    "GEW": "GEWUERZ", "GEWUERZM": "GEWUERZMISCHUNG", "MEHL": "MEHL", "ZUCK": "ZUCKER", "MARM": "MARMELADE",
    "KONFIT": "KONFITUERE", "AUFSTR": "AUFSTRICH", "HAFERFL": "HAFERFLOCKEN", "CORNFL": "CORNFLAKES",
    "KICHERERBS": "KICHERERBSEN", "KIDNEYB": "KIDNEYBOHNEN", "MAIS": "MAIS", "TK": "TIEFKUEHL",
    "TIEFK": "TIEFKUEHL", "PIZZ": "PIZZA", "STEINOFENP": "STEINOFENPIZZA", "FERTIGG": "FERTIGGERICHT",
    "BRUEHE": "BRUEHE", "GEMUESEBR": "GEMUESEBRUEHE",
    # Süßes & Snacks
    "SCHOK": "SCHOKOLADE", "SCHOKOL": "SCHOKOLADE", "SCHOKOLA": "SCHOKOLADE", "VOLLMSCHOK": "VOLLMILCHSCHOKOLADE",
    "GUMMIB": "GUMMIBAERCHEN", "FRUCHTG": "FRUCHTGUMMI", "KEKS": "KEKSE", "BUTTERK": "BUTTERKEKSE",
    "KARTOFFELCH": "KARTOFFELCHIPS", "ERDNUESSE": "ERDNUESSE", "ERDNUSSFL": "ERDNUSSFLIPS", "SALZST": "SALZSTANGEN",
    # Getränke
    "MINERALW": "MINERALWASSER", "MINW": "MINERALWASSER", "MIN": "MINERAL", "SPRUD": "SPRUDEL",
    "APFELS": "APFELSAFT", "ORANGENS": "ORANGENSAFT", "O-SAFT": "ORANGENSAFT", "OSAFT": "ORANGENSAFT",
    "APFELSCHORLE": "APFELSCHORLE", "SCHORL": "SCHORLE", "LIMO": "LIMONADE", "ENERGYDR": "ENERGYDRINK",
    "KAFF": "KAFFEE", "KAFFEEB": "KAFFEEBOHNEN", "KAFFEEPAD": "KAFFEEPADS", "ESPR": "ESPRESSO",
    "PILS": "PILS", "WEISSB": "WEISSBIER", "HEFEW": "HEFEWEIZEN", "WEINSCHORLE": "WEINSCHORLE",
    "ROTW": "ROTWEIN", "WEISSW": "WEISSWEIN", "SEKT": "SEKT",
    # Drogerie & Haushalt
    "DUSCHG": "DUSCHGEL", "SHAMP": "SHAMPOO", "ZAHNP": "ZAHNPASTA", "ZAHNCR": "ZAHNCREME", "ZAHNB": "ZAHNBUERSTE",
    "DEO": "DEO", "DEOROLL": "DEOROLLER", "RASIERG": "RASIERGEL", "TASCHENT": "TASCHENTUECHER",
    "TOILETTENP": "TOILETTENPAPIER", "TOILPAP": "TOILETTENPAPIER", "KLOPAP": "TOILETTENPAPIER",
    "KUECHENR": "KUECHENROLLE", "KUECHENT": "KUECHENTUECHER", "SPUELM": "SPUELMITTEL", "SPUELMASCH": "SPUELMASCHINE",
    "SPUELMASCHTABS": "SPUELMASCHINENTABS", "WASCHM": "WASCHMITTEL", "WEICHSP": "WEICHSPUELER",
    "MUELLB": "MUELLBEUTEL", "MUELLBEUT": "MUELLBEUTEL", "ALUF": "ALUFOLIE", "FRISCHHF": "FRISCHHALTEFOLIE",
    "GEFRIERB": "GEFRIERBEUTEL", "BACKP": "BACKPAPIER", "BATT": "BATTERIEN", "ALLZWECKR": "ALLZWECKREINIGER",
    "BADR": "BADREINIGER", "GLASR": "GLASREINIGER", "SCHWAMMT": "SCHWAMMTUECHER",
    # Typische REWE-eBon-Kürzel
    "FLEISCHS": "FLEISCHSALAT", "FLEISCHSAL": "FLEISCHSALAT", "KRAEU": "KRAEUTER", "KRAEUT": "KRAEUTER",
    "BROETCH": "BROETCHEN", "BROE": "BROETCHEN", "KAISERBR": "KAISERBROETCHEN",
    "MEHRKORNBR": "MEHRKORNBROETCHEN", "MEHRK": "MEHRKORN", "LAUGENBROE": "LAUGENBROETCHEN", "BRZ": "BREZEL",
    "MARGH": "MARGHERITA", "MARGHER": "MARGHERITA", "LAMIAGRANDE": "LA MIA GRANDE", "SALAM": "SALAMI",
    "SCHINK": "SCHINKEN", "SPEISEQ": "SPEISEQUARK", "SPEISEQU": "SPEISEQUARK",
    "SCHLAGSAH": "SCHLAGSAHNE", "SCHMAN": "SCHMAND", "FRISCHM": "FRISCHMILCH", "BODENH": "BODENHALTUNG",
    "FREIL": "FREILAND", "BRUSTFI": "BRUSTFILET",
    "SPUELMASCH": "SPUELMASCHINE", "GESCHIRRSP": "GESCHIRRSPUELMITTEL",
    "TOILETTENPAP": "TOILETTENPAPIER", "KIDNEYBO": "KIDNEYBOHNEN",
    "TOMATENMA": "TOMATENMARK", "PASSAT": "PASSATA", "SONNENBLOEL": "SONNENBLUMENOEL",
    "MINERALWA": "MINERALWASSER", "MED": "MEDIUM", "CLASS": "CLASSIC", "APFELSCH": "APFELSCHORLE",
    "MULTIV": "MULTIVITAMIN", "ENERGYDRI": "ENERGYDRINK", "KAFFEEKAPS": "KAFFEEKAPSELN", "MILCHSCHN": "MILCHSCHNITTE",
    "SCHOKORIEG": "SCHOKORIEGEL", "GUMMIBAER": "GUMMIBAERCHEN", "TORTILLACH": "TORTILLACHIPS",
    "PAPRIKACH": "PAPRIKACHIPS", "KARTOFFELS": "KARTOFFELSALAT", "NUDELS": "NUDELSALAT",
    "WEINTRAUB": "WEINTRAUBEN", "SALATGU": "SALATGURKE", "STRAUCHTOM": "STRAUCHTOMATEN", "ROMATOM": "ROMATOMATEN",
    "SPEISEKARTOFF": "SPEISEKARTOFFELN", "FESTK": "FESTKOCHEND", "MEHLIGK": "MEHLIGKOCHEND", "ZUCCH": "ZUCCHINI",
    "BLUMENK": "BLUMENKOHL", "BROKK": "BROKKOLI", "EISBERGS": "EISBERGSALAT",
    "GRATINK": "GRATINKAESE", "REIBEK": "REIBEKAESE", "SCHEIBENK": "SCHEIBENKAESE",
    "KAESEAUFSCHN": "KAESEAUFSCHNITT", "FRUCHTJOGH": "FRUCHTJOGHURT", "NATURJOGH": "NATURJOGHURT",
    "GRIECH": "GRIECHISCHER", "MARGAR": "MARGARINE", "STREICHF": "STREICHFETT",
    "FISCHST": "FISCHSTAEBCHEN", "RAHMSPIN": "RAHMSPINAT", "KROK": "KROKETTEN", "BACKOFENP": "BACKOFENPOMMES",
    "DUSCHGE": "DUSCHGEL", "MONTEMEGA": "MONTE MEGA", "LAMIAGRANDEMARGH": "LA MIA GRANDE MARGHERITA",
    "LAMIAGRANDESALAM": "LA MIA GRANDE SALAMI", "WEICHSPUEL": "WEICHSPUELER", "KOFF": "KOFFEIN", "KR": "KRAEUTER", "BW": "BESTE WAHL", "FET": "FETA", "BUTTERBAGUETT": "BUTTERBAGUETTE",
    "MARMEL": "MARMELADE", "KONFIT": "KONFITUERE", "ERDB": "ERDBEER", "FRUCHTAUFSTR": "FRUCHTAUFSTRICH",
    "NUSSNOUG": "NUSSNOUGAT", "KARTOFFELSAL": "KARTOFFELSALAT", "KNOBL": "KNOBLAUCH", "TOMATENSOS": "TOMATENSOSSE", "TAFELWA": "TAFELWASSER", "TAFELW": "TAFELWASSER",
    "KNUSPERMUE": "KNUSPERMUESLI", "MUE": "MUESLI", "SCHO": "SCHOKO", "TORTELL": "TORTELLINI",
    "FRUCHTZW": "FRUCHTZWERGE",
    # Allgemein
    "STK": "STUECK", "PCK": "PACKUNG", "PKG": "PACKUNG", "BTL": "BEUTEL", "FL": "FLASCHE", "DS": "DOSE",
    "GL": "GLAS", "KL": "KLEIN", "GR": "GROSS", "NAT": "NATUR", "ORIG": "ORIGINAL", "KLASS": "KLASSISCH",
    "GESCHN": "GESCHNITTEN", "SCHB": "SCHEIBEN", "SCHEIB": "SCHEIBEN", "SCHEIBE": "SCHEIBEN",
    "JG": "JUNG", "MITTELA": "MITTELALT", "GER": "GERIEBEN", "GERIEB": "GERIEBEN", "STUECKE": "STUECKE",
    "SORT": "SORTIERT", "VERSCH": "VERSCHIEDENE",
}

# Anzeige: Wörter, die nicht einfach groß/klein geschrieben werden sollen
_DISPLAY_CASE = {
    "BIO": "Bio", "H-MILCH": "H-Milch", "TK": "TK", "DM": "dm", "DMBIO": "dmBio", "JA": "ja!", "XXL": "XXL",
    "UHT": "UHT", "REWE": "REWE", "ACE": "ACE", "BRAEBURN": "Braeburn", "BBQ": "BBQ", "ESL": "ESL", "MSC": "MSC", "ASC": "ASC", "COCA": "Coca", "COLA": "Cola", "IPA": "IPA",
}
_DISPLAY_LOWER = {"MIT", "OHNE", "UND", "IN", "AUS", "VON", "AUF", "ODER", "NATUR", "GESCHNITTEN", "GERIEBEN",
                  "KLEIN", "GROSS", "JUNG", "MITTELALT", "FETTARM", "LAKTOSEFREI", "SORTIERT", "KLASSISCH",
                  "GEMISCHT", "GEKOCHT", "VERSCHIEDENE", "FRISCHE", "ROT", "GELB", "GRUEN", "WEISS"}
_UMLAUT_BACK = [("AE", "Ä"), ("OE", "Ö"), ("UE", "Ü")]
# Wörter, in denen AE/OE/UE KEIN Umlaut ist
_NO_UMLAUT = re.compile(r"(UETT|UET$|QUE|AUE|EUE|BLUE|TRUE|POET|OBOE|ISRAEL|MICHAEL|MANUEL|SAMUEL|DUELL|DUETT|"
                        r"STEUE|TREUE|NEUE|FEUE|SOEHN|COE|BOE|ZOE|JOE|AERO|MAEL|AEL$|UEL$|UEN$)")


def _pretty_word(word: str) -> str:
    if word in _DISPLAY_CASE:
        return _DISPLAY_CASE[word]
    w = word
    if not _NO_UMLAUT.search(w):
        for a, b in _UMLAUT_BACK:
            w = w.replace(a, b)
    if word in _DISPLAY_LOWER:
        return w.lower()
    return w[:1] + w[1:].lower()


def _pretty_size(token: str) -> str:
    m = re.match(r"^(\d+(?:[.,]\d+)?)([A-Z%]+)$", token)
    if m:
        unit = m.group(2).lower()
        unit = {"gr": "g", "ltr": "l", "stk": "Stk", "st": "Stk", "er": "er"}.get(unit, unit)
        return f"{m.group(1)}{unit}" if unit in ("%", "er") else f"{m.group(1)} {unit}"
    return token.lower()


# Zwei Kürzel, die nur zusammen Sinn ergeben ("GR.ART" = griechische Art, nicht "groß")
PAIR_ABBREVIATIONS: dict[tuple[str, str], str] = {
    ("GR", "ART"): "GRIECHISCHE ART", ("GRIECH", "ART"): "GRIECHISCHE ART", ("SCHAF", "FET"): "SCHAFSKAESE FETA",
    ("SCHAF", "FETA"): "SCHAFSKAESE FETA", ("H", "MILCH"): "H-MILCH", ("JA", "NATUR"): "JA NATUR",
}

_GLUED_SIZE = re.compile(r"(?<=[A-Z]{3})(?=\d+[.,]?\d*(?:%|(?:G|KG|ML|L|CL|ER)(?![A-Z])))")


def expand_tokens(normalized: str) -> list[str]:
    """Normalisierte Wörter mit aufgelösten Abkürzungen (Größenangaben bleiben drin).

    Angeklebte Mengen werden abgetrennt: "MILD0,1%" -> "MILD", "0,1%".
    """
    out: list[str] = []
    raw = _GLUED_SIZE.sub(" ", normalized).split()
    i = 0
    while i < len(raw):
        pair = PAIR_ABBREVIATIONS.get((raw[i], raw[i + 1])) if i + 1 < len(raw) else None
        if pair:
            out.extend(pair.split())
            i += 2
            continue
        out.extend(ABBREVIATIONS.get(raw[i], raw[i]).split())
        i += 1
    return out


@lru_cache(maxsize=20000)
def display_name(raw_name: str) -> str:
    """Lesbarer Name: 'BIO VOLLM. 3,8% 1L' -> 'Bio Vollmilch 3,8% 1 l'.

    Namen, die schon in normaler Schreibweise auf dem Bon stehen (dm, Rossmann, Amazon), bleiben wie sie sind.
    """
    raw = raw_name.strip()
    letters = [c for c in raw if c.isalpha()]
    if letters and sum(c.islower() for c in letters) / len(letters) > 0.3:
        return raw
    words = []
    for t in expand_tokens(normalize(raw)):
        words.append(_pretty_size(t) if _SIZE_TOKEN.match(t) or re.match(r"^\d", t) else _pretty_word(t))
    return " ".join(words) or raw


# --------------------------------------------------------------------------- Regeln

# Gewicht: 1 = schwach (Geschmack, Obst/Gemüse – oft nur Zusatz), 2 = normal,
#          3 = Produktart (bestimmt, was es ist), 4 = Marke/eindeutig, 9 = Pfand.
# Schreibweise: normalisiert (ohne Umlaute). Wörter mit weniger als 5 Buchstaben müssen am Wortanfang
# stehen (sonst steckt "EI" in "REIS"); "=WORT" heißt: exakt dieses Wort.
_RULE_TEXT: list[tuple[str, int, str]] = [
    ("pf", 9, "PFAND LEERGUT EINWEG MEHRWEG =EW =MW FLASCHENPFAND KASTENPFAND"),
    # ---- Obst & Gemüse (schwach: oft nur Geschmack)
    ("og", 1, """APFEL AEPFEL BANANE BIRNE BIRNEN ORANGE ORANGEN MANDARINE CLEMENTINE ZITRONE LIMETTE GRAPEFRUIT
        ERDBEER HIMBEER HEIDELBEER BLAUBEER BROMBEER JOHANNISBEER KIRSCH TRAUBE WEINTRAUBE PFIRSICH NEKTARINE
        APRIKOSE PFLAUME ZWETSCHGE MANGO ANANAS MELONE KIWI AVOCADO GRANATAPFEL FEIGE PAPAYA MARACUJA KOKOS
        TOMATE TOMATEN GURKE PAPRIKA ZWIEBEL KNOBLAUCH KARTOFFEL KAROTTE MOEHRE ZUCCHINI AUBERGINE BROKKOLI
        BROCCOLI BLUMENKOHL KOHL KOHLRABI SPINAT SALAT RUCOLA FELDSALAT CHAMPIGNON PILZE LAUCH PORREE SELLERIE
        RADIESCHEN RETTICH SPARGEL ROTE =BETE INGWER PETERSILIE SCHNITTLAUCH BASILIKUM KRAEUTER SUPPENGRUEN
        FENCHEL PASTINAKE KUERBIS SUESSKARTOFFEL MAIS ERBSEN BOHNEN CHILI JALAPENO""" ),
    ("og", 3, "WEINTRAUBE WEINTRAUBEN WASSERMELONE ROSENKOHL"),
    ("og", 2, "OBST GEMUESE EISBERGSALAT ROMANASALAT SALATHERZEN BLATTSALAT SPEISEKARTOFFELN FRUEHKARTOFFELN"),
    # ---- Brot & Backwaren
    ("bb", 3, """BROT BROETCHEN BROTCHEN SEMMEL WECKEN SCHRIPPE BAGUETTE CIABATTA CROISSANT BREZEL BREZN LAUGEN
        TOAST TOASTBROT KNAECKEBROT ZWIEBACK KUCHEN TORTE MUFFIN DONUT BERLINER PLUNDER CROISSANTS BAGEL
        WRAPS TORTILLA FLADENBROT PITA BROETCHEN BACKWAREN BAECKER CHURROS STRUDEL TARTE BLAETTERTEIG PIZZATEIG
        KNOBLAUCHBAGUETTE AUFBACK"""),
    # ---- Milch, Käse, Eier
    ("mk", 2, """MILCH VOLLMILCH H-MILCH BUTTER MARGARINE JOGHURT JOGURT QUARK SKYR KEFIR BUTTERMILCH SAHNE SCHMAND
        CREME =FRAICHE SCHLAGSAHNE KAESE GOUDA EDAMER EMMENTALER MOZZARELLA FETA PARMESAN PARMIGIANO GRANA
        CAMEMBERT BRIE HALLOUMI MASCARPONE RICOTTA BERGKAESE TILSITER LEERDAMMER BABYBEL PHILADELPHIA FRISCHKAESE
        SCHMELZKAESE HUETTENKAESE =EIER =EI EIERN FREILANDEIER BODENHALTUNG PUDDING DESSERT MILCHREIS GRIESSBRAEI
        SOJADRINK HAFERDRINK MANDELDRINK OATLY ALPRO LAKTOSEFREI MILBONA WEIHENSTEPHAN MUELLER =ZOTT EHRMANN
        LANDLIEBE ARLA PATROS GOLDSTEIG HOCHLAND MONTE BAERENMARKE ALMIGHURT FRUCHTZWERGE DANONINO EXQUISA BRESSO GERVAIS
        SPEISEQUARK MAGERQUARK GRIESSPUDDING GRATINKAESE REIBEKAESE SCHEIBENKAESE KAESEAUFSCHNITT KERRYGOLD DANONE ACTIVIA BECHERGLAS"""),
    # ---- Fleisch, Wurst, Fisch
    ("fw", 2, """FLEISCH HACK HACKFLEISCH RIND RINDER RINDERHACK SCHWEIN SCHWEINE SCHNITZEL STEAK FILET GULASCH
        KOTELETT BRATEN HAEHNCHEN HUEHNCHEN HUHN GEFLUEGEL PUTE PUTEN ENTE LAMM KALB WURST WUERSTCHEN BRATWURST
        WIENER BOCKWURST SALAMI SCHINKEN KOCHSCHINKEN SPECK BACON LEBERWURST LEBERKAESE AUFSCHNITT MORTADELLA
        CHORIZO MERGUEZ CEVAPCICI FRIKADELLE BULETTE NUGGETS DOENER GYROS FISCH LACHS THUNFISCH FORELLE KABELJAU
        SEELACHS GARNELEN SHRIMPS MATJES HERING SARDINEN SURIMI FISCHSTAEBCHEN WIESENHOF RUEGENWALDER HERTA
        GUTSHOF METT FLEISCHWURST GEFLUEGELWURST LYONER TEEWURST HAEHNCHENBRUST
        BRUSTFILET MINUTENSTEAK HUEFTSTEAK TOFU VEGGIE VEGAN SEITAN TEMPEH"""),
    # ---- Vorrat
    ("vr", 2, """NUDELN PASTA SPAGHETTI PENNE FUSILLI FARFALLE TAGLIATELLE LASAGNE MAKKARONI SPAETZLE GNOCCHI
        TORTELLINI RAVIOLI REIS BASMATI JASMINREIS RISOTTO COUSCOUS BULGUR QUINOA LINSEN KICHERERBSEN
        KIDNEYBOHNEN MEHL ZUCKER PUDERZUCKER OEL OLIVENOEL RAPSOEL SONNENBLUMENOEL ESSIG BALSAMICO SALZ
        PFEFFER GEWUERZ PAPRIKAPULVER ZIMT CURRY OREGANO HEFE BACKPULVER VANILLINZUCKER SPEISESTAERKE
        PASSIERTE PASSATA TOMATENMARK PELATI KONSERVE DOSE NUDELSAUCE TOMATENSAUCE PASTASAUCE
        BRUEHE BOUILLON FOND MAGGI KNORR MIRACOLI BARILLA DE =CECCO ESSIGGURKEN GEWUERZGURKEN
        SAUERKRAUT ROTKOHL APFELMUS KOKOSMILCH MAIS THUNFISCHDOSE BACKMISCHUNG KUCHENMISCHUNG"""),
    # ---- Brotaufstriche (süß und herzhaft)
    ("au", 3, """AUFSTRICH BROTAUFSTRICH MARMELADE KONFITUERE GELEE FRUCHTAUFSTRICH HONIG NUTELLA NUSSNOUGAT
        NUSSNOUGATCREME NUSSCREME SCHOKOCREME HASELNUSSCREME ERDNUSSBUTTER ERDNUSSCREME MANDELMUS CASHEWMUS
        APFELKRAUT RUEBENKRAUT ZUCKERRUEBENSIRUP AHORNSIRUP AGAVENDICKSAFT POWIDL PFLAUMENMUS LEMON =CURD
        AUFSTRICHCREME BROTCREME HUMMUSCREME =PATE LEBERPASTETE"""),
    ("au", 4, "NUTELLA NUDOSSI NUSSPLI BIHOPHAR ZENTIS MAINTAL SCHWARTAU ZWERGENWIESE TARTEX BREITSAMER GRAFSCHAFTER"),
    # ---- Saucen, Dips & Feinkost
    ("sd", 3, """SAUCE SOSSE PESTO =DIP DIPS BRATSOSSE ALLIOLI AIOLI ALIOLI KETCHUP CURRYKETCHUP SENF MAYONNAISE
        MAYO REMOULADE DRESSING SALATDRESSING SALATSOSSE SALATCREME GRILLSAUCE GRILLSOSSE BBQ BARBECUE
        COCKTAILSAUCE KNOBLAUCHSAUCE KNOBLAUCHSOSSE SOJASAUCE SOJASOSSE TERIYAKI SRIRACHA TABASCO CHILISAUCE
        HUMMUS TZATZIKI ZAZIKI GUACAMOLE SALSA AJVAR TAPENADE ANTIPASTI OLIVEN KAPERN PEPERONI SILBERZWIEBELN
        FEINKOST FLEISCHSALAT WURSTSALAT KARTOFFELSALAT NUDELSALAT EIERSALAT THUNFISCHSALAT HERINGSSALAT
        GEFLUEGELSALAT HAEHNCHENSALAT KRAUTSALAT COLESLAW WALDORFSALAT SCHICHTSALAT MEERRETTICH SAHNEMEERRETTICH
        KRAEUTERBUTTER KNOBLAUCHBUTTER BRUSCHETTA"""),
    ("sd", 4, "THOMY HELLMANNS HEINZ DEVELEY HOMANN NADLER BAUTZNER KUEHNE LUEBECA BECKER =FEINKOST"),
    # ---- Müsli & Frühstücksflocken
    ("fr", 3, """MUESLI MUSLI KNUSPERMUESLI SCHOKOMUESLI FRUECHTEMUESLI CORNFLAKES FLAKES HAFERFLOCKEN HAFERFLOCKE
        CEREALIEN PORRIDGE GRANOLA CRUNCHY KNUSPERFLAKES SMACKS POPS CHOCAPIC NESQUIK FROSTIES
        DINKELFLOCKEN SPELTFLOCKEN HIRSEFLOCKEN"""),
    ("fr", 4, "KELLOGGS KOELLN SEITENBACHER DR =KARG VIVIL"),
    # ---- Tiefkühl & Fertig
    ("tk", 4, "LAMIAGRANDE"),
    ("tk", 3, """PIZZA STEINOFENPIZZA TIEFKUEHL =TK FERTIGGERICHT SUPPE EINTOPF RAVIOLIDOSE NUDELSALAT
        KARTOFFELSALAT FERTIGSALAT POMMES MARGHERITA RISTORANTE TRADIZIONALE FREIBERGER =GUSTAVO =GUSTO
        TIEFKUEHLPIZZA BACKOFENPOMMES BRATKARTOFFELN RAHMSPINAT KROKETTEN MAULTASCHEN PIZZABROETCHEN BAGUETTEBROETCHEN FROSTA IGLO
        WAGNER =DR OETKER =ALBERTO BUITONI FRISCHETHEKE SANDWICH SUSHI BOWL LASAGNE MIKROWELLE KROKETTEN
        ROESTI KARTOFFELPUFFER GEMUESEPFANNE"""),
    # ---- Süßes
    ("sw", 2, """SCHOKOLADE SCHOKO SCHOKORIEGEL PRALINE PRALINEN BONBON BONBONS GUMMI GUMMIBAERCHEN FRUCHTGUMMI
        LAKRITZ KAUGUMMI KEKSE KEKS COOKIES WAFFEL WAFFELN RIEGEL MARZIPAN LEBKUCHEN SPEKULATIUS DOMINOSTEINE
        STOLLEN EIS EISCREME EISKONFEKT CREPES DESSERTS NASCHEREI SUESSWAREN MOUSSE PUDDING"""),
    ("sw", 4, "MILCHSCHNITTE PINGUI KINDERRIEGEL KINDERSCHOKOLADE MANNER HACHEZ"),
    ("sw", 4, """MILKA HARIBO RITTER =SPORT LINDT KINDER FERRERO RAFFAELLO DUPLO HANUTA SNICKERS MARS TWIX BOUNTY
        KITKAT MAOAM TROLLI KATJES NIMM2 WERTHERS MENTOS TICTAC =TIC =TAC LEIBNIZ BAHLSEN PRINZEN OREO
        MERCI TOFFIFEE MON =CHERI MUELLERMILCH LANGNESE MAGNUM CORNETTO BEN =JERRYS HAEAGEN
        KNOPPERS YOGURETTE LION MILKYWAY M&M STORCK"""),
    # ---- Knabbereien
    ("sn", 3, """CHIPS KARTOFFELCHIPS TORTILLACHIPS NACHOS FLIPS ERDNUSSFLIPS SALZSTANGEN BREZELN CRACKER POPCORN
        NUESSE ERDNUESSE CASHEW CASHEWKERNE MANDELN WALNUESSE PISTAZIEN STUDENTENFUTTER TRAILMIX KNABBER"""),
    ("sn", 4, "PRINGLES LORENZ CHIO FUNNY =FRISCH CRUNCHIPS LAYS PEPSICO ULTJE SEEBERGER"),
    # ---- Wasser, Saft, Softdrinks
    ("ws", 3, """WASSER MINERALWASSER SPRUDEL SAFT NEKTAR SCHORLE APFELSCHORLE LIMONADE LIMO COLA FANTA SPRITE
        PEPSI MEZZO EISTEE ICETEA ENERGYDRINK ENERGY SMOOTHIE TONIC GINGER =ALE BITTER LEMON
        DIRECTSAFT DIREKTSAFT ORANGENSAFT APFELSAFT MULTIVITAMIN =SPEZI FRITZ CLUB =MATE MATE
        KOFFEIN =SHOT SPRUDELWASSER TAFELWASSER =ACE TRUNK FRUCHTSAFTGETRAENK"""),
    ("ws", 4, """COCA COCACOLA =RED =BULL REDBULL MONSTER GEROLSTEINER VOLVIC EVIAN ADELHOLZENER SELTERS
        VILSA BAD =VILBEL HOHES =C GRANINI CAPRI VALENSINA RAUCH PUNICA LIPTON SCHWEPPES BIONADE CAPRISONNE
        PAULANER =SPEZI"""),
    # ---- Kaffee & Tee
    ("kt", 3, """KAFFEE ESPRESSO CAPPUCCINO LATTE KAFFEEBOHNEN KAFFEEPADS TEE TEEBEUTEL KAKAO
        INSTANTKAFFEE CREMA LUNGO KAFFEEKAPSELN KAFFEEFILTER"""),
    ("kt", 4, "JACOBS TCHIBO DALLMAYR MELITTA LAVAZZA SENSEO NESPRESSO DOLCE =GUSTO TEEKANNE MESSMER ONNO KRONUNG"),
    # ---- Alkohol
    ("al", 3, """BIER PILS PILSENER HELLES WEISSBIER HEFEWEIZEN RADLER ALSTER BOCKBIER
        WEIN ROTWEIN WEISSWEIN ROSE ROSEWEIN SEKT PROSECCO CHAMPAGNER SCHAUMWEIN WODKA VODKA GIN RUM WHISKY
        WHISKEY LIKOER SCHNAPS APEROL CAMPARI LIMONCELLO AMARETTO TEQUILA COCKTAIL CIDRE GLUEHWEIN
        WEINSCHORLE HUGO SPRIZZ"""),
    ("al", 2, "WEIZEN WEIZENBIER"),
    ("al", 4, """BECKS KROMBACHER WARSTEINER BITBURGER VELTINS JEVER HEINEKEN CORONA AUGUSTINER TEGERNSEER
        ERDINGER FRANZISKANER OETTINGER RADEBERGER HASSERODER ASTRA FLENSBURGER ROTHAUS GOESSER LUEBZER
        JAEGERMEISTER BACARDI SMIRNOFF ABSOLUT HENKELL ROTKAEPPCHEN FREIXENET MUMM"""),
    # ---- Körperpflege
    ("kp", 3, """DUSCHGEL DUSCHE SHAMPOO SPUELUNG HAARKUR SEIFE FLUESSIGSEIFE HANDSEIFE ZAHNPASTA ZAHNCREME
        ZAHNBUERSTE ZAHNSEIDE MUNDSPUELUNG DEO DEODORANT DEOROLLER DEOSPRAY RASIERER RASIERKLINGEN RASIERSCHAUM
        RASIERGEL BODYLOTION LOTION GESICHTSCREME HANDCREME SONNENCREME SONNENSCHUTZ LIPPENPFLEGE
        LABELLO MASCARA LIPPENSTIFT NAGELLACK WATTEPADS WATTESTAEBCHEN ABSCHMINK TAMPONS BINDEN
        SLIPEINLAGEN HAARGEL HAARSPRAY HAARFARBE KOERPERPFLEGE PARFUM PFLEGE TASCHENTUECHER"""),
    ("kp", 4, """NIVEA BALEA ALVERDE DOVE AXE REXONA GARNIER SCHAUMA SYOSS PANTENE ELSEVE LOREAL GILLETTE
        WILKINSON COLGATE ELMEX ARONAL ODOL BLENDAX SENSODYNE DONTODENT ORAL-B ORALB CD =ISANA SEBAMED
        EUCERIN BEBE TEMPO =SOFTIS ALWAYS =OB TEREZIA CATRICE ESSENCE MAYBELLINE NYX"""),
    # ---- Gesundheit
    ("ge", 3, """PFLASTER VERBAND TABLETTEN KAPSELN IBUPROFEN PARACETAMOL ASPIRIN NASENSPRAY HUSTENSAFT
        HUSTENBONBON HALSTABLETTEN VITAMIN VITAMINE MAGNESIUM ZINK NAHRUNGSERGAENZUNG KONDOME SCHWANGERSCHAFTSTEST
        DESINFEKTION FIEBERTHERMOMETER MEDIKAMENT ARZNEI REZEPT ZUZAHLUNG TROPFEN SALBE AUGENTROPFEN BRILLE
        KONTAKTLINSEN LINSENREINIGER"""),
    ("ge", 4, "HANSAPLAST DOPPELHERZ MIVOLIS DAS =GESUNDE =PLUS ORTHOMOL VOLTAREN WICK GRIPPOSTAD"),
    # ---- Baby
    ("ba", 3, "WINDELN FEUCHTTUECHER BABYNAHRUNG BABYBREI MILUPA PAMPERS BABYLOVE HIPP ALETE BEBIVITA APTAMIL"),
    # ---- Putz & Waschmittel
    ("re", 3, """SPUELMITTEL SPUELMASCHINENTABS SPUELTABS GESCHIRRSPUEL KLARSPUELER REGENERIERSALZ WASCHMITTEL
        COLORWASCHMITTEL VOLLWASCHMITTEL WASCHPULVER WASCHGEL WEICHSPUELER FLECKENTFERNER ENTKALKER REINIGER
        ALLZWECKREINIGER BADREINIGER GLASREINIGER WC-REINIGER WCREINIGER KLOREINIGER ABFLUSSREINIGER
        SCHEUERMILCH ESSIGREINIGER PUTZMITTEL SCHWAMM SCHWAEMME SPUELSCHWAMM PUTZTUCH MIKROFASER LAPPEN
        WC-STEIN WCSTEIN DUFTSPUELER ENTFETTER SPUELMASCHINE GESCHIRRSPUELMITTEL"""),
    ("re", 4, """DENKMIT FROSCH PRIL FAIRY SOMAT FINISH CALGON PERSIL ARIEL LENOR VANISH SAGROTAN DOMESTOS
        CILLIT =BANG MEISTER =PROPER DANKLORIX GLORIX WC-ENTE WCENTE BREF AJAX VIAKAL SIDOLIN TANDIL"""),
    # ---- Haushaltsbedarf
    ("vb", 3, """TOILETTENPAPIER KLOPAPIER KUECHENROLLE KUECHENTUECHER SERVIETTEN MUELLBEUTEL MUELLSACK
        ALUFOLIE FRISCHHALTEFOLIE BACKPAPIER GEFRIERBEUTEL ZIPPBEUTEL BATTERIEN BATTERIE GLUEHBIRNE LEUCHTMITTEL
        LED-LAMPE KERZEN TEELICHTER STREICHHOELZER FEUERZEUG KABELBINDER KLEBEBAND TESAFILM TRAGETASCHE
        TRAGETUETE TASCHE TUETE PAPIERTUETE MEHRWEGTASCHE EINKAUFSTASCHE GRILLKOHLE ANZUENDER STAUBSAUGERBEUTEL
        SCHREIBWAREN KUGELSCHREIBER COLLEGEBLOCK DRUCKERPAPIER BRIEFUMSCHLAG GESCHENKPAPIER"""),
    ("vb", 4, "TOPPITS SWIRL DURACELL VARTA TESA ZEWA =HAKLE CHARMIN"),
    # ---- Wohnen, Baumarkt, Garten
    ("wo", 3, """BLUMEN STRAUSS PFLANZE PFLANZEN BLUMENERDE ERDE DUENGER BLUMENTOPF ORCHIDEE TULPEN ROSEN
        WERKZEUG SCHRAUBEN DUEBEL BOHRER FARBE WANDFARBE PINSEL SILIKON KLEBER LEIM SCHLAUCH GARTEN
        MOEBEL REGAL LAMPE TEPPICH VORHANG GARDINE KISSEN DECKE BETTWAESCHE HANDTUCH GESCHIRR TELLER TASSE
        BESTECK TOPF PFANNE AUFBEWAHRUNG DEKO DEKORATION BILDERRAHMEN"""),
    # ---- Tierbedarf
    ("ti", 3, """KATZENFUTTER HUNDEFUTTER TIERFUTTER KATZENSTREU STREU NASSFUTTER TROCKENFUTTER LECKERLI
        KAUSTANGE VOGELFUTTER FISCHFUTTER WHISKAS FELIX SHEBA GOURMET PEDIGREE CESAR KITEKAT FRISKIES
        PURINA ROYAL =CANIN PERFECT =FIT"""),
    # ---- Elektronik
    ("el", 3, """KABEL LADEKABEL USB LADEGERAET NETZTEIL KOPFHOERER EARBUDS LAUTSPRECHER HDMI ADAPTER
        SPEICHERKARTE USB-STICK FESTPLATTE SSD MAUS TASTATUR MONITOR SMARTPHONE HANDY HUELLE SCHUTZFOLIE
        POWERBANK TABLET LAPTOP NOTEBOOK DRUCKER TONER PATRONE ROUTER SMART HOME STECKDOSE STECKDOSENLEISTE
        VERLAENGERUNG"""),
    # ---- Kleidung
    ("kl", 3, """SOCKEN STRUEMPFE STRUMPFHOSE UNTERHOSE BOXERSHORTS SHIRT T-SHIRT TSHIRT HEMD BLUSE PULLOVER
        PULLI HOODIE JACKE HOSE UNTERWAESCHE JEANS KLEID ROCK SCHUHE SNEAKER STIEFEL MUETZE SCHAL HANDSCHUHE GUERTEL"""),
    # ---- Medien & Spiele
    ("me", 3, """ZEITSCHRIFT ZEITUNG MAGAZIN BUCH TASCHENBUCH ROMAN COMIC SPIEL SPIELE SPIELZEUG PUZZLE
        LEGO PLAYMOBIL GUTSCHEIN GUTHABEN GESCHENKKARTE PSC PAYSAFE STEAM PLAYSTATION XBOX NINTENDO
        SPIEGEL STERN FOCUS =BILD KICKER TV-ZEITSCHRIFT FERNSEHZEITSCHRIFT LOTTO EUROJACKPOT RUBBELLOS"""),
    # ---- Kraftstoff
    ("kr", 3, """=SUPER =E10 =E5 SUPERPLUS DIESEL BENZIN KRAFTSTOFF ULTIMATE =V-POWER VPOWER LADESTROM
        ADBLUE AD-BLUE AUTOGAS LPG ZAPFSAEULE"""),
    # ---- ÖPNV, Parken, Auto
    ("oe", 3, """FAHRKARTE FAHRSCHEIN TICKET EINZELFAHRT TAGESKARTE DEUTSCHLANDTICKET BAHNCARD PARKEN
        PARKSCHEIN PARKGEBUEHR PARKHAUS WAESCHE AUTOWAESCHE WASCHANLAGE WASCHSTRASSE SCHEIBENREINIGER
        FROSTSCHUTZ MOTOROEL SCHEIBENWISCHER MAUT VIGNETTE"""),
    # ---- Gastro
    ("ga", 3, """MENUE MENU GETRAENK TRINKGELD BEDIENUNG GEDECK =TISCH VORSPEISE HAUPTSPEISE NACHSPEISE
        BURGER CHEESEBURGER PORTION KAEPSELE LATTE =MACCHIATO FLAT =WHITE"""),
    # ---- Handwerk & Dienstleistungen
    ("hw", 3, """ARBEITSZEIT ARBEITSLOHN MONTAGE ANFAHRT ANFAHRTSPAUSCHALE MATERIAL STUNDENLOHN SERVICE
        DIENSTLEISTUNG REPARATUR WARTUNG INSPEKTION REINIGUNG ENTSORGUNG LIEFERUNG VERSAND VERSANDKOSTEN
        PORTO BRIEFMARKE GEBUEHR HAARSCHNITT FRISEUR WASCHEN =SCHNEIDEN FOEHNEN"""),
    # ---- Tabak
    ("ta", 3, """ZIGARETTEN ZIGARETTE TABAK DREHTABAK FILTERTIPS BLAETTCHEN LONGPAPERS MARLBORO CAMEL =LUCKY
        =STRIKE GAULOISES WINSTON =L&M JOHN =PLAYER PALL =MALL VAPE LIQUID ESSENZ HEETS IQOS TEREA"""),
]

# Wenn eine Position mit diesen Wörtern beginnt und negativ ist, gehört sie zur Position davor.
DISCOUNT = re.compile(
    r"^(RABATT|PREISVORTEIL|SOFORTRABATT|AKTIONSRABATT|COUPON|GUTSCHEIN|NACHLASS|ERMAESSIGUNG|REDUZIERT|"
    r"PAYBACK|BONUS|PREISNACHLASS|MENGENRABATT|STAFFELRABATT|MITARBEITERRABATT|DISCOUNT|PREISAENDERUNG|"
    r"STORNO|ANGEBOT|AKTION|LIDL PLUS|KAUFLAND CARD|10%|20%|25%|30%|50%)|(RABATT|COUPON|NACHLASS|VORTEIL)",
)


PFAND_WORD = re.compile(r"\b(PFAND|LEERGUT)\b")


@dataclass(frozen=True)
class _Rule:
    keyword: str  # normalisiert, ggf. mehrere Wörter
    code: str
    weight: int
    exact: bool


def _build_rules() -> list[_Rule]:
    rules: list[_Rule] = []
    for code, weight, text in _RULE_TEXT:
        assert code in SUBCATEGORIES, code
        # "=COCA" sind Einzelwörter, mehrere "=A =B" hintereinander zusammen sind KEINE Phrase.
        for kw in text.split():
            exact = kw.startswith("=")
            rules.append(_Rule(normalize(kw.lstrip("=")), code, weight, exact))
    return rules


RULES = _build_rules()
# Mehrwortmarken, die als Phrase gesucht werden
_PHRASES: list[_Rule] = [
    _Rule(normalize(p), c, 4, False)
    for p, c in [
        ("RITTER SPORT", "sw"), ("KINDER RIEGEL", "sw"), ("BEN JERRY", "sw"), ("MON CHERI", "sw"),
        ("COCA COLA", "ws"), ("RED BULL", "ws"), ("HOHES C", "ws"), ("BAD VILBEL", "ws"), ("CLUB MATE", "ws"),
        ("DOLCE GUSTO", "kt"), ("CREME FRAICHE", "mk"), ("DR OETKER", "tk"), ("DE CECCO", "vr"),
        ("MEISTER PROPER", "re"), ("CILLIT BANG", "re"), ("ROYAL CANIN", "ti"), ("PERFECT FIT", "ti"),
        ("LUCKY STRIKE", "ta"), ("PALL MALL", "ta"), ("JOHN PLAYER", "ta"), ("FUNNY FRISCH", "sn"),
        ("ROTE BETE", "og"), ("DAS GESUNDE PLUS", "ge"), ("LATTE MACCHIATO", "kt"), ("FLAT WHITE", "kt"),
        ("MAKE UP", "kp"), ("V POWER", "kr"), ("GINGER ALE", "ws"), ("BITTER LEMON", "ws"),
        ("EISTEE", "ws"), ("ICE TEA", "ws"), ("TIC TAC", "sw"), ("LA MIA GRANDE", "tk"),
    ]
]


# Steuersatz als Hinweis: Lebensmittel haben 7 %, Getränke (außer Milch) und alles, was kein Lebensmittel ist, 19 %.
# Auf dem REWE-Bon steht das als A (19 %) / B (7 %) hinter jedem Preis. Passt ein Treffer nicht zum Steuersatz,
# zählt er deutlich weniger ("9 WEIZEN BROETCH" mit 7 % ist kein Bier).
NOT_AT_7: frozenset[str] = frozenset({"ws", "al", "kp", "ge", "re", "vb", "el", "kl", "kr", "oe", "ta", "pf", "hw"})
NOT_AT_19: frozenset[str] = frozenset({"og", "bb", "mk", "fw", "vr", "au", "sd", "fr", "tk", "sw", "sn"})
TAX_PENALTY = 3
# Ohne jeden Treffer: die wahrscheinlichsten Kategorien je Steuersatz (für die Schnellauswahl)
TAX_DEFAULTS = {7.0: ["vr", "mk", "og", "sw", "fw", "bb"], 19.0: ["ws", "kp", "re", "vb", "al", "so"]}


def tax_fits(code: str, vat: float | None) -> bool:
    if vat is None:
        return True
    if abs(vat - 7) < 0.5:
        return code not in NOT_AT_7
    if abs(vat - 19) < 0.5:
        return code not in NOT_AT_19
    return True


@dataclass(frozen=True)
class Match:
    code: str
    keyword: str
    weight: float  # x,5 = abgeschnittenes Wort: etwas schwächer als ein ganzer Treffer


def _token_match(tok: str) -> Match | None:
    """Bester Treffer in EINEM Wort: der am weitesten hinten endet (Kompositum-Kopf), dann der längste."""
    best: tuple | None = None
    found: Match | None = None
    for r in RULES:
        kw = r.keyword
        if r.exact or len(kw) < 4:
            if tok != kw:
                continue
            end = len(tok)
        elif len(kw) == 4:
            # kurze Wörter nur am Anfang oder Ende ("SAFT" in KIRSCHSAFT, nicht "EIER" in BREIERN)
            if tok.startswith(kw):
                end = 4
            elif tok.endswith(kw):
                end = len(tok)
            else:
                continue
        else:
            pos = tok.rfind(kw)
            if pos < 0:
                continue
            end = pos + len(kw)
        score = (end, len(kw), r.weight)
        if best is None or score > best:
            best, found = score, Match(r.code, kw, r.weight)
    if found is not None and best[0] < len(tok) - 3:
        for start in range(1, len(tok) - 4):
            suffix = tok[start:]
            for r in RULES:
                if not r.exact and len(r.keyword) >= 6 and len(r.keyword) > len(suffix) and r.keyword.startswith(suffix):
                    score = (len(tok), len(r.keyword), r.weight - 1.5)
                    if score > best:
                        best, found = score, Match(r.code, r.keyword, r.weight - 1.5)
            if best[0] == len(tok):
                break
    if len(tok) >= 6 and (found is None or best[0] < len(tok)):
        # Wort endet nicht auf einem Treffer: vielleicht abgeschnitten ("TORTELL" -> TORTELLINI statt TORTE)
        for r in RULES:
            if not r.exact and len(r.keyword) > len(tok) and r.keyword.startswith(tok):
                score = (len(tok), len(r.keyword), r.weight - 1.5)
                if best is None or score > best:
                    best, found = score, Match(r.code, r.keyword, r.weight - 1.5)
    return found


@lru_cache(maxsize=4096)
def _suffix_prefix_match(tok: str) -> Match | None:
    """Abgeschnittenes Wortende in einem Kompositum: "LAMIAGRANDEMARGH" endet auf den Anfang von MARGHERITA."""
    best: Match | None = None
    for start in range(1, len(tok) - 4):
        suffix = tok[start:]
        for r in RULES:
            if not r.exact and len(r.keyword) >= 6 and len(r.keyword) > len(suffix) and r.keyword.startswith(suffix):
                if best is None or r.weight > best.weight:
                    best = Match(r.code, r.keyword, r.weight - 1)
        if best:
            return best
    return None


@lru_cache(maxsize=20000)
def rule_candidates(name: str, vat: float | None = None) -> tuple[tuple[tuple, Match], ...]:
    """Alle Regel-Treffer, beste zuerst. Schlüssel: (Gewicht, -Wortposition, Länge)."""
    tokens = [t for t in expand_tokens(normalize(name)) if not _SIZE_TOKEN.match(t)]
    if not tokens:
        return ()
    candidates: list[tuple[tuple, Match]] = []
    joined = " ".join(tokens)
    for r in _PHRASES:
        m = re.search(rf"(^| ){re.escape(r.keyword)}( |$)", joined)
        if m:
            idx = len(joined[: m.start()].split())
            candidates.append(((r.weight, -idx, len(r.keyword)), Match(r.code, r.keyword, r.weight)))
    matched_tokens = set()
    for idx, tok in enumerate(tokens):
        m = _token_match(tok)
        if m:
            matched_tokens.add(idx)
            candidates.append(((m.weight, -idx, len(m.keyword)), m))
    for idx, tok in enumerate(tokens):
        if idx in matched_tokens or len(tok) < 6:
            continue
        # Abgeschnittene Wörter ("SCHLAGSA", "SPUELMASCHINENT"): Wortanfang eines Schlagworts
        for r in RULES:
            if not r.exact and len(r.keyword) > len(tok) and r.keyword.startswith(tok):
                candidates.append(((r.weight - 1.5, -idx, -len(r.keyword)), Match(r.code, r.keyword, r.weight - 1.5)))
        if len(tok) >= 9:
            m = _suffix_prefix_match(tok)
            if m:
                candidates.append(((m.weight, -idx, len(m.keyword)), m))
    if vat is not None:
        candidates = [
            (c if tax_fits(m.code, vat) else (c[0] - TAX_PENALTY, *c[1:]),
             m if tax_fits(m.code, vat) else Match(m.code, m.keyword, m.weight - TAX_PENALTY))
            for c, m in candidates
        ]
    candidates.sort(key=lambda c: c[0], reverse=True)
    return tuple(candidates)


def match_rules(name: str, vat: float | None = None) -> Match | None:
    """Beste Regel für einen Artikelnamen (oder None).

    Pro Wort zählt der Kopf des Kompositums; über die Wörter hinweg das stärkste Gewicht, dann das erste Wort.
    Ist der Steuersatz bekannt, verlieren Treffer, die nicht dazu passen.
    """
    cands = rule_candidates(name, vat)
    if not cands or cands[0][1].weight <= 0:
        return None
    return cands[0][1]


def quick_choices(name: str, vat: float | None, extra: list[str] | None = None, n: int = 4) -> list[str]:
    """Kategorien für die Schnellauswahl beim Zuordnen: Vorschläge, Regel-Treffer, dann typische je Steuersatz."""
    out: list[str] = []
    for code in [*(extra or []), *(m.code for _, m in rule_candidates(name, vat) if m.weight > 0)]:
        if code and code not in out and code != "pf":
            out.append(code)
    if vat is not None:
        key = 7.0 if abs(vat - 7) < 0.5 else 19.0 if abs(vat - 19) < 0.5 else None
        for code in TAX_DEFAULTS.get(key, []):
            if code not in out:
                out.append(code)
    for code in ("vr", "mk", "ws", "sw", "kp", "re"):
        if code not in out:
            out.append(code)
    return out[:n]


# --------------------------------------------------------------------------- Händler

# Händler -> Kategorie für Positionen, die keine Regel trifft. "Laden-Typ" statt Produkt.
MERCHANT_DEFAULTS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(aral|shell|esso|jet|total(energies)?|avia|agip|eni|star tankstelle|orlen|hem|tankstelle|"
                r"raiffeisen tank|westfalen|ionity|ewe go|enbw)\b", re.I), "kr"),
    (re.compile(r"apothek", re.I), "ge"),
    (re.compile(r"\b(dm|rossmann|müller|mueller drogerie|budni|drogerie)\b", re.I), "kp"),
    (re.compile(r"\b(obi|hornbach|bauhaus|toom|hagebau|globus baumarkt|ikea|dehner|jysk|poco|depot|"
                r"kik|tedi|action|nanu nana|blumen)\b", re.I), "wo"),
    (re.compile(r"\b(fressnapf|zoo ?&? ?co|futterhaus)\b", re.I), "ti"),
    (re.compile(r"\b(media ?markt|saturn|cyberport|notebooksbilliger|conrad|apple)\b", re.I), "el"),
    (re.compile(r"\b(h&m|c&a|zara|primark|deichmann|zalando|about you|snipes|tk ?maxx|decathlon)\b", re.I), "kl"),
    (re.compile(r"\b(thalia|hugendubel|mayersche|buchhandlung|game ?stop)\b", re.I), "me"),
    (re.compile(r"\b(bäckerei|baeckerei|backhaus|backwerk|kamps|ditsch|le crobag|steinecke|bäcker)\b", re.I), "bb"),
    (re.compile(r"\b(restaurant|ristorante|pizzeria|trattoria|café|cafe|bistro|imbiss|döner|doener|burger king|"
                r"mcdonald|kfc|subway|starbucks|vapiano|l'osteria|kantine|mensa|bar|kneipe|gaststätte|"
                r"lieferando|wolt|uber eats)\b", re.I), "ga"),
    (re.compile(r"\b(deutsche bahn|db vertrieb|bvg|mvg|hvv|rmv|vrr|kvb|flixbus|apcoa|contipark|parkhaus)\b", re.I), "oe"),
    (re.compile(r"\b(deutsche post|dhl|hermes|friseur|frisör|reinigung|schneiderei|schuhmacher)\b", re.I), "hw"),
]


def merchant_default(merchant: str | None) -> str | None:
    if not merchant:
        return None
    for pat, code in MERCHANT_DEFAULTS:
        if pat.search(merchant):
            return code
    return None


# Vereinheitlichte Händlernamen für die Auswertung ("REWE Markt GmbH", "Rewe City" -> "REWE")
MERCHANT_GROUPS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\brewe\b", re.I), "REWE"),
    (re.compile(r"\bedeka\b|\bmarktkauf\b|\be ?center\b", re.I), "EDEKA"),
    (re.compile(r"\blidl\b", re.I), "Lidl"),
    (re.compile(r"\baldi\s*süd|\baldi\s*sued", re.I), "Aldi Süd"),
    (re.compile(r"\baldi\b", re.I), "Aldi"),
    (re.compile(r"\bkaufland\b", re.I), "Kaufland"),
    (re.compile(r"\bnetto\b(?!\s*(betrag|summe))", re.I), "Netto"),
    (re.compile(r"\bpenny\b", re.I), "Penny"),
    (re.compile(r"\bnorma\b", re.I), "Norma"),
    (re.compile(r"\bglobus\b", re.I), "Globus"),
    (re.compile(r"\breal\b", re.I), "real"),
    (re.compile(r"\btegut\b", re.I), "tegut"),
    (re.compile(r"\bdm[- ]?drogerie|^dm\b", re.I), "dm"),
    (re.compile(r"\brossmann\b", re.I), "Rossmann"),
    (re.compile(r"\bmüller\b|\bmueller\b", re.I), "Müller"),
    (re.compile(r"\bamazon\b", re.I), "Amazon"),
    (re.compile(r"\bikea\b", re.I), "IKEA"),
    (re.compile(r"\baral\b", re.I), "Aral"),
    (re.compile(r"\bshell\b", re.I), "Shell"),
    (re.compile(r"\besso\b", re.I), "Esso"),
]


def merchant_group(merchant: str | None) -> str:
    if not merchant or not merchant.strip():
        return "Unbekannt"
    for pat, name in MERCHANT_GROUPS:
        if pat.search(merchant):
            return name
    return re.sub(r"\s+(GmbH|AG|KG|OHG|UG|e\.?K\.?|SE)(\s*&\s*Co\.?\s*(KG|OHG))?\.?$", "", merchant.strip(), flags=re.I)


# --------------------------------------------------------------------------- Ergebnis

@dataclass
class Categorized:
    code: str | None
    source: str | None  # 'regel', 'haendler', 'rabatt' oder None (unbekannt)
    display: str
    weight: int = 0  # Stärke des Regel-Treffers (1 = schwach, z. B. nur Obst/Geschmack)


def categorize_name(name: str, price: float, merchant: str | None, previous_code: str | None,
                    vat: float | None = None) -> Categorized:
    """Kategorie aus Regeln (ohne gelernte Zuordnungen)."""
    disp = display_name(name)
    norm = " ".join(expand_tokens(normalize(name)))
    shop = merchant_default(merchant)
    if price < 0 and DISCOUNT.search(norm):
        # "RABATT HARIBO" -> Haribo-Kategorie; nur "RABATT" -> Position davor
        rest = DISCOUNT.sub(" ", norm).strip()
        m = match_rules(rest, vat) if rest else None
        if m and m.code != "pf":
            return Categorized(m.code, "rabatt", disp)
        if previous_code and previous_code != "pf":
            return Categorized(previous_code, "rabatt", disp)
    if shop == "ga" and not PFAND_WORD.search(norm):
        return Categorized("ga", "haendler", disp)  # im Restaurant ist auch die Pizza "Gastro"
    m = match_rules(name, vat)
    if m:
        return Categorized(m.code, "regel", disp, m.weight)
    if price < 0 and previous_code and previous_code != "pf":
        return Categorized(previous_code, "rabatt", disp)  # unbenannter Abzug, z. B. "-0,20"
    if shop:
        return Categorized(shop, "haendler", disp)
    return Categorized(None, None, disp)
