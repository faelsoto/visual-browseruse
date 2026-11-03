import json
from datetime import date

from browser_use.agent.views import ActionResult, AgentHistory, AgentHistoryList, JudgementResult
from browser_use.browser.views import BrowserStateHistory
from browser_use.tokens.views import ModelUsageStats, UsageSummary

from cfdi.guides import generic_guide, parse_guide
from cfdi.runner import (
    POLICY, USERSCRIPT_EXTENSION, _build_and_inject_userscript, _extension_args, build_task, derive_status,
    display_value, ground_truth, report_from_history,
)


def test_the_task_puts_the_guide_first_and_the_values_last(tmp_path):
    guide = _guide(tmp_path)

    task = build_task(guide, _ticket(fecha="2026-10-13"), _fiscal(), today=date(2026, 10, 14))

    assert task == (
        "Generate AND SUBMIT (issue) a CFDI invoice — this run issues it. CFDI invoicing for Double R Diner tickets.\n\n"
        "# MERCHANT GUIDE (double-r-diner, verified 2026-10-01)\n"
        '1. Fill "Folio" and "Total", click "Buscar ticket".\n\n'
        "# PATIENCE LIMITS\n- wait_seconds: 5\n- max_reload_cycles: 2\n\n"
        "# SUBMIT (this run ISSUES the invoice)\n"
        "Once every field is filled and verified against the values:\n"
        '1. Identify and click the button that ISSUES the invoice (likely labeled "Emitir Factura").\n'
        "2. Complete any confirmation dialog (e.g. Aceptar / Confirmar).\n"
        "3. Wait for the portal's emission confirmation (folio fiscal / UUID, download links, or a success message).\n"
        "4. Call confirm_emission with that verbatim confirmation. Do NOT call done.\n"
        "Abort (do not submit) only if an on-screen value differs from the values provided.\n\n"
        "# VALUES (substitute into the guide's {placeholders}; use verbatim)\n"
        "- {facturacion_folio} = DR-0451\n"
        "- {purchase_date} = 2026-10-13\n"
        "- {total} = 38.5\n"
        "- {rfc} = PSA890408TP4\n"
        "- {nombre} = PACKARD SAWMILL\n"
        "- {cp} = 98065\n"
        "- {regimen_fiscal} = 601 - General de Ley Personas Morales\n"
        "- {uso_cfdi} = G03 - Gastos en general\n"
        "- {email} = cooper-xcooper@boxfactura.com"
    )


def test_an_unknown_portal_gets_hints_and_the_raw_ticket():
    ticket = {"facturacion": {"url": "facturacion.doublerdiner.com.mx"}, "purchase": {"date": "2026-11-10", "total": 38.5}}

    task = build_task(generic_guide(ticket), ticket, _fiscal(), today=date(2026, 10, 14))

    assert "# HINTS (no specific guide — adapt) (generic-facturacion-doublerdiner-com-mx, verified never)" in task
    # a transposed date reaches the agent already corrected
    assert "- {purchase_date} = 2026-10-11\n" in task
    assert task.endswith(
        "\n\n# TICKET (raw JSON — read número/folio, fecha, and total from here as the portal asks)\n"
        '{"facturacion": {"url": "facturacion.doublerdiner.com.mx"}, "purchase": {"date": "2026-11-10", "total": 38.5}}'
    )


def test_a_guide_whose_field_map_misses_the_ticket_also_gets_it_raw(tmp_path):
    task = build_task(_guide(tmp_path), {"totals": {"total": 38.5}, "purchase": {"date": "ayer"}}, _fiscal(), today=date(2026, 10, 14))

    # a date we can't read goes as written; the agent sees the whole ticket anyway
    assert "- {purchase_date} = ayer\n- {rfc}" in task
    assert task.endswith('\n{"totals": {"total": 38.5}, "purchase": {"date": "ayer"}}')
    assert "{purchase_date}" not in build_task(_guide(tmp_path), {"totals": {"total": 38.5}}, _fiscal(), today=date(2026, 10, 14)).split("# VALUES")[1]


def test_sat_codes_reach_the_agent_with_their_names():
    assert [
        display_value("regimen_fiscal", "612"),
        display_value("regimen_fiscal", "999"),
        display_value("uso_cfdi", "S01"),
        display_value("uso_cfdi", ["G03", "D01"]),
        display_value("uso_cfdi", ["Z99"]),
        display_value("uso_cfdi", []),
        display_value("cp", 98065),
    ] == [
        "612 - Personas Físicas con Actividades Empresariales y Profesionales",
        "999",
        "S01 - Sin efectos fiscales",
        "G03 - Gastos en general then D01 - Honorarios médicos, dentales y gastos hospitalarios  (use the FIRST the dropdown offers)",
        "Z99",
        "[]",
        "98065",
    ]


def test_the_judge_needs_a_visible_confirmation(tmp_path):
    assert ground_truth(_guide(tmp_path)) == (
        "Success means: the invoice form was filled with the provided values, the final submit button (Emitir Factura) "
        "WAS clicked, the portal visibly confirmed the invoice was emitted (confirmation message, folio fiscal or download "
        "links), and the agent called confirm_emission. Stopping before submission, or claiming emission without visible "
        "portal confirmation, means FAILURE."
    )
    assert "call abort with the reason that fits — not done" in POLICY


def test_how_a_run_ends():
    emitted = {"confirmation": "Factura emitida. Folio fiscal: 6F9619FF-8B86-D011-B42D-00C04FC964FF"}

    assert [
        derive_status(is_done=True, is_successful=True, is_validated=True, payload=emitted),
        derive_status(is_done=True, is_successful=True, is_validated=None, payload=emitted),
        derive_status(is_done=True, is_successful=True, is_validated=False, payload=emitted),
        derive_status(is_done=True, is_successful=False, is_validated=None, payload={"reason": "already_invoiced"}),
        derive_status(is_done=True, is_successful=False, is_validated=None, payload={"reason": "other", "portal_errors_verbatim": ["Ticket YA FACTURADO"]}),
        derive_status(is_done=True, is_successful=False, is_validated=None, payload={"portal_errors_verbatim": ["Folio previamente facturado"]}),
        derive_status(is_done=True, is_successful=False, is_validated=None, payload={"reason": "portal_error"}),
        derive_status(is_done=True, is_successful=True, is_validated=True, payload={"final_text": "Listo"}),
        derive_status(is_done=False, is_successful=False, is_validated=None, payload={}),
    ] == ["submitted", "submitted", "judge_failed", "already_invoiced", "already_invoiced", "already_invoiced", "aborted", "aborted", "incomplete_max_steps"]


def test_the_report_carries_what_the_agent_ended_with(tmp_path):
    guide = _guide(tmp_path)
    abort = {"reason": "portal_unavailable", "detail": "El portal no carga", "final_url": "https://d.test/", "portal_errors_verbatim": []}
    history = _history(
        ActionResult(error="Element index 9 not available"),
        ActionResult(is_done=True, success=False, extracted_content=json.dumps(abort), judgement=JudgementResult(verdict=False)),
        usage=UsageSummary(
            total_prompt_tokens=900, total_prompt_cost=0, total_prompt_cached_tokens=0, total_prompt_cached_cost=0,
            total_completion_tokens=100, total_completion_cost=0, total_tokens=1000, total_cost=0, entry_count=3,
            by_model={"gpt-5.4": ModelUsageStats(model="gpt-5.4", prompt_tokens=900, completion_tokens=100, total_tokens=1000, cost=0, invocations=3)},
        ),
    )

    assert report_from_history(history, guide) == {
        "status": "aborted", "guide_id": "double-r-diner", **abort,
        "steps_taken": 2, "unmapped_errors": 1, "usage": {"total_tokens": 1000, "by_model": {"gpt-5.4": 3}},
    }


def test_a_run_that_ended_in_prose_keeps_the_prose(tmp_path):
    guide = _guide(tmp_path)

    assert [
        report_from_history(_history(ActionResult(is_done=True, success=False, extracted_content="Hay un captcha")), guide),
        report_from_history(_history(ActionResult(is_done=True, success=False, extracted_content='"solo texto"')), guide),
        report_from_history(_history(ActionResult(extracted_content="Clicked")), guide),
    ] == [
        {"status": "aborted", "guide_id": "double-r-diner", "final_text": "Hay un captcha", "steps_taken": 1, "unmapped_errors": 0, "usage": {"total_tokens": None, "by_model": {}}},
        {"status": "aborted", "guide_id": "double-r-diner", "final_text": '"solo texto"', "steps_taken": 1, "unmapped_errors": 0, "usage": {"total_tokens": None, "by_model": {}}},
        # browser-use hands back the last action's text even when the run never finished
        {"status": "incomplete_max_steps", "guide_id": "double-r-diner", "final_text": "Clicked", "steps_taken": 1, "unmapped_errors": 0, "usage": {"total_tokens": None, "by_model": {}}},
    ]


def test_loads_only_our_userscript_extension_built_fresh():
    extension = str(USERSCRIPT_EXTENSION)

    _build_and_inject_userscript()

    assert _extension_args() == ["--enable-extensions", f"--disable-extensions-except={extension}", f"--load-extension={extension}"]
    injected = (USERSCRIPT_EXTENSION / "browseruse.js").read_text(encoding="utf-8")
    assert [("==UserScript==" in injected), injected.lstrip().startswith("//"), ("txt_cucfdi" in injected)] == [False, False, True]
    assert json.loads((USERSCRIPT_EXTENSION / "manifest.json").read_text(encoding="utf-8"))["content_scripts"] == [
        {"matches": ["<all_urls>"], "js": ["browseruse.js"], "run_at": "document_end", "world": "MAIN", "all_frames": False},
    ]


def _history(*results, usage=None):
    steps = [AgentHistory(model_output=None, result=[result], state=BrowserStateHistory(url="https://d.test/", title="", tabs=[], interacted_element=[]))
             for result in results]
    return AgentHistoryList(history=steps, usage=usage)


def _ticket(fecha):
    return {"invoice_data": {"facturacion_folio": "DR-0451"}, "purchase": {"date": fecha, "total": 38.5}}


def _fiscal():
    return {"rfc": "PSA890408TP4", "nombre": "PACKARD SAWMILL", "cp": "98065", "regimen_fiscal": "601",
            "uso_cfdi": "G03", "email": "cooper-xcooper@boxfactura.com"}


def _guide(tmp_path):
    path = tmp_path / "double-r-diner.md"
    path.write_text(
        "---\nid: double-r-diner\ndescription: CFDI invoicing for Double R Diner tickets.\nmatch:\n  names: [Double R Diner]\n"
        'portal_url: https://d.test/\nstop:\n  before_labels: ["Emitir Factura"]\npatience: { max_reload_cycles: 2, wait_seconds: 5 }\n'
        'last_verified: 2026-10-01\n---\n1. Fill "Folio" and "Total", click "Buscar ticket".\n',
        encoding="utf-8",
    )
    return parse_guide(path)
