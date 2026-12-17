"""Validation and conditional R2 writes shared by the book maintenance tools."""

import base64
import hashlib
import json
import re
from itertools import zip_longest

from botocore.exceptions import ClientError


def is_book_key(key: str) -> bool:
    """Restrict book operations to root exports, excluding dictionaries and backups."""
    return (isinstance(key, str) and key.endswith(".json") and bool(key[:-5].strip())
            and key.isprintable() and "/" not in key and "\\" not in key
            and not key.lower().startswith((".", "jmdict"))
            and key.lower() != "manifest.json")


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**53 - 1


def validate_page(page: dict, index: int) -> None:
    """A real blank page has dimensions and no text. A failed request has no page."""
    if not isinstance(page, dict):
        raise ValueError(f"Missing OCR page {index + 1}")
    width, height = page.get("width"), page.get("height")
    if not (_integer(width, 1) and _integer(height, 1)
            and _integer(page.get("page_index", index)) and page.get("page_index", index) == index
            and isinstance(page.get("full_text"), str) and isinstance(page.get("blocks"), list)):
        raise ValueError(f"Invalid OCR page {index + 1} or out of order")

    paragraphs = []
    for block in page["blocks"]:
        if not isinstance(block, dict) or not isinstance(block.get("paragraphs"), list):
            raise ValueError(f"Invalid block on page {index + 1}")
        first_paragraph = len(paragraphs)
        for paragraph in block["paragraphs"]:
            if not isinstance(paragraph, dict) or not isinstance(paragraph.get("words"), list):
                raise ValueError(f"Missing words on page {index + 1}")
            texts = []
            for word in paragraph["words"]:
                if not isinstance(word, dict) or not isinstance(word.get("text"), str) or not word["text"]:
                    raise ValueError(f"Invalid word on page {index + 1}")
                box = word.get("bounding_box")
                if not isinstance(box, dict):
                    raise ValueError(f"Missing word box on page {index + 1}")
                x, y, w, h = (box.get(field) for field in ("x", "y", "w", "h"))
                if not (_integer(x) and _integer(y) and _integer(w, 1) and _integer(h, 1)
                        and x + w <= width and y + h <= height):
                    raise ValueError(f"Invalid word box on page {index + 1}")
                texts.append(word["text"])
            if paragraph.get("text") != "".join(texts):
                raise ValueError(f"Paragraph and word text differ on page {index + 1}")
            paragraphs.append(paragraph["text"])
        if "text" in block and block["text"] != "".join(paragraphs[first_paragraph:]):
            raise ValueError(f"Block and paragraph text differ on page {index + 1}")
    # Vision adds whitespace between words and line breaks between columns.
    if re.sub(r"\s", "", "".join(paragraphs)) != re.sub(r"\s", "", page["full_text"]):
        raise ValueError(f"Search text does not match word boxes on page {index + 1}")


def _version(book):
    metadata = book.get("sense_reranker")
    if metadata is None:
        return 0
    if not isinstance(metadata, dict) or not _integer(metadata.get("lookupVersion", 0)):
        raise ValueError("Invalid lookup version")
    return metadata.get("lookupVersion", 0)


def validate_book(book: dict, key: str) -> None:
    if not is_book_key(key) or not isinstance(book, dict) or book.get("filename") != key[:-5]:
        raise ValueError(f"Invalid or mismatched OCR key {key!r}")
    pages = book.get("pages")
    if (not isinstance(pages, list) or not _integer(book.get("page_count"), 1)
            or book["page_count"] != len(pages)):
        raise ValueError(f"Invalid page count for {key}")
    if not _integer(book.get("ocr_revision", 0)):
        raise ValueError(f"Invalid OCR revision for {key}")
    _version(book)
    for index, page in enumerate(pages):
        validate_page(page, index)


def head_etag(client, bucket: str, key: str) -> str | None:
    """Return the exact quoted S3 validator. Only absence permits a new object."""
    try:
        return client.head_object(Bucket=bucket, Key=key)["ETag"]
    except ClientError as err:
        if err.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def _has_predictions(book):
    return any(
        word.get("sense_ranking") or word.get("sense_rankings")
        for page in book["pages"] if page
        for block in page["blocks"] for paragraph in block["paragraphs"]
        for word in paragraph["words"]
    )


def _same_source(first, second):
    """Compare all searchable text and word positions without copying the rankings."""
    def layout(book):
        for page in book["pages"]:
            yield page["width"], page["height"], page["full_text"], len(page["blocks"])
            for block in page["blocks"]:
                yield len(block["paragraphs"])
                for para in block["paragraphs"]:
                    yield para["text"], len(para["words"])
                    for word in para["words"]:
                        yield word["text"], word["bounding_box"]

    return (first.get("ocr_revision", 0) == second.get("ocr_revision", 0)
            and all(a == b for a, b in zip_longest(layout(first), layout(second))))


def _check_replacement(old, new, key):
    # The previous version can have null pages that this update is repairing.
    if (old.get("filename") != new["filename"] or old.get("page_count") != new["page_count"]
            or len(old.get("pages", [])) != new["page_count"]):
        raise ValueError(f"Cannot replace a different book or edition at {key}")
    if new.get("ocr_revision", 0) < old.get("ocr_revision", 0) or _version(new) < _version(old):
        raise ValueError(f"An older revision cannot replace {key}")
    for index, (prior, page) in enumerate(zip(old["pages"], new["pages"])):
        if prior and prior.get("full_text", "").strip() and not page["full_text"].strip():
            raise ValueError(f"Refusing to erase text from page {index + 1} of {key}")
    if _has_predictions(old) and not _has_predictions(new):
        raise ValueError(f"Refusing to erase all saved predictions from {key}")


def _put(client, bucket, key, data, **options):
    checksum = base64.b64encode(hashlib.md5(data).digest()).decode("ascii")
    client.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/json",
                      ContentMD5=checksum, **options)


def _verify(client, bucket, key, data):
    # Read the actual bytes. A multipart ETag is not necessarily a content hash.
    if client.get_object(Bucket=bucket, Key=key)["Body"].read() != data:
        raise RuntimeError(f"R2 readback failed for {key}")


def _reject_nonfinite(token):
    # Python accepts these extensions but the reader's JSON parser rejects them.
    raise ValueError(f"Invalid JSON number {token}")


def publish_book(client, bucket: str, key: str, data: bytes, *, expected_etag: str | None,
                 backup_prefix: str = "backups/ocr", require_same_ocr=False) -> None:
    """Publish only against the object observed before processing began."""
    book = json.loads(data, parse_constant=_reject_nonfinite)
    validate_book(book, key)
    if expected_etag is None:
        _put(client, bucket, key, data, IfNoneMatch="*")
    else:
        if not re.fullmatch(r'"[^"]+"', expected_etag):
            raise ValueError("A quoted R2 ETag is required for replacement")
        response = client.get_object(Bucket=bucket, Key=key, IfMatch=expected_etag)
        if response["ETag"] != expected_etag:
            raise RuntimeError(f"{key} changed while the book was being processed")
        original = response["Body"].read()
        if original == data:
            return
        old = json.loads(original)
        _check_replacement(old, book, key)
        if require_same_ocr:
            validate_book(old, key)
            if not _same_source(old, book):
                raise ValueError(f"Cached OCR differs from R2. Start with the current export of {key}.")
        prefix = backup_prefix.rstrip("/")
        if not prefix or any(part in {"", ".", ".."} for part in prefix.split("/")):
            raise ValueError("Invalid backup prefix")
        backup_key = f"{prefix}/{hashlib.sha256(original).hexdigest()}/{key}"
        if head_etag(client, bucket, backup_key) is None:
            _put(client, bucket, backup_key, original, IfNoneMatch="*")
        _verify(client, bucket, backup_key, original)
        # Keep custom cache and download settings while replacing the JSON.
        options = {name: response[name] for name in (
            "Metadata", "CacheControl", "ContentDisposition", "ContentLanguage", "Expires"
        ) if name in response}
        _put(client, bucket, key, data, IfMatch=expected_etag, **options)
    _verify(client, bucket, key, data)
