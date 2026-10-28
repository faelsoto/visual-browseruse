"""A merchant's self-invoicing portal (Double R Diner), served for real on
127.0.0.1 so the agent's Chrome drives it end to end. Records every form it
receives; a folio listed in `invoiced` gets the portal's "already invoiced" error.

    lookup (folio + total) → receptor data → "Emitir Factura" → confirmation with UUID
"""

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl

LOOKUP = """
<h1>Facturación Double R Diner</h1>
<form method="post" action="/receptor">
  <label>Folio de facturación <input name="folio" type="text"></label>
  <label>Total <input name="total" type="text"></label>
  <button name="buscar" type="submit">Buscar ticket</button>
</form>"""

RECEPTOR = """
<h1>Datos fiscales</h1>
<form method="post" action="/emitir">
  <input type="hidden" name="folio" value="{folio}">
  <label>RFC <input name="rfc" type="text"></label>
  <label>Razón social <input name="razon_social" type="text"></label>
  <label>Código postal <input name="cp" type="text"></label>
  <label>Régimen fiscal <select name="regimen">
    <option value="">Selecciona</option>
    <option value="601">General de Ley Personas Morales</option>
    <option value="612">Personas Físicas con Actividades Empresariales y Profesionales</option>
  </select></label>
  <label>Uso de CFDI <select name="uso">
    <option value="">Selecciona</option>
    <option value="G03">Gastos en general</option>
    <option value="S01">Sin efectos fiscales</option>
  </select></label>
  <label>Correo <input name="email" type="text"></label>
  <button name="emitir" type="submit">Emitir Factura</button>
</form>"""

ALREADY_INVOICED = "<h1>Facturación Double R Diner</h1><p>Este ticket ya fue facturado.</p>"

EMITTED = "<h1>Listo</h1><p>Factura emitida. Folio fiscal: 6F9619FF-8B86-D011-B42D-00C04FC964FF. La enviamos a {email}.</p>"


@dataclass
class Portal:
    url: str
    submissions: list = field(default_factory=list)


@contextmanager
def fake_portal(invoiced=()):
    portal = Portal(url="")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._page(LOOKUP)

        def do_POST(self):
            form = dict(parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
            portal.submissions.append({"path": self.path, "form": form})
            if self.path == "/receptor":
                page = ALREADY_INVOICED if form["folio"] in invoiced else RECEPTOR.format(folio=escape(form["folio"]))
            else:
                page = EMITTED.format(email=escape(form["email"]))
            self._page(page)

        def _page(self, body):
            html = f'<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Double R Diner</title></head><body>{body}</body></html>'
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    portal.url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield portal
    finally:
        server.shutdown()
