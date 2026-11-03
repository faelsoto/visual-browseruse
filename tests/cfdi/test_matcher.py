from cfdi.guides import load_guides
from cfdi.matcher import MatchResult, Signals, extract_signals, match, normalize_domain


def test_normalizes_a_portal_url_to_its_registrable_domain():
    assert [
        normalize_domain("www.doublerdiner.com.mx"),
        normalize_domain("https://facturacion.DoubleRDiner.COM.MX/tickets"),
        normalize_domain(""),
        normalize_domain("not a url"),
    ] == ["doublerdiner.com.mx", "doublerdiner.com.mx", None, None]


def test_reads_the_signals_from_facturadata_first():
    assert extract_signals({"facturadata": {"store_name": "Double  R Diner", "rfc": "drd890224ab1"}, "issuer": {"rfc": "PSA890408TP4"}}) == Signals(
        domain=None, rfc="DRD890224AB1", store_name="double r diner",
    )
    assert extract_signals({"issuer": {"rfc": "drd890224ab1"}, "facturacion": {"url": "facturacion.doublerdiner.com.mx"}}) == Signals(
        domain="doublerdiner.com.mx", rfc="DRD890224AB1", store_name=None,
    )
    assert extract_signals({"total": 38.5}) == Signals(domain=None, rfc=None, store_name=None)


def test_matches_by_the_most_precise_signal(tmp_path):
    guides = _guides(tmp_path)

    assert [
        match(Signals(domain="doublerdiner.com.mx", rfc="DRD890224AB1", store_name="double r diner"), guides),
        match(Signals(domain=None, rfc=None, store_name="great northern hotel"), guides),
        match(Signals(domain="doublerdiner.com.mx", rfc=None), guides),
    ] == [
        MatchResult(status="matched", guide_id="double-r-diner", tier="rfc"),
        MatchResult(status="matched", guide_id="great-northern", tier="name"),
        MatchResult(status="matched", guide_id="double-r-diner", tier="domain"),
    ]


def test_never_picks_when_the_signals_disagree_or_miss(tmp_path):
    guides = _guides(tmp_path)

    assert [
        match(Signals(domain="doublerdiner.com.mx", rfc=None, store_name="great northern hotel"), guides),
        match(Signals(domain="bookhouse.test", rfc="BHB850101AA1", store_name="bookhouse boys"), guides),
    ] == [
        MatchResult(status="conflict", candidates=("double-r-diner", "great-northern")),
        MatchResult(status="no_match"),
    ]


def _guides(tmp_path):
    (tmp_path / "double-r-diner.md").write_text(
        "---\nid: double-r-diner\ndescription: d\nmatch:\n  domains: [doublerdiner.com.mx]\n  rfcs: [DRD890224AB1]\n"
        "  names: [Double R Diner]\nportal_url: https://facturacion.doublerdiner.com.mx/\n---\nx\n", encoding="utf-8")
    (tmp_path / "great-northern.md").write_text(
        "---\nid: great-northern\ndescription: d\nmatch:\n  names: [Great Northern Hotel]\n"
        "portal_url: https://facturas.greatnorthern.test/\n---\nx\n", encoding="utf-8")
    return load_guides(tmp_path)
