from datetime import date

from cfdi.guides import DEFAULT_FISCAL_FIELDS, parse_guide
from cfdi.preflight import interpret_purchase_date, validate_fiscal, validate_ticket


def test_a_complete_receptor_passes():
    assert validate_fiscal(_fiscal(), DEFAULT_FISCAL_FIELDS) == []
    assert validate_fiscal(_fiscal(uso_cfdi=["G03", "D01"]), DEFAULT_FISCAL_FIELDS) == []
    # uso↔régimen compatibility is the portal's call at stamping, not ours
    assert validate_fiscal(_fiscal(regimen_fiscal="616"), DEFAULT_FISCAL_FIELDS) == []


def test_reports_every_receptor_problem_at_once():
    assert validate_fiscal(_fiscal(rfc="PACKARD", cp="980", email="josie@", regimen_fiscal="999", uso_cfdi=["G03", "Z99"]), DEFAULT_FISCAL_FIELDS) == [
        "fiscal data: rfc 'PACKARD' is not a valid RFC (12/13 chars: AAAA999999XXX)",
        "fiscal data: cp '980' must be exactly 5 digits",
        "fiscal data: email 'josie@' does not look like an email address",
        "fiscal data: regimen_fiscal '999' is not in the SAT c_RegimenFiscal catalog",
        "fiscal data: uso_cfdi 'Z99' is not in the vendored c_UsoCFDI catalog",
    ]


def test_names_the_missing_receptor_fields():
    assert validate_fiscal(_fiscal(regimen_fiscal="", uso_cfdi=None), DEFAULT_FISCAL_FIELDS) == [
        "fiscal data: missing required field 'regimen_fiscal' "
        '(3-digit SAT code, e.g. "612" — it is on your Constancia de Situación Fiscal)',
        "fiscal data: missing required field 'uso_cfdi'",
    ]


def test_a_ticket_within_the_guides_window_passes(tmp_path):
    guide = _guide(tmp_path, "invoicing_window: { max_days_after_purchase: 30 }", "required_ticket_fields: [invoice_data.facturacion_folio]")

    assert validate_ticket(_ticket(fecha="2026-10-01"), guide, today=date(2026, 10, 14)) == []


def test_reports_what_the_portal_would_reject(tmp_path):
    guide = _guide(tmp_path, "invoicing_window: { max_days_after_purchase: 30 }", "required_ticket_fields: [invoice_data.facturacion_folio]")
    ticket = _ticket(fecha="2026-09-01", total=0)
    del ticket["invoice_data"]

    assert validate_ticket(ticket, guide, today=date(2026, 10, 14)) == [
        "ticket: missing required field 'invoice_data.facturacion_folio' (required by guide double-r-diner)",
        "ticket: purchase.total must be a positive number, got 0",
        "ticket: purchase 2026-09-01 is past the invoicing window (cutoff 2026-10-01 — 30 days after purchase). "
        "If this portal allows longer, set invoicing_window.max_days_after_purchase in the guide.",
    ]


def test_without_a_window_the_purchase_month_is_the_limit(tmp_path):
    guide = _guide(tmp_path)

    assert validate_ticket(_ticket(fecha="2026-10-02"), guide, today=date(2026, 10, 14)) == []
    assert validate_ticket(_ticket(fecha="2026-09-30"), guide, today=date(2026, 10, 14)) == [
        "ticket: purchase 2026-09-30 is past the invoicing window (cutoff 2026-09-30 — default: end of the purchase month). "
        "If this portal allows longer, set invoicing_window.max_days_after_purchase in the guide."
    ]


def test_rejects_dates_that_cannot_be_a_purchase(tmp_path):
    guide = _guide(tmp_path)

    assert [
        validate_ticket(_ticket(fecha="2026-12-25"), guide, today=date(2026, 10, 14)),
        validate_ticket(_ticket(fecha="ayer"), guide, today=date(2026, 10, 14)),
        validate_ticket({"purchase": {}}, guide, today=date(2026, 10, 14)),
    ] == [
        ["ticket: purchase.date 2026-12-25 is in the future"],
        ["ticket: purchase.date 'ayer' is not a YYYY-MM-DD date"],
        [],
    ]


def test_reads_a_purchase_date_the_way_only_a_past_date_makes_sense():
    assert [
        interpret_purchase_date("2026-04-05", date(2026, 6, 12)),
        interpret_purchase_date("2026-11-06", date(2026, 6, 12)),
        interpret_purchase_date("2026-13-01", date(2026, 6, 12)),
        interpret_purchase_date("2026-12-25", date(2026, 6, 12)),
        interpret_purchase_date("2026-02-30", date(2026, 6, 12)),
        interpret_purchase_date("13/10/26", date(2026, 6, 12)),
    ] == [
        (date(2026, 4, 5), None),
        (date(2026, 6, 11), "date '2026-11-06' read as 2026-06-11 (the literal reading is in the future; day/month order corrected)"),
        (date(2026, 1, 13), "date '2026-13-01' read as 2026-01-13 (the literal reading is invalid; day/month order corrected)"),
        (date(2026, 12, 25), None),
        (None, None),
        (None, None),
    ]


def _fiscal(**overrides):
    return {"rfc": "PSA890408TP4", "nombre": "PACKARD SAWMILL", "cp": "98065", "regimen_fiscal": "601",
            "uso_cfdi": "G03", "email": "cooper-xcooper@boxfactura.com", **overrides}


def _ticket(fecha, total=38.5):
    return {"invoice_data": {"facturacion_folio": "DR-0451"}, "purchase": {"date": fecha, "total": total}}


def _guide(tmp_path, *extra):
    path = tmp_path / "double-r-diner.md"
    lines = ["id: double-r-diner", "description: d", "match:\n  names: [Double R Diner]", "portal_url: https://d.test/", *extra]
    path.write_text("---\n" + "\n".join(lines) + "\n---\nx\n", encoding="utf-8")
    return parse_guide(path)
