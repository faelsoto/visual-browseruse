# visual-browseruse

The facturación API that BXF calls to invoice tickets: a browser agent fills the
merchant's portal and the CFDI arrives by email. Needs [uv](https://docs.astral.sh/uv/),
Node and Google Chrome.

## Setup (once)

```sh
uv sync
npm install
cp .env.example .env
```

In `.env`, fill `DJANGO_SECRET_KEY` (any random string: `openssl rand -hex 32`),
`OPENAI_API_KEY`, and copy `FACTURACION_API_KEY` and `FACTURACION_WEBHOOK_SECRET` from
bxf's `.env`.

## Database

```sh
uv run manage.py migrate           # creates db.sqlite3 with its tables
uv run manage.py createsuperuser   # your login for http://127.0.0.1:8000/admin
```

Run `migrate` again after every pull. If you change `solicitudes/models.py`, run
`uv run manage.py makemigrations` and then `migrate`. To start over, delete `db.sqlite3`
and run `migrate`.

## Run

In two terminals:

```sh
uv run manage.py runserver   # the API on http://127.0.0.1:8000
uv run manage.py worker      # does the work: runs the agent, sends the callbacks to BXF
```

Point bxf at it with `FACTURACION_API_URL=http://127.0.0.1:8000` in its `.env`. Every
ticket and its callbacks show up in http://127.0.0.1:8000/admin.

## Tests

```sh
uv run pytest
```
