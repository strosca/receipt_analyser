import pytest

from app import categories as C


@pytest.mark.parametrize(
    "name, code",
    [
        ("BANANE CHIQUITA", "og"),
        ("BIO VOLLM. 3,8%", "mk"),
        ("GOUDA JG.SCHB.", "mk"),
        ("KNOBLAUCHBAG.", "bb"),
        ("ERDBEERJOGHURT", "mk"),            # Kompositum: Kopf am Ende entscheidet
        ("KARTOFFELCHIPS PAPRIKA", "sn"),    # Produktart schlägt Geschmack
        ("MILKA ALPENMILCH", "sw"),          # Marke schlägt "MILCH"
        ("HEFEWEIZEN", "al"),
        ("WEIZENMEHL 405", "vr"),
        ("TK PIZZA SALAMI", "tk"),
        ("KIRSCHSAFT", "ws"),
        ("COCA COLA 1,0L", "ws"),
        ("PFAND 0,25 EURO", "pf"),
        ("LEERGUT", "pf"),
        ("Denkmit Spülmaschinentabs", "re"),
        ("Balea Duschgel Fresh 300ml", "kp"),
        ("K-CLASSIC TOILETTENP.", "vb"),
        ("HAEHN.BRUSTFIL.", "fw"),
        ("SCHWEINEFILET", "fw"),
        ("WEINTRAUBEN HELL", "og"),
        ("SCHLAGSA", "mk"),                  # abgeschnittenes Wort
        ("Arbeitszeit (Std.)", "hw"),
    ],
)
def test_rules(name, code):
    m = C.match_rules(name)
    assert m is not None and m.code == code, (name, m)


def test_unknown_stays_unknown():
    assert C.match_rules("XYZ SPEZIAL 3") is None


@pytest.mark.parametrize(
    "raw, nice",
    [
        ("BIO VOLLM. 3,8%", "Bio Vollmilch 3,8%"),
        ("GOUDA JG.SCHB.", "Gouda jung Scheiben"),
        ("KNOBLAUCHBAG.", "Knoblauchbaguette"),
        ("GUMMIBAERCHEN 200G", "Gummibärchen 200 g"),
        ("Balea Duschgel Fresh 300ml", "Balea Duschgel Fresh 300ml"),  # schon lesbar: unverändert
    ],
)
def test_display_name(raw, nice):
    assert C.display_name(raw) == nice


def test_discount_follows_named_product_or_previous():
    assert C.categorize_name("RABATT HARIBO", -0.2, "REWE", "mk").code == "sw"
    r = C.categorize_name("RABATT", -0.5, "REWE", "og")
    assert (r.code, r.source) == ("og", "rabatt")


def test_merchant_defaults():
    assert C.categorize_name("Pizza Margherita", 9.5, "Pizzeria Da Mario", None).code == "ga"
    assert C.categorize_name("Super E10", 60, "Aral Tankstelle", None).code == "kr"
    unknown = C.categorize_name("Artikel 4711", 3, "Apotheke am Markt", None)
    assert (unknown.code, unknown.source) == ("ge", "haendler")


def test_merchant_group():
    assert C.merchant_group("REWE Markt GmbH") == "REWE"
    assert C.merchant_group("dm-drogerie markt") == "dm"
    assert C.merchant_group("Bäckerei Schmidt GmbH") == "Bäckerei Schmidt"
    assert C.merchant_group(None) == "Unbekannt"


# --------------------------------------------------------------------------- REWE-eBon, Steuersatz

@pytest.mark.parametrize(
    "name, vat, code",
    [
        # echter Bon vom 27.11.2026
        ("FLEISCHS.KRAEU", 7, "sd"),         # Fleischsalat = Feinkost
        ("JOGHURT MILD0,1%", 7, "mk"),
        ("MONTEMEGA", 7, "mk"),
        ("MILCHSCHNITTE", 7, "sw"),          # nicht "Milch"
        ("LAMIAGRANDEMARGH", 7, "tk"),       # abgeschnittenes MARGHERITA im Kompositum
        ("9 WEIZEN BROETCH", 7, "bb"),       # 7 % -> kein Bier
        ("MILCHREIS", 7, "mk"),
        ("ORANGE+KOFFEIN", 19, "ws"),        # 19 % -> Getränk, nicht Obst
        ("PFAND 0,15 EUR", 19, "pf"),
        ("HOHES C SHOT", 19, "ws"),
        ("PFAND 0,25 EURO", 19, "pf"),
        ("JA! SPUELMASCH.TABS", 19, "re"),
        ("REWE BIO HAFERFL.", 7, "fr"),
        ("HEFEWEIZEN", 19, "al"),
        # Bon vom 14.12.2026 mit Waage
        ("PATROS SCHAF-FET", 7, "mk"),
        ("ALLIOLI", 7, "sd"),
        ("KR.BUTTERBAGUETT", 7, "bb"),       # abgeschnittenes BAGUETTE schlägt BUTTER
        ("BANANE  REWE BW", 7, "og"),        # nicht "BESTE" -> Besteck
        ("APFEL BRAEBURN", 7, "og"),
        ("JOGHURT GR.ART", 7, "mk"),
        ("KNUSPER JOGHURT", 7, "mk"),        # ganzer Treffer schlägt abgeschnittenen (KNUSPERMUESLI)
        ("PIZZA AMORE", 7, "tk"),
        ("BRATKARTOFFELN", 7, "tk"),
        ("ACE-TRUNK", 19, "ws"),
        # neue Kategorien: Aufstriche, Saucen & Feinkost, Müsli
        ("NUTELLA 450G", 7, "au"),
        ("ERDB.KONFITUERE", 7, "au"),
        ("ZENTIS ERDBEER", 7, "au"),          # Marke schlägt Obst
        ("HONIG", 7, "au"),
        ("THOMY MAYO", 7, "sd"),
        ("KETCHUP", 7, "sd"),
        ("HUMMUS NATUR", 7, "sd"),
        ("KARTOFFELSALAT", 7, "sd"),
        ("PESTO GENOVESE", 7, "sd"),
        ("KNUSPERMUE.SCHO", 7, "fr"),
        ("CORNFLAKES", 7, "fr"),
    ],
)
def test_rewe_items_with_vat(name, vat, code):
    m = C.match_rules(name, vat)
    assert m is not None and m.code == code, (name, m)


def test_vat_flips_ambiguous_words():
    assert C.match_rules("WEIZEN", 19).code == "al"
    assert C.match_rules("WEIZEN", 7) is None or C.match_rules("WEIZEN", 7).code != "al"
    assert C.tax_fits("mk", 7.0) and not C.tax_fits("mk", 19.0)
    assert C.tax_fits("ws", None)


def test_quick_choices_follow_vat():
    food = C.quick_choices("XYZ 123", 7.0)
    drinks = C.quick_choices("XYZ 123", 19.0)
    assert len(food) == 4 and food[0] in ("vr", "mk") and "ws" not in food
    assert drinks[0] == "ws" and "mk" not in drinks
    assert C.quick_choices("MILCHSCHNITTE", 7.0)[0] == "sw"


@pytest.mark.parametrize(
    "raw, nice",
    [
        ("FLEISCHS.KRAEU", "Fleischsalat Kräuter"),
        ("JOGHURT MILD0,1%", "Joghurt Mild 0,1%"),
        ("9 WEIZEN BROETCH", "9 Weizen Brötchen"),
        ("H-MILCH 3,5%", "H-Milch 3,5%"),
        ("REWE BIO HAFERFL.", "REWE Bio Haferflocken"),
        ("LAMIAGRANDEMARGH", "La Mia Grande Margherita"),
        ("JOGHURT GR.ART", "Joghurt Griechische Art"),
        ("PATROS SCHAF-FET", "Patros Schafskäse Feta"),
        ("KR.BUTTERBAGUETT", "Kräuter Butterbaguette"),
        ("APFEL BRAEBURN", "Apfel Braeburn"),
    ],
)
def test_rewe_display_names(raw, nice):
    assert C.display_name(raw) == nice
