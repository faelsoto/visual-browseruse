import json

import respx

from cfdi.guides import load_guides
from cfdi.router import ROUTER_PROMPT, route_guide
from tests.support.fake_openai import completion


def test_asks_the_model_which_guide_belongs_to_the_merchant(tmp_path):
    openai = respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion('"Double-R-Diner".'))

    guide_id = route_guide({"store": {"name": "RR"}}, _guides(tmp_path), model="gpt-5.4")

    assert guide_id == "double-r-diner"
    request = json.loads(openai.calls.last.request.content)
    assert request == {"model": "gpt-5.4", "messages": [
        {"role": "system", "content": ROUTER_PROMPT},
        {"role": "user", "content": (
            'TICKET:\n{"store": {"name": "RR"}}\n\nGUIDES:\n'
            '[{"id": "double-r-diner", "description": "CFDI invoicing for Double R Diner.", "domains": [], "rfcs": ["DRD890224AB1"]}]'
        )},
    ]}


def test_an_answer_that_is_not_one_of_the_guides_is_none(tmp_path):
    respx.post("https://api.openai.com/v1/chat/completions").mock(side_effect=[completion("none"), completion("great-northern")])
    guides = _guides(tmp_path)

    assert [route_guide({}, guides, model="gpt-5.4"), route_guide({}, guides, model="gpt-5.4")] == [None, None]


def test_without_guides_it_does_not_ask():
    # an unstubbed call to OpenAI would fail the test
    assert route_guide({"store": {"name": "RR"}}, [], model="gpt-5.4") is None


def _guides(tmp_path):
    (tmp_path / "double-r-diner.md").write_text(
        "---\nid: double-r-diner\ndescription: CFDI invoicing for Double R Diner.\nmatch:\n  rfcs: [DRD890224AB1]\n"
        "portal_url: https://d.test/\n---\nx\n", encoding="utf-8")
    return load_guides(tmp_path)
