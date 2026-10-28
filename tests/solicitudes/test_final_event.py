"""How the agent's run report becomes the final callback. The reports are the
shapes cfdi.runner produces (see the e2e tests for real ones)."""

from solicitudes.pipeline import final_event


def test_an_emitted_invoice_waits_for_the_cfdi_with_its_uuid():
    report = {
        "status": "submitted",
        "final_url": "https://facturacion.doublerdiner.test/emitir",
        "confirmation": "Factura emitida. Folio fiscal: 6f9619ff-8b86-d011-b42d-00c04fc964ff",
    }

    assert final_event(report, "cooper-xcooper@boxfactura.com") == (104, "", {
        "portal": {"url": "https://facturacion.doublerdiner.test/emitir"},
        "cfdi": {"uuid": "6F9619FF-8B86-D011-B42D-00C04FC964FF", "enviado_a": "cooper-xcooper@boxfactura.com"},
    })


def test_an_emitted_invoice_without_a_uuid_on_screen_still_waits_for_the_cfdi():
    report = {"status": "submitted", "final_url": "https://facturacion.doublerdiner.test/gracias", "confirmation": "¡Gracias! Te enviamos tu factura."}

    assert final_event(report, "cooper-xcooper@boxfactura.com") == (104, "", {"portal": {"url": "https://facturacion.doublerdiner.test/gracias"}})


def test_already_invoiced_keeps_the_agents_explanation():
    assert final_event({"status": "already_invoiced", "detail": "El ticket DR-0451 ya tiene factura"}, "x") == (409, "El ticket DR-0451 ya tiene factura", {})
    assert final_event({"status": "already_invoiced", "portal_errors_verbatim": ["Ticket previamente facturado"]}, "x") == (
        409, "El portal dice que este ticket ya fue facturado", {},
    )


def test_running_out_of_steps_is_timeout():
    assert final_event({"status": "incomplete_max_steps"}, "x") == (504, "El agente no terminó de facturar en los pasos permitidos", {})


def test_an_unconfirmed_emission_is_otro():
    assert final_event({"status": "judge_failed", "confirmation": "Listo"}, "x") == (
        599, "El agente dice que emitió la factura pero no pudimos confirmarlo en el portal; si llega el CFDI, se vincula solo", {},
    )


def test_a_browser_that_failed_to_start_is_error_api():
    report = {"status": "aborted", "error": "another run probably has the 'double-r-diner' profile open"}

    assert final_event(report, "x") == (500, "El navegador del agente falló: another run probably has the 'double-r-diner' profile open", {})


def test_each_abort_reason_has_its_status():
    statuses = {
        reason: final_event({"status": "aborted", "reason": reason, "detail": "d"}, "x")[0]
        for reason in ("expired", "fiscal_data_rejected", "missing_data", "portal_error", "portal_unavailable", "other")
    }

    assert statuses == {"expired": 410, "fiscal_data_rejected": 412, "missing_data": 422, "portal_error": 502, "portal_unavailable": 503, "other": 599}
    assert final_event({"status": "aborted", "reason": "fiscal_data_rejected", "detail": "El portal rechazó el RFC (CFDI40147)"}, "x") == (
        412, "El portal rechazó el RFC (CFDI40147)", {},
    )


def test_an_abort_without_a_reason_is_otro_with_whatever_the_agent_said():
    assert final_event({"status": "aborted", "final_text": "Hay un captcha que no puedo resolver"}, "x") == (599, "Hay un captcha que no puedo resolver", {})
    assert final_event({"status": "aborted"}, "x") == (599, "El agente no pudo facturar el ticket", {})
