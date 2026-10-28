"""OpenAI as seen over HTTP (POST /v1/chat/completions), for respx.

`completion` builds one canned reply. `FakeOpenAI` answers a whole run the way
the models would for one ticket: the vision transcription, each step of the
browser agent — reading the page from browser-use's real DOM dump and the
values from its real task prompt — and the judge at the end.
"""

import json
import re

import httpx

UUID_RE = re.compile(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}", re.I)


def completion(content: str) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 1760000000,
        "model": "gpt-5.4",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    })


class FakeOpenAI:
    def __init__(self, ticket: dict):
        self.ticket = ticket
        self.agent_steps = 0
        self.judged = False
        self.receptor_started = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        response_format = body.get("response_format") or {}
        if response_format.get("type") == "json_object":
            return completion(json.dumps(self.ticket))
        if "verdict" in response_format["json_schema"]["schema"]["properties"]:
            self.judged = True
            return completion(json.dumps({"reasoning": "The portal confirmed it.", "verdict": True, "failure_reason": "",
                                          "impossible_task": False, "reached_captcha": False}))
        self.agent_steps += 1
        prompt = "\n".join(_texts(body["messages"]))
        return completion(json.dumps(self.step(prompt)))

    def step(self, prompt: str) -> dict:
        """The agent's next move on the Double R Diner portal (tests/support/fake_portal.py)."""
        values = dict(re.findall(r"^- \{(\w+)\} = (.*)$", prompt, re.M))
        # the system prompt documents a <browser_state> too; the live one comes last
        page = prompt[prompt.rindex("<browser_state>"):prompt.rindex("</browser_state>")]
        url = re.search(r"Tab \w+: (\S+)", page).group(1)

        if "Factura emitida" in page:
            confirmation = next(line.strip() for line in page.splitlines() if "Factura emitida" in line)
            return _output("The portal confirmed the invoice.", {"confirm_emission": {
                "final_url": url, "confirmation": confirmation, "portal_errors_verbatim": [],
                "fields_filled": f"Folio = {values['facturacion_folio']}\nRFC = {values['rfc']}",
            }})
        if "ya fue facturado" in page:
            return _output("The portal says the ticket was already invoiced.", {"abort": {
                "reason": "already_invoiced", "detail": "El portal dice que este ticket ya fue facturado",
                "final_url": url, "portal_errors_verbatim": ["Este ticket ya fue facturado"],
            }})
        # browser-use runs at most 5 actions per step, so the receptor takes two
        if "name=rfc" in page and not self.receptor_started:
            self.receptor_started = True
            return _output(
                "Fill the receptor.",
                {"input": {"index": _index(page, "rfc"), "text": values["rfc"], "clear": True}},
                {"input": {"index": _index(page, "razon_social"), "text": values["nombre"], "clear": True}},
                {"input": {"index": _index(page, "cp"), "text": values["cp"], "clear": True}},
                {"select_dropdown": {"index": _index(page, "regimen"), "text": values["regimen_fiscal"].split(" - ", 1)[1]}},
                {"select_dropdown": {"index": _index(page, "uso"), "text": values["uso_cfdi"].split(" - ", 1)[1]}},
            )
        if "name=rfc" in page:
            return _output(
                "Add the email and emit.",
                {"input": {"index": _index(page, "email"), "text": values["email"], "clear": True}},
                {"click": {"index": _index(page, "emitir")}},
            )
        return _output(
            "Look up the ticket.",
            {"input": {"index": _index(page, "folio"), "text": values["facturacion_folio"], "clear": True}},
            {"type_slowly": {"index": _index(page, "total"), "text": values["total"], "delay_ms": 10}},
            {"click": {"index": _index(page, "buscar")}},
        )


def _output(goal, *actions):
    return {"evaluation_previous_goal": "Success", "memory": goal, "next_goal": goal, "action": list(actions)}


def _index(page, name):
    return int(re.search(rf"\[(\d+)\]<\w+ [^\n]*\bname={name}\b", page).group(1))


def _texts(messages):
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            yield content
        else:
            yield from (part["text"] for part in content if part.get("type") == "text")
