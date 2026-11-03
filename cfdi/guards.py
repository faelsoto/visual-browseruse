"""The agent's action surface. Keep this module small and auditable.

Enforced here mechanically rather than by prompt:
1. No raw-JS or keyboard escape hatch: `evaluate` and `send_keys` are excluded
   (raw JS could form.submit() anything; Enter submits whatever form has focus).
   `type_slowly` is the bounded typing helper for masked inputs.
2. A run ends one of two ways: `confirm_emission` once the portal confirms the
   invoice (and the judge must agree, see cfdi.runner.derive_status), or `abort`
   naming one of ABORT_REASONS, so the caller knows why without parsing prose.

Pinned to browser-use==0.13.1.
"""

import asyncio
import json
from typing import Literal

from browser_use import Tools
from browser_use.agent.views import ActionResult
from browser_use.browser import BrowserSession

# Why a run stopped without invoicing — the `abort` action's vocabulary.
ABORT_REASONS = (
    "already_invoiced", "expired", "fiscal_data_rejected", "missing_data",
    "portal_error", "portal_unavailable", "other",
)


def build_tools() -> Tools:
    tools = Tools()
    # No file-system scratchpad actions either: irrelevant to invoicing, and the
    # agent wandered into write_file note-taking, adding steps. exclude_action
    # removes the action AND blocks re-registration.
    for action in ("evaluate", "send_keys", "write_file", "read_file", "replace_file"):
        tools.exclude_action(action)

    @tools.action(
        "Type text into a field one real keystroke at a time with a delay between keys, "
        "then blur. The right way to fill a finicky/masked input (e.g. a currency field): "
        "real keystrokes let the mask format as you type. Pass the EXACT text the field "
        "should hold (e.g. '2306.00' for a total — the literal amount, NOT raw digits). "
        "index = the field; text = the exact characters; delay_ms between keystrokes "
        "(default 90). Returns the field's resulting value — verify it before continuing."
    )
    async def type_slowly(index: int, text: str, browser_session: BrowserSession, delay_ms: int = 90):
        node = await browser_session.get_element_by_index(index)
        if node is None:
            return ActionResult(error=f"Element index {index} not available - refresh browser state.")
        cdp = await browser_session.get_or_create_cdp_session()
        resolved = await cdp.cdp_client.send.DOM.resolveNode(
            params={"backendNodeId": node.backend_node_id}, session_id=cdp.session_id,
        )
        obj = resolved["object"]["objectId"]
        # focus and clear the field first
        await cdp.cdp_client.send.Runtime.callFunctionOn(
            params={"objectId": obj, "functionDeclaration":
                    "function(){this.focus();const p=this.tagName==='TEXTAREA'?"
                    "HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
                    "Object.getOwnPropertyDescriptor(p,'value').set.call(this,'');"
                    "this.dispatchEvent(new Event('input',{bubbles:true}));}"},
            session_id=cdp.session_id,
        )
        for ch in text:
            await cdp.cdp_client.send.Input.dispatchKeyEvent(
                params={"type": "keyDown", "key": ch}, session_id=cdp.session_id)
            await cdp.cdp_client.send.Input.dispatchKeyEvent(
                params={"type": "char", "text": ch, "key": ch}, session_id=cdp.session_id)
            await cdp.cdp_client.send.Input.dispatchKeyEvent(
                params={"type": "keyUp", "key": ch}, session_id=cdp.session_id)
            await asyncio.sleep(max(0, delay_ms) / 1000)
        result = await cdp.cdp_client.send.Runtime.callFunctionOn(
            params={"objectId": obj, "returnByValue": True, "functionDeclaration":
                    "function(){this.dispatchEvent(new Event('change',{bubbles:true}));"
                    "this.blur();return this.value;}"},
            session_id=cdp.session_id,
        )
        value = result.get("result", {}).get("value", "")
        memory = f"type_slowly({text!r}) into element {index}; field now reads {value!r}"
        return ActionResult(extracted_content=memory, long_term_memory=memory)

    # NOTE: params must be strict-JSON-schema friendly — OpenAI's structured
    # output rejects dict[...] (arbitrary-key map) parameters with a 400 on
    # every step. Strings, enums and typed lists only.
    @tools.action(
        "Call this ONLY after you clicked the final submit (and any confirmation "
        "dialog) and the portal CONFIRMS the invoice was emitted. Put the portal's "
        "verbatim confirmation (message, folio fiscal/UUID, download links) in "
        "'confirmation'. fields_filled takes one 'label = value' per line. "
        "This ends the run successfully."
    )
    async def confirm_emission(
        final_url: str,
        confirmation: str,
        fields_filled: str,
        portal_errors_verbatim: list[str],
    ):
        payload = {
            "final_url": final_url,
            "confirmation": confirmation,
            "fields_filled": fields_filled,
            "portal_errors_verbatim": portal_errors_verbatim,
        }
        return ActionResult(is_done=True, success=True, extracted_content=json.dumps(payload, ensure_ascii=False))

    @tools.action(
        "Call this to STOP when the invoice cannot be generated — never to report "
        "success. reason: already_invoiced (the portal says the ticket was already "
        "invoiced), expired (past the merchant's invoicing period), fiscal_data_rejected "
        "(the portal rejects the receptor RFC/name/CP/régimen/uso, e.g. CFDI40147), "
        "missing_data (the portal asks for a value you were not given), portal_error "
        "(the portal shows a technical error), portal_unavailable (still blank or down "
        "after the patience limit), other. detail: one sentence in Spanish telling the "
        "end user what happened. This ends the run as a failure."
    )
    async def abort(
        reason: Literal[ABORT_REASONS],
        detail: str,
        final_url: str,
        portal_errors_verbatim: list[str],
    ):
        payload = {
            "reason": reason,
            "detail": detail,
            "final_url": final_url,
            "portal_errors_verbatim": portal_errors_verbatim,
        }
        return ActionResult(is_done=True, success=False, extracted_content=json.dumps(payload, ensure_ascii=False))

    return tools


def assert_guards(tools: Tools) -> None:
    """Hard assertions that the action surface is intact. Call after Agent setup."""
    actions = tools.registry.registry.actions
    assert "evaluate" not in actions, "raw-JS 'evaluate' action is still registered"
    assert "send_keys" not in actions, "'send_keys' action is still registered"
    assert {"type_slowly", "confirm_emission", "abort"} <= set(actions), "an invoicing action is missing"
