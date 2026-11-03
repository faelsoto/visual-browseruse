import asyncio
import json

import pytest
from browser_use import Browser, Tools

from cfdi.guards import ABORT_REASONS, assert_guards, build_tools
from tests.support.fake_portal import fake_portal


def test_the_agent_has_no_escape_hatches():
    actions = build_tools().registry.registry.actions

    assert [name in actions for name in ("evaluate", "send_keys", "write_file", "read_file", "replace_file")] == [False] * 5
    assert {"type_slowly", "confirm_emission", "abort", "click", "input", "select_dropdown"} <= set(actions)
    assert_guards(build_tools())


def test_assert_guards_catches_a_tool_set_with_raw_js():
    with pytest.raises(AssertionError) as error:
        assert_guards(Tools())

    assert str(error.value) == "raw-JS 'evaluate' action is still registered"


def test_our_actions_fit_openais_strict_schemas():
    # OpenAI's structured output 400s on every step for dict-typed (arbitrary-key) params
    actions = build_tools().registry.registry.actions
    schemas = {name: actions[name].param_model.model_json_schema() for name in ("type_slowly", "confirm_emission", "abort")}

    assert [
        (name, prop) for name, schema in schemas.items() for prop, spec in schema["properties"].items()
        if spec.get("type") == "object" and "additionalProperties" in spec
    ] == []
    assert schemas["abort"]["properties"]["reason"]["enum"] == list(ABORT_REASONS)


def test_confirm_emission_and_abort_end_the_run():
    tools = build_tools()

    emitted = asyncio.run(tools.registry.execute_action("confirm_emission", {
        "final_url": "https://d.test/emitir", "confirmation": "Factura emitida", "fields_filled": "RFC = PSA890408TP4", "portal_errors_verbatim": [],
    }))
    aborted = asyncio.run(tools.registry.execute_action("abort", {
        "reason": "fiscal_data_rejected", "detail": "El portal rechazó el RFC (CFDI40147)", "final_url": "https://d.test/receptor",
        "portal_errors_verbatim": ["CFDI40147 - El RFC no coincide"],
    }))

    assert [(emitted.is_done, emitted.success), (aborted.is_done, aborted.success)] == [(True, True), (True, False)]
    assert json.loads(emitted.extracted_content) == {
        "final_url": "https://d.test/emitir", "confirmation": "Factura emitida", "fields_filled": "RFC = PSA890408TP4", "portal_errors_verbatim": [],
    }
    assert json.loads(aborted.extracted_content) == {
        "reason": "fiscal_data_rejected", "detail": "El portal rechazó el RFC (CFDI40147)", "final_url": "https://d.test/receptor",
        "portal_errors_verbatim": ["CFDI40147 - El RFC no coincide"],
    }


def test_type_slowly_tells_the_agent_when_the_field_is_gone(tmp_path):
    with fake_portal() as portal:
        result = asyncio.run(_type_slowly_into_nothing(portal.url, str(tmp_path / "profile")))

    assert [result.error, result.extracted_content] == ["Element index 9999 not available - refresh browser state.", None]


async def _type_slowly_into_nothing(url, profile):
    tools = build_tools()
    browser = Browser(headless=True, user_data_dir=profile)
    await browser.start()
    try:
        await tools.registry.execute_action("navigate", {"url": url, "new_tab": False}, browser_session=browser)
        await browser.get_browser_state_summary()
        return await tools.registry.execute_action("type_slowly", {"index": 9999, "text": "38.50"}, browser_session=browser)
    finally:
        await browser.kill()
