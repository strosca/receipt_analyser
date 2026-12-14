import pytest

from app.ebon import EbonError, amount, parse_pdf, parse_text

from .helpers import FIXTURES, PDF_DEC, PDF_NOV


def test_amount():
    assert amount("1,49") == 1.49
    assert amount("-0,75") == -0.75
    assert amount("0,50-") == -0.5
    assert amount("1.234,56") == 1234.56


def test_pdf_from_photo():
    """Der Bon aus dem Foto (27.11.2026) als PDF."""
    e, text = parse_pdf(PDF_NOV)
    assert "LAMIAGRANDEMARGH" in text
    assert e.ok, e.problems
    assert (e.merchant, e.date, e.time, e.bon_nr) == ("REWE Markt GmbH", "2026-11-27", "18:45", "1234")
    assert e.branch == "Musterstrasse 12, 12345 Musterstadt"
    assert (e.total, e.paid, e.payment) == (17.80, 17.80, "Kreditkarte")
    assert e.vat_rates == {"A": 19.0, "B": 7.0}
    names = [i.name for i in e.items]
    assert names == ["FLEISCHS.KRAEU", "JOGHURT MILD0,1%", "MONTEMEGA", "MILCHSCHNITTE", "LAMIAGRANDEMARGH",
                     "9 WEIZEN BROETCH", "MILCHREIS", "ORANGE+KOFFEIN", "PFAND 0,15 EUR", "HOHES C SHOT",
                     "PFAND 0,25 EURO"]
    joghurt = e.items[1]
    assert (joghurt.price, joghurt.qty, joghurt.vat) == (1.78, "2 Stk x 0,89 €", 7.0)
    pfand = e.items[8]
    assert (pfand.price, pfand.tax, pfand.vat) == (0.15, "A", 19.0)


def test_pdf_with_weight_discount_and_deposit_return():
    e, _ = parse_pdf(PDF_DEC)
    assert e.ok, e.problems
    assert e.payment == "Girocard" and e.total == 11.71
    by_name = {i.name: i for i in e.items}
    assert by_name["BANANE CHIQUITA"].qty == "1,246 kg x 1,50 €/kg"
    assert by_name["H-MILCH 3,5%"].price == 2.38
    assert by_name["LEERGUT"].price == -0.75
    assert by_name["PREISVORTEIL"].price == -0.30


def test_text_fixture():
    e = parse_text((FIXTURES / "rewe_ebon.txt").read_text())
    assert e.ok, e.problems
    assert e.total == 12.28 and len(e.items) == 10 and e.date == "2026-11-03"


def test_mismatch_is_flagged():
    text = (FIXTURES / "rewe_2026-11-27.txt").read_text().replace("MILCHREIS                         0,99 B",
                                                                  "MILCHREIS                         1,99 B")
    e = parse_text(text)
    assert not e.ok
    assert any("SUMME" in p for p in e.problems)
    assert any("Steuer B" in p for p in e.problems)


def test_not_a_receipt():
    with pytest.raises(EbonError):
        parse_text("Sehr geehrte Damen und Herren,\nanbei die Unterlagen.\n")


def test_scale_lines_handeingabe():
    """Obst/Gemüse an der Waage gewogen: "Handeingabe E-Bon 0,794 kg" gehört zum Artikel darüber."""
    e, _ = parse_pdf(FIXTURES / "rewe_2026-12-14.pdf")
    assert e.ok, e.problems
    assert e.total == 19.87 and len(e.items) == 11 and not e.unparsed
    by_name = {i.name: i for i in e.items}
    assert by_name["BANANE REWE BW"].qty == "0,794 kg à 2,49 €/kg"
    assert by_name["APFEL BRAEBURN"].qty == "0,277 kg à 3,00 €/kg"
    assert by_name["PIZZA AMORE"].qty == "2 Stk x 2,99 €"
