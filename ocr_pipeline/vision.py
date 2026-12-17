"""Vision page requests. Never turn a failed response into a blank page."""

import base64
import sys
import time
from pathlib import Path

import httpx
from PIL import Image

from book_store import validate_page

VISION_API_URL = "https://vision.googleapis.com/v1/images:annotate"


class VisionConfigurationError(RuntimeError):
    """Credentials are missing or rejected. Stop the entire batch."""


class PageError(RuntimeError):
    """A page still needs OCR and must not be published."""


class _Retry(PageError):
    pass


def _check_error(error: dict, status=200):
    if not isinstance(error, dict):
        error = {}
    code = error.get("code", status)
    if type(code) is not int:
        code = status
    reason = error.get("status", "")
    # Avoid printing a request URL or an error body that could include a key.
    if (code in {7, 16, 401, 403} or status in {401, 403}
            or reason in {"UNAUTHENTICATED", "PERMISSION_DENIED"}
            or "API_KEY_INVALID" in str(error) or "api key not valid" in str(error).lower()):
        raise VisionConfigurationError("Google Vision rejected the API credentials")
    if (code in {2, 4, 8, 10, 13, 14, 408, 429} or status in {408, 429}
            or status >= 500 or isinstance(code, int) and code >= 500):
        raise _Retry(f"Temporary Vision error {code}")
    raise PageError(f"Vision rejected this page (code {code})")


def _annotation(response):
    if response.status_code in {401, 403}:
        _check_error({}, response.status_code)
    try:
        data = response.json()
    except ValueError:
        if response.status_code >= 400:
            _check_error({}, response.status_code)
        raise _Retry("Unreadable Vision response") from None
    if not isinstance(data, dict):
        raise _Retry("Malformed Vision response")
    if response.status_code >= 400 or "error" in data:
        _check_error(data.get("error") or {}, response.status_code)
    responses = data.get("responses")
    if not isinstance(responses, list) or len(responses) != 1 or not isinstance(responses[0], dict):
        raise _Retry("Missing Vision page response")
    annotation = responses[0]
    if "error" in annotation:
        _check_error(annotation["error"])
    # Vision returns one empty annotation for a page with no detected text.
    if not annotation:
        return {}
    document = annotation.get("fullTextAnnotation")
    if not isinstance(document, dict):
        raise _Retry("Missing document text annotation")
    pages = document.get("pages")
    if not isinstance(pages, list) or len(pages) != 1 or not isinstance(pages[0], dict):
        raise _Retry("Unexpected Vision page count")
    if not isinstance(document.get("text"), str) or not isinstance(pages[0].get("blocks"), list):
        raise _Retry("Incomplete Vision document")
    return document


def vertices_to_bbox(vertices):
    if not vertices:
        raise ValueError("Missing OCR coordinates")
    xs = [v.get("x", 0) for v in vertices]
    ys = [v.get("y", 0) for v in vertices]
    x, y = min(xs), min(ys)
    return {"x": x, "y": y, "w": max(xs) - x, "h": max(ys) - y}


def _group(raw, children, key):
    item = {"text": "".join(child["text"] for child in children), key: children}
    vertices = raw.get("boundingBox", {}).get("vertices")
    if vertices:
        item["bounding_box"] = vertices_to_bbox(vertices)
    return item


def _word(raw, width, height):
    symbols = raw["symbols"]
    text = "".join(symbol["text"] for symbol in symbols)
    word = {"text": text, "bounding_box": vertices_to_bbox(raw["boundingBox"]["vertices"])}
    # Local checkpoints retain glyph evidence for future OCR fixes. This is
    # stripped after visual verification, before the reader export is written.
    evidence = []
    parent = word["bounding_box"]
    for symbol in symbols:
        try:
            box = vertices_to_bbox(symbol["boundingBox"]["vertices"])
            if not (0 <= box["x"] < box["x"] + box["w"] <= width
                    and 0 <= box["y"] < box["y"] + box["h"] <= height):
                return word
            if not all(parent[a] <= box[a] + box[s] / 2 <= parent[a] + parent[s]
                       for a, s in (("x", "w"), ("y", "h"))):
                return word
        except (ValueError, KeyError, TypeError, AttributeError):
            return word
        evidence.append({"text": symbol["text"], "confidence": symbol.get("confidence"),
                         "bounding_box": box})
    if evidence:
        word["_symbols"] = evidence
    return word


def _parse(annotation, width, height):
    blocks = []
    for source in annotation.get("pages", []):
        for block in source.get("blocks", []):
            paragraphs = [_group(p, [_word(w, width, height) for w in p.get("words", [])], "words")
                          for p in block.get("paragraphs", [])]
            blocks.append(_group(block, paragraphs, "paragraphs"))
    return {"width": width, "height": height, "blocks": blocks,
            "full_text": annotation.get("text", "")}


def ocr_page(image_path: Path, api_key: str) -> dict:
    with Image.open(image_path) as img:
        width, height = img.size
    payload = {"requests": [{
        "image": {"content": base64.b64encode(image_path.read_bytes()).decode("ascii")},
        "features": [{"type": "DOCUMENT_TEXT_DETECTION"}],
        "imageContext": {"languageHints": ["ja"]},
    }]}
    for attempt in range(4):
        try:
            response = httpx.post(VISION_API_URL, headers={"X-Goog-Api-Key": api_key},
                                  json=payload, timeout=60)
            page = _parse(_annotation(response), width, height)
            validate_page(page, 0)
            return page
        except (httpx.RequestError, _Retry, ValueError, KeyError, TypeError, AttributeError) as exc:
            reason = str(exc) if isinstance(exc, _Retry) else type(exc).__name__
            if attempt == 3:
                raise PageError(f"{image_path.name}: {reason} after four attempts") from None
            print(f"[retry] {image_path.name}: {reason}", file=sys.stderr)
            delay = 2**attempt
            if isinstance(exc, _Retry):
                value = response.headers.get("Retry-After", "")
                if value.isdigit():
                    delay = max(delay, min(60, int(value)))
            time.sleep(delay)
