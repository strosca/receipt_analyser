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
