"""Ticket photo → ticket JSON, shared by the web UI and the facturación API.

The model transcribes the WHOLE ticket (the invoicing agent may need any field:
serie, folio, billing code, items…) plus a standardized top-level `facturadata`
block: the matcher keys off store_name/rfc, and the API reports the rest to BXF
as the preliminary transcription.
"""

import base64
import io
import json
import re

from openai import OpenAI
from PIL import Image, ImageOps

TRANSCRIBE_PROMPT = (
    "Transcribe this ticket image into a single JSON object. Include EVERY piece of "
    "information visible on the ticket — store/merchant details, date and time, the "
    "folio / ticket number and any billing or facturación code, every line item with "
    "its quantity and prices, subtotal, taxes and total, payment info, and anything "
    "else printed. Transcribe exactly what you see; do not omit fields and do not "
    "invent values. In ADDITION, include a top-level key \"facturadata\" with "
    "\"store_name\" (the merchant's name) and, only if the ticket shows it, \"rfc\" "
    "(the merchant's RFC). Also put in facturadata, when the ticket shows them: "
    "\"fecha\" (purchase date as YYYY-MM-DD), \"total\" (a number), \"moneda\" (ISO "
    "code, e.g. MXN), \"folio\" (the facturación folio or code; else the ticket "
    "number) and \"sucursal\" (the branch). Always add \"legible\" (false when the "
    "image is not a readable purchase ticket) and \"confianza\" (0 to 1, how sure you "
    "are of the transcription). Return only the JSON object."
)


def parse_json(text: str) -> dict | None:
    """Best-effort parse of the model's reply into a dict (handles a stray code
    fence or surrounding prose by grabbing the outermost {...})."""
    text = (text or "").strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None
        try:
            value = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


def normalize_image(raw: bytes) -> tuple[bytes, str]:
    """Re-encode an uploaded photo into a vision-friendly JPEG: apply EXIF
    rotation, flatten to RGB, and cap the long side at 2048px (OpenAI tiles vision
    inputs around there anyway). Returns (bytes, mime). Falls back to (raw, "") if
    the bytes can't be decoded, so the caller can still try the original — a phone
    photo is often HEIC/CMYK/huge/rotated, which the image parser rejects raw."""
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((2048, 2048))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=85)
        return out.getvalue(), "image/jpeg"
    except Exception:
        return raw, ""


def request_transcription(image: bytes, mime: str, model: str) -> str:
    """Ask the vision model for the ticket JSON; returns its raw reply (parse it
    with parse_json). OpenAI errors propagate to the caller."""
    data_url = f"data:{mime};base64," + base64.b64encode(image).decode()
    completion = OpenAI().chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": TRANSCRIBE_PROMPT},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
        response_format={"type": "json_object"},
    )
    return completion.choices[0].message.content or ""
