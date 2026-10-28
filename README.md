# visual-browseruse

A browser agent ([browser-use](https://github.com/browser-use/browser-use)) that fills
Mexican CFDI self-invoicing portals from a ticket, guided by per-merchant playbooks in
`guides/`. It runs three ways:

- `facturar.py` — CLI: one ticket JSON + one receptor RFC, supervised or `--auto-submit`.
- `webapp.py` — local Flask page: upload a photo, watch the agent.
- **The facturación API** — the service Box Factura (BXF) calls to invoice its users'
  tickets (contract: `facturacion-tickets.md` §7 in the bxf repo). Described below.

## Facturación API

BXF `POST`s a ticket photo URL plus the receptor's fiscal data and gets `202` right away.
A worker then downloads the photo, transcribes it, picks the portal guide, and runs the
agent in auto-submit mode so the portal emails the CFDI to the receptor's tracked address
(`ns-x{uid}@…`). Every status change goes back to BXF as a signed callback; BXF alone
marks a ticket invoiced, when the CFDI reaches the mailbox.

```
POST /v1/solicitudes ──202──▶ process_solicitud (db_worker)
                                 photo ─▶ transcription ─▶ 102 transcrito
                                 guide + pre-flight ─▶ 103 en_proceso
                                 browser agent ─▶ 104 esperando_cfdi | 4xx | 5xx | 599
```

### Run it

```sh
cp .env.example .env        # DJANGO_SECRET_KEY, FACTURACION_API_KEY, FACTURACION_WEBHOOK_SECRET, OPENAI_API_KEY
uv sync
uv run manage.py migrate
uv run manage.py createsuperuser   # for /admin (read-only view of solicitudes and callbacks)
uv run manage.py runserver         # the API
uv run manage.py db_worker         # the agent and the callbacks
```

`FACTURACION_API_KEY` and `FACTURACION_WEBHOOK_SECRET` must match BXF's values of the same
name. Without them (or without `OPENAI_API_KEY`) the system checks refuse to start the
server or the worker. Production also needs `DJANGO_ALLOWED_HOSTS`, `DATABASE_URL`
(Postgres), `HEADLESS=1`, `ANONYMIZED_TELEMETRY=false`, a WSGI server
(`gunicorn config.wsgi`), and `collectstatic` for the admin.

Run **one** `db_worker`: tasks run one at a time, so two agents never share a merchant's
Chrome profile. A task that runs twice on the same solicitud does nothing the second time
(two runs would mean two CFDIs).

### The contract, as implemented

`POST /v1/solicitudes` with `Authorization: Bearer <FACTURACION_API_KEY>` and
`Idempotency-Key: <referencia>-<intento>`:

| Answer | When |
| --- | --- |
| `202 {id, referencia, status: 101}` | accepted; the same Idempotency-Key answers with the same solicitud |
| `409 {error: {codigo: 409, id}}` | that referencia already has an intento in progress (101–103) |
| `422 {error: {codigo: 415}}` | the photo isn't JPG, PNG or WebP |
| `422 {error: {codigo: 412}}` | the receptor fails RFC/CP/régimen/uso/email validation |
| `422 {error: {codigo: 422}}` | missing or invalid fields (named in `mensaje`) |
| `400 {error: {codigo: 599}}` | the body isn't a JSON object |
| `401` / `503` | wrong key / the service has no key configured |

Callbacks go to the solicitud's `callback_url`, signed
`X-Facturacion-Signature: t=<unix>,v1=<HMAC-SHA256(secret, "t.body")>`, numbered by
`secuencia` and delivered strictly in order. A non-2xx answer is retried after 1 min,
5 min, 30 min, 2 h and 12 h (later callbacks wait behind it); a 4xx is final.

| Status | Raised when |
| --- | --- |
| 102 | the photo was transcribed (`transcripcion`: comercio, rfc_emisor, fecha, total, moneda, folio, sucursal, confianza) |
| 103 | a guide was chosen and the agent starts (`portal.url`) |
| 104 | the portal confirmed emission (`portal.url`, and `cfdi.uuid` when it showed one) |
| 400 | the photo isn't a readable ticket |
| 404 | no guide, no invoicing URL and no store name to search for |
| 409, 410, 412, 422, 502, 503 | the agent aborted: already invoiced, expired, fiscal data rejected, missing data, portal error, portal down |
| 410 / 422 | pre-flight: past the invoicing window / ticket lacks what the guide requires |
| 415 | the download isn't an image or is over 15 MB |
| 500 | anything unexpected (download, OpenAI, browser launch), with the reason |
| 504 | the agent ran out of steps |
| 599 | guides conflict, the judge couldn't confirm an emission, or the agent stopped without a reason |

The agent reports *why* it stopped through the `abort` action (`cfdi/guards.py`,
`ABORT_REASONS`), so these codes come from a fixed vocabulary, not from parsing prose.

### Tests

```sh
uv run pytest      # with coverage; config/, solicitudes/ and cfdi/transcribe.py must stay at 100%
```

Only HTTP is stubbed ([respx](https://lundberg.github.io/respx/), which also fails any
unstubbed call, like WebMock): S3, OpenAI and BXF. Everything else runs for real,
including `tests/system/`, where a headless Chrome drives a fake merchant portal served on
127.0.0.1 (`tests/support/fake_portal.py`) and `tests/support/fake_openai.py` answers the
agent by reading browser-use's actual page dump and task prompt. Tasks queue in memory and
run with `perform_enqueued_tasks()`; time travels with `time_machine`.
