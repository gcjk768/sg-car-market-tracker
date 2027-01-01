"""Kia's price list PDF, parsed offline from a saved layout text copy (valid 08 to 21 October 2026)."""
from pathlib import Path

from scrapers.official import kia

FIX = Path(__file__).resolve().parent.parent / "fixtures" / "official"


def _rows():
    return kia.parse((FIX / "kia_pricelist.txt").read_text(encoding="utf-8"), "https://example/kia.pdf")


def test_finds_current_pdf_from_redirect_page():
    html = (FIX / "kia_request_pricelist.html").read_text(encoding="utf-8")
    assert kia.find_pdf(html) == ("https://www.kia.com/content/dam/kwcms/sg/en/pdf/Service/Pricelist/"
                                  "KiaRangePricelist_08Oct26.pdf")


def test_parses_every_row_with_the_right_pairing():
    rows = _rows()
    assert len(rows) == 14
    got = {(r.model, r.variant): r for r in rows}
    # Checked by eye against the PDF: (model, variant, price paid = cheapest package)
    for model, variant, price in [
        ("Niro Hybrid", "Air", 199_999),
        ("Sorento Hybrid", "SXTP 7-Seater (Limited Time only)", 251_999),
        ("Carnival Hybrid", "8-Seater CLEARANCE (Limited Time only)", 283_999),
        ("EV5", "Earth Long Range", 221_999),
        ("EV4", "2027 Indent", 239_999),
    ]:
        assert got[(model, variant)].price == price
    niro = got[("Niro Hybrid", "Air")]
    assert niro.list_price == 266_999
    assert niro.packages == {"Platinum": 207_999, "Gold": 203_999, "Standard": 199_999}
    assert niro.fuel == "hybrid" and "08 to 21 October 2026" in niro.note and "Category A" in niro.note
    assert got[("Carnival Hybrid", "7-Seater")].packages == {"Platinum": 309_999, "Standard": 305_999}
    ev4 = got[("EV4", "Clearance stock")]
    assert (ev4.list_price, ev4.packages, ev4.fuel) == (259_999, {"Platinum": 213_999, "Standard": 209_999}, "ev")
    assert all(r.make == "Kia" for r in rows)
    assert all(r.includes_coe == "with" for r in rows if r.model != "EV9")


def test_ev9_body_only_price_is_the_net_without_coe_figure():
    ev9 = next(r for r in _rows() if r.model == "EV9")
    assert ev9.variant == "Dual Motor Long Range GT-Line (Body Only)"
    # 345,999 list minus 30,000, 8,000 and 8,000 discounts, printed once and marked "(Without COE)"
    assert (ev9.price, ev9.list_price, ev9.packages) == (299_999, 345_999, {"Package (without COE)": 299_999})
    assert ev9.includes_coe == "without"
    assert "Body Only" in ev9.note


def test_the_december_2026_layout_reads_every_row():
    """Valid 24 December 2026 to 13 January 2027: "Model" and "Models" headers, discounts as ($30,000), two tables
    under one category heading and EV4 and EV9 one blank line apart. Prices checked by eye against the list."""
    rows = kia.parse((FIX / "kia_pricelist_24Dec26.txt").read_text(encoding="utf-8"))
    assert [(r.model, r.variant, r.price, r.list_price) for r in rows] == [
        ("Niro Hybrid", "Air", 192_999, 245_999),
        ("Niro Hybrid", "Earth", 210_999, 263_999),
        ("Sorento Hybrid", "Air", 224_999, 278_999),
        ("Sorento Hybrid", "Earth", 236_999, 290_999),
        ("Carnival Hybrid", "7-Seater", 274_999, 335_999),
        ("Carnival Hybrid", "8-Seater (Indent)", 274_999, 328_999),
        ("EV5", "Air", 198_999, 251_999),
        ("EV5", "Earth", 218_999, 271_999),
        ("EV4", "Clearance unit", 202_999, 273_999),
        ("EV4", "2027 Indent", 217_999, 268_999),
        ("EV9", "Dual Motor Long Range GT-Line (Body Only)", 309_999, 355_999),
    ]
    carnival = rows[4]
    assert carnival.packages == {"Platinum": 286_999, "Standard": 281_999, "Standard promotion": 274_999}
    assert "limited number" in carnival.note and rows[5].packages == {"Platinum": 279_999, "Standard": 274_999}
    assert [r.model for r in rows if r.includes_coe == "without"] == ["EV9"]
