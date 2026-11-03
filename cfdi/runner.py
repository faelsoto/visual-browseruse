"""Assemble the focused per-merchant prompt and drive the browser-use Agent.

Prompt layout follows the cache rules: the stable cross-merchant policy lives in
extend_system_message (cached system prompt); the task carries the matched guide
body VERBATIM first (stable across runs of the same guide) and the per-run
values LAST.
"""

import asyncio
import json
import re
import subprocess
from contextlib import suppress
from datetime import date
from pathlib import Path

from browser_use import Agent, Browser, ChatOpenAI

from cfdi.guards import assert_guards, build_tools
from cfdi.guides import Guide
from cfdi.preflight import REGIMEN_FISCAL, USO_CFDI, get_path, interpret_purchase_date

POLICY = """
You operate Mexican CFDI self-invoicing portals following a per-merchant guide.
Global rules, in priority order:
- After every field is filled and VERIFIED against the provided values, click the
  final submit button and complete any confirmation dialog. When the portal
  confirms emission, call confirm_emission with the verbatim confirmation. If
  anything cannot be verified, abort instead of submitting.
- Work in Spanish; portals are in Spanish.
- Régimen fiscal is a dropdown of full SAT names — select the option matching the
  name after the code in VALUES, then verify it; if it isn't offered, stop and report.
- Uso de CFDI in VALUES may be an ORDERED list ("A - ... then B - ..."). Select the
  FIRST listed uso that the dropdown actually offers — portals often don't offer every
  uso. If none of the listed usos are offered, stop and report.
- Amount fields: enter them with type_slowly using the EXACT decimal value (e.g. type
  "2306.00") — type_slowly types real keystrokes with a delay and blurs, so a masked field
  formats correctly. Then VERIFY the field shows that amount (e.g. $2,306.00), NEVER the raw
  digits like 230600. If it's still wrong, retry type_slowly with a larger delay.
- Lines starting with "expected:" in the guide describe what the tutorial
  screenshots showed — the live page wins if they disagree.
- Patience policy for slow SPAs: when a page looks blank, wait the guide's
  wait_seconds, scroll, then reload — at most max_reload_cycles times. After
  exhausting them, stop and report the portal as unreachable.
- Follow the guide's error-code table exactly: data problems are NOT navigation
  problems; do not retry them.
- To stop without invoicing (an error-table "abort with status ..." row, or a
  blocker you cannot resolve) call abort with the reason that fits — not done.
- Use ONLY the values provided. Never invent or alter a value.
""".strip()

_REPO_ROOT = Path(__file__).resolve().parent.parent
# Unpacked MV3 extension that injects our compiled userscript (per-portal page
# fixes) into every page, in the page's MAIN world. Its content script
# (browseruse.js) is built fresh on each run by _build_and_inject_userscript and
# is gitignored — never commit the compiled bundle.
USERSCRIPT_EXTENSION = _REPO_ROOT / "extensions" / "userscript"
_USERSCRIPT_BUILD = _REPO_ROOT / "dist" / "browseruse.user.js"
_INJECTED_SCRIPT = USERSCRIPT_EXTENSION / "browseruse.js"
# Strip the // ==UserScript== ... ==/UserScript== metadata header; the extension
# wants plain code, no comments. The minified body itself carries none.
_USERSCRIPT_HEADER = re.compile(r"^//\s*==UserScript==.*?//\s*==/UserScript==\s*", re.DOTALL)


def _build_and_inject_userscript() -> None:
    """Compile js/ and drop the comment-free bundle into the extension as its
    MAIN-world content script, so the injected fixes always match source."""
    subprocess.run(
        ["npm", "run", "build"],
        cwd=_REPO_ROOT, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    body = _USERSCRIPT_HEADER.sub("", _USERSCRIPT_BUILD.read_text(encoding="utf-8"), count=1)
    _INJECTED_SCRIPT.write_text(body.lstrip(), encoding="utf-8")


def _extension_args() -> list[str]:
    """Chrome args that load ONLY our userscript-injector extension.

    We own the extension args wholesale instead of adding to browser-use's
    bundled set: BrowserSession rebuilds the BrowserProfile from kwargs (so a
    profile subclass override wouldn't survive), and its own --load-extension is
    appended after ours and would win the launch-time arg dedup — dropping ours.
    So we disable the default extensions (see enable_default_extensions=False)
    and supply the single --load-extension here. Chrome needs an absolute path.
    """
    ext = str(USERSCRIPT_EXTENSION)
    return [
        "--enable-extensions",
        f"--disable-extensions-except={ext}",
        f"--load-extension={ext}",
    ]


def display_value(key: str, value) -> str:
    """Expand SAT codes to 'code - official name' so the agent can match the
    portal's dropdowns (which list names, not codes) and verify its selection."""
    code = str(value)
    if key == "regimen_fiscal" and code in REGIMEN_FISCAL:
        return f"{code} - {REGIMEN_FISCAL[code]}"
    if key == "uso_cfdi":
        codes = value if isinstance(value, list) else [value]
        named = [f"{c} - {USO_CFDI[c]}" if str(c) in USO_CFDI else str(c) for c in codes]
        if len(named) > 1:
            return " then ".join(named) + "  (use the FIRST the dropdown offers)"
        return named[0] if named else str(value)
    return str(value)


def submit_instructions(stop_labels: tuple[str, ...]) -> str:
    labels = " / ".join(f'"{s}"' for s in stop_labels)
    return (
        "# SUBMIT (this run ISSUES the invoice)\n"
        "Once every field is filled and verified against the values:\n"
        f"1. Identify and click the button that ISSUES the invoice (likely labeled {labels}).\n"
        "2. Complete any confirmation dialog (e.g. Aceptar / Confirmar).\n"
        "3. Wait for the portal's emission confirmation (folio fiscal / UUID, download "
        "links, or a success message).\n"
        "4. Call confirm_emission with that verbatim confirmation. Do NOT call done.\n"
        "Abort (do not submit) only if an on-screen value differs from the values provided."
    )


def build_task(guide: Guide, ticket: dict, fiscal: dict, today: date) -> str:
    placeholders = {
        name: get_path(ticket, path) for name, path in guide.ticket_field_map
    } | fiscal
    # The agent must see the resolved purchase date, never a transposed raw one.
    raw_date = placeholders.get("purchase_date")
    if raw_date is not None:
        parsed, _ = interpret_purchase_date(str(raw_date), today)
        if parsed:
            placeholders["purchase_date"] = parsed.isoformat()
    values = "\n".join(
        f"- {{{k}}} = {display_value(k, v)}"
        for k, v in placeholders.items() if v is not None
    )
    # If the ticket_field_map didn't resolve the core values (lean guide, or an
    # extractor shape the map doesn't fit) — or it's a generic run — hand the agent
    # the raw ticket to pull número/fecha/total from itself. No per-portal map needed.
    raw_ticket = ""
    if guide.is_generic or any(placeholders.get(k) is None for k in ("facturacion_folio", "total")):
        raw_ticket = (
            "\n\n# TICKET (raw JSON — read número/folio, fecha, and total from here "
            "as the portal asks)\n" + json.dumps(ticket, ensure_ascii=False)
        )
    label = "MERCHANT GUIDE" if not guide.is_generic else "HINTS (no specific guide — adapt)"
    return (
        f"Generate AND SUBMIT (issue) a CFDI invoice — this run issues it. {guide.description}\n\n"
        f"# {label} ({guide.id}, verified {guide.last_verified})\n"
        f"{guide.body}\n\n"
        f"# PATIENCE LIMITS\n"
        f"- wait_seconds: {guide.patience_wait_seconds}\n"
        f"- max_reload_cycles: {guide.patience_max_reload_cycles}\n\n"
        f"{submit_instructions(guide.stop_before_labels)}\n\n"
        f"# VALUES (substitute into the guide's {{placeholders}}; use verbatim)\n"
        f"{values}"
        f"{raw_ticket}"
    )


def ground_truth(guide: Guide) -> str:
    labels = " / ".join(guide.stop_before_labels)
    return (
        "Success means: the invoice form was filled with the provided values, "
        f"the final submit button ({labels}) WAS clicked, the portal visibly "
        "confirmed the invoice was emitted (confirmation message, folio fiscal "
        "or download links), and the agent called confirm_emission. Stopping "
        "before submission, or claiming emission without visible portal "
        "confirmation, means FAILURE."
    )


def run_agent(guide: Guide, ticket: dict, fiscal: dict, *, headless: bool, model: str,
              fallback_model: str, profiles_dir: str) -> dict:
    """Run the browser agent until it emits the invoice or gives up. Returns the
    report (status + payload). Each guide keeps its own Chrome profile under
    profiles_dir, so portal sessions and cookies survive between runs."""
    _build_and_inject_userscript()
    profile = f"{profiles_dir}/{guide.id}"
    browser = Browser(
        headless=headless,
        keep_alive=True,
        window_size={"width": 1280, "height": 900},
        user_data_dir=profile,
        minimum_wait_page_load_time=3.0,
        wait_for_network_idle_page_load_time=6.0,
        enable_default_extensions=False,
        args=_extension_args(),
    )
    tools = build_tools()
    agent = Agent(
        task=build_task(guide, ticket, fiscal, today=date.today()),
        browser=browser,
        tools=tools,
        llm=ChatOpenAI(model=model),
        fallback_llm=ChatOpenAI(model=fallback_model),
        extend_system_message=POLICY,
        initial_actions=[{"navigate": {"url": guide.portal_url, "new_tab": False}}],
        use_judge=True,
        ground_truth=ground_truth(guide),
    )
    assert_guards(tools)
    return asyncio.run(_drive(agent, browser, guide, profile))


async def _drive(agent: Agent, browser: Browser, guide: Guide, profile: str) -> dict:
    try:
        history = await agent.run(max_steps=40)
    finally:
        # keep_alive leaves closing to us; a kill that fails must not mask the result,
        # and its stale lock files must not block the profile's next run
        with suppress(Exception):
            await browser.kill()
        for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            with suppress(OSError):
                (Path(profile).expanduser() / lock).unlink()
    return report_from_history(history, guide)


def derive_status(*, is_done: bool, is_successful: bool, is_validated: bool | None, payload: dict) -> str:
    if not is_done:
        return "incomplete_max_steps"
    if is_successful and "confirmation" in payload:
        # nobody verifies an unattended emission next, so the judge must agree
        return "judge_failed" if is_validated is False else "submitted"
    portal_errors = " ".join(payload.get("portal_errors_verbatim", [])).lower()
    if payload.get("reason") == "already_invoiced" or "ya facturado" in portal_errors or "previamente facturado" in portal_errors:
        return "already_invoiced"
    # an abort, or done() without a confirmed emission
    return "aborted"


def report_from_history(history, guide: Guide) -> dict:
    final = history.final_result()
    try:
        payload = json.loads(final or "{}")
    except ValueError:
        payload = None
    if not isinstance(payload, dict):  # the agent ended with done(text=...) instead of an action
        payload = {"final_text": final}

    usage = history.usage
    return {
        "status": derive_status(
            is_done=history.is_done(),
            is_successful=bool(history.is_successful()),
            is_validated=history.is_validated(),
            payload=payload,
        ),
        "guide_id": guide.id,
        **payload,
        "steps_taken": history.number_of_steps(),
        "unmapped_errors": len([e for e in history.errors() if e]),
        "usage": {
            "total_tokens": usage.total_tokens if usage else None,
            "by_model": {name: stats.invocations for name, stats in usage.by_model.items()} if usage else {},
        },
    }
