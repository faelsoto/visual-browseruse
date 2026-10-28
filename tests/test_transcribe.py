import base64
import io
import json

import httpx
import respx
from PIL import Image

from cfdi.transcribe import TRANSCRIBE_PROMPT, normalize_image, parse_json, request_transcription
from tests.support.fake_openai import completion


def test_asks_the_vision_model_for_the_ticket_json():
    openai = respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=completion('{"facturadata": {"store_name": "Double R Diner"}}'))

    reply = request_transcription(b"\xff\xd8\xff\xe0jpeg", "image/jpeg", "gpt-5.4")

    assert reply == '{"facturadata": {"store_name": "Double R Diner"}}'
    assert json.loads(openai.calls.last.request.content) == {
        "model": "gpt-5.4",
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": TRANSCRIBE_PROMPT},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0jpeg").decode()}},
        ]}],
        "response_format": {"type": "json_object"},
    }


def test_an_empty_reply_is_an_empty_string():
    respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=httpx.Response(200, json={
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1760000000, "model": "gpt-5.4",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": None}, "finish_reason": "stop"}],
    }))

    assert request_transcription(b"jpeg", "image/jpeg", "gpt-5.4") == ""


def test_the_prompt_asks_for_what_bxf_and_the_matcher_need():
    for key in ("facturadata", "store_name", "rfc", "fecha", "total", "moneda", "folio", "sucursal", "legible", "confianza"):
        assert f'"{key}"' in TRANSCRIBE_PROMPT


def test_parse_json_digs_the_object_out_of_prose_or_gives_up():
    assert parse_json('Here it is: {"facturadata": {"store_name": "Double R Diner"}} enjoy') == {"facturadata": {"store_name": "Double R Diner"}}
    assert parse_json("Here it is: {store_name: Double R Diner}") is None
    assert parse_json("") is None


def test_normalize_image_flattens_transparency_and_turns_photos_upright():
    buf = io.BytesIO()
    Image.new("RGBA", (300, 100), (200, 30, 30, 128)).save(buf, format="PNG")
    flattened, mime = normalize_image(buf.getvalue())

    rotated = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # orientation: the camera was held sideways
    Image.new("RGB", (300, 100), (10, 20, 30)).save(rotated, format="JPEG", exif=exif)
    upright, _ = normalize_image(rotated.getvalue())

    assert mime == "image/jpeg"
    assert [Image.open(io.BytesIO(flattened)).mode, Image.open(io.BytesIO(flattened)).size] == ["RGB", (300, 100)]
    assert Image.open(io.BytesIO(upright)).size == (100, 300)
