import logging

import pytest
from django.conf import settings

from cfdi.guides import GENERIC_STOP_LABELS, Guide, GuideError, find_invoice_url, generic_guide, load_guides, parse_guide


def test_parses_a_full_guide(tmp_path):
    path = _write(tmp_path, "double-r-diner", (
        "---\nid: double-r-diner\ndescription: CFDI invoicing for Double R Diner tickets.\n"
        "match:\n  domains: [doublerdiner.com.mx]\n  rfcs: [drd890224ab1]\n  names: [Double  R Diner]\n"
        "portal_url: https://facturacion.doublerdiner.com.mx/\n"
        "required_ticket_fields: [invoice_data.facturacion_folio, purchase.total]\n"
        "required_fiscal_fields: [rfc, nombre, cp]\n"
        "invoicing_window: { max_days_after_purchase: 30 }\n"
        "ticket_field_map: { total: totals.total }\n"
        'stop:\n  before_labels: ["Emitir Factura"]\n'
        "patience: { max_reload_cycles: 2, wait_seconds: 5 }\n"
        "last_verified: 2026-10-01\n"
        '---\n## Steps\n1. Enter the folio and click "Buscar".\n'
    ))

    assert parse_guide(path) == Guide(
        id="double-r-diner",
        description="CFDI invoicing for Double R Diner tickets.",
        domains=("doublerdiner.com.mx",),
        rfcs=("DRD890224AB1",),
        names=("double r diner",),
        portal_url="https://facturacion.doublerdiner.com.mx/",
        required_ticket_fields=("invoice_data.facturacion_folio", "purchase.total"),
        required_fiscal_fields=("rfc", "nombre", "cp"),
        invoicing_window_days=30,
        ticket_field_map=(("facturacion_folio", "invoice_data.facturacion_folio"), ("purchase_date", "purchase.date"), ("total", "totals.total")),
        stop_before_labels=("Emitir Factura",),
        patience_max_reload_cycles=2,
        patience_wait_seconds=5,
        last_verified="2026-10-01",
        body='## Steps\n1. Enter the folio and click "Buscar".',
        path=path,
    )


def test_a_guide_can_be_just_a_few_hints(tmp_path):
    guide = parse_guide(_write(tmp_path, "great-northern", (
        "---\nid: great-northern\ndescription: CFDI invoicing for the Great Northern.\n"
        "match:\n  names: [Great Northern Hotel]\nportal_url: https://facturas.greatnorthern.test/\n"
        "---\n- the total field has a mask\n"
    )))

    assert [
        guide.names, guide.domains, guide.rfcs, guide.required_ticket_fields, guide.required_fiscal_fields,
        guide.invoicing_window_days, guide.stop_before_labels, guide.patience_max_reload_cycles,
        guide.patience_wait_seconds, guide.last_verified, guide.ticket_field_map,
    ] == [
        ("great northern hotel",), (), (), (), ("rfc", "nombre", "cp", "regimen_fiscal", "uso_cfdi", "email"),
        None, GENERIC_STOP_LABELS, 3, 10, "never",
        (("facturacion_folio", "invoice_data.facturacion_folio"), ("purchase_date", "purchase.date"), ("total", "purchase.total")),
    ]


def test_rejects_broken_guides(tmp_path):
    cases = {
        "no-fence.md": "id: x\n",
        "open.md": "---\nid: open\nno closing fence",
        "list.md": "---\n- a\n- b\n---\nbody\n",
        "bad.md": "---\nid: bad\n---\nbody\n",
        "empty.md": "---\nid: e\ndescription: d\nmatch: {}\nportal_url: https://e.test/\n---\nx\n",
        "www.md": "---\nid: w\ndescription: d\nmatch:\n  domains: [www.doublerdiner.com.mx]\nportal_url: https://w.test/\n---\nx\n",
        "weird.md": "---\nid: k\ndescription: d\nmatch:\n  names: [K]\nportal_url: https://k.test/\nticket_field_map: { folio: a.b }\n---\nx\n",
    }
    errors = {}
    for name, text in cases.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        with pytest.raises(GuideError) as error:
            parse_guide(tmp_path / name)
        errors[name] = str(error.value)

    assert errors == {
        "no-fence.md": "no-fence.md: missing frontmatter opening '---'",
        "open.md": "open.md: missing frontmatter closing '---'",
        "list.md": "list.md: frontmatter is not a mapping",
        "bad.md": "bad.md: missing frontmatter keys: description, match, portal_url",
        "empty.md": "empty.md: match must declare at least one domain, rfc, or name",
        "www.md": "www.md: match.domains entries must be bare eTLD+1, got 'www.doublerdiner.com.mx'",
        "weird.md": "weird.md: ticket_field_map has unknown placeholders: folio (known: facturacion_folio, purchase_date, total)",
    }


def test_two_guides_cannot_claim_the_same_merchant(tmp_path):
    for guide_id in ("double-r-diner", "norma-jennings"):
        _write(tmp_path, guide_id, f"---\nid: {guide_id}\ndescription: d\nmatch:\n  names: [Double R Diner]\nportal_url: https://d.test/\n---\nx\n")

    with pytest.raises(GuideError) as error:
        load_guides(tmp_path)

    assert str(error.value) == "duplicate match claims: name 'double r diner' claimed by both 'double-r-diner' and 'norma-jennings'"


def test_warns_about_a_guide_too_long_for_the_prompt(tmp_path, caplog):
    _write(tmp_path, "one-eyed-jacks", "---\nid: one-eyed-jacks\ndescription: d\nmatch:\n  names: [One Eyed Jacks]\nportal_url: https://j.test/\n---\n" + "x" * 20_001)

    with caplog.at_level(logging.WARNING, logger="cfdi.guides"):
        guides = load_guides(tmp_path)

    assert [g.id for g in guides] == ["one-eyed-jacks"]
    assert caplog.messages == ["guide one-eyed-jacks body is 20001 chars (> 20000 ≈ 5k tokens)"]


def test_the_repos_guides_load():
    assert [g.id for g in load_guides(settings.GUIDES_DIR)] == ["amorino-gelato", "bodegas-alianza", "farmacia-san-pablo", "tiendas-extra"]


def test_a_generic_guide_starts_at_the_tickets_invoicing_url():
    guide = generic_guide({"facturacion": {"url": "facturacion.doublerdiner.com.mx/tickets"}})

    assert [guide.id, guide.portal_url, guide.is_generic, guide.stop_before_labels, guide.body.splitlines()[5]] == [
        "generic-facturacion-doublerdiner-com-mx", "https://facturacion.doublerdiner.com.mx/tickets", True, GENERIC_STOP_LABELS,
        "1. You start at the ticket's invoicing URL. If it is a marketing homepage, find the",
    ]


def test_without_a_url_a_generic_guide_searches_for_the_store():
    guide = generic_guide({"facturadata": {"store_name": "Big Ed's Gas Farm"}})

    assert [guide.id, guide.portal_url, guide.body.splitlines()[5]] == [
        "generic-big-ed-s-gas-farm", "https://www.google.com/search?q=Big+Ed%27s+Gas+Farm+facturaci%C3%B3n+CFDI",
        "1. The ticket has no invoicing URL, so you start on a web search for this merchant's",
    ]


def test_no_url_and_no_store_leaves_nothing_to_start_from():
    with pytest.raises(GuideError) as error:
        generic_guide({"total": 38.5})

    assert str(error.value) == (
        "no guide for this portal, no invoicing URL in the ticket, and no "
        "facturadata.store_name to search — add a guide or a starting URL"
    )


def test_finds_the_invoicing_url_wherever_the_ticket_put_it():
    assert find_invoice_url({"facturacion": {"url": "https://facturacion.doublerdiner.com.mx/"}, "store": {"website": "https://www.doublerdiner.com"}}) == "https://facturacion.doublerdiner.com.mx/"
    assert find_invoice_url({"store": {"website": "https://www.doublerdiner.com"}, "footer": "factura en www.doublerdiner.com.mx/cfdi"}) == "https://www.doublerdiner.com"
    assert find_invoice_url({"additional_info": {"invoice_url": "www.doublerdiner.com.mx"}}) == "https://www.doublerdiner.com.mx"
    assert find_invoice_url({"store": {"address": "Calle Sparkwood 5"}, "total": "38.50", "email": "norma@doublerdiner.test", "lines": ["pie"]}) is None


def _write(guides_dir, guide_id, text):
    path = guides_dir / f"{guide_id}.md"
    path.write_text(text, encoding="utf-8")
    return path
