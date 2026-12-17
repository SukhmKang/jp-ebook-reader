"""Validation and conditional R2 writes shared by the book maintenance tools."""

import base64
import hashlib
import json
import re
import unicodedata
from itertools import zip_longest

from botocore.exceptions import ClientError

import jev


JEV_LOOKUP_VERSION = 3


def is_book_key(key: str) -> bool:
    """Restrict book operations to root exports, excluding dictionaries and backups."""
    return (isinstance(key, str) and key.endswith(".json") and bool(key[:-5].strip())
            and key.isprintable() and "/" not in key and "\\" not in key
            and not key.lower().startswith((".", "jmdict"))
            and key.lower() != "manifest.json")


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= 2**53 - 1


def _validate_annotations(paragraph, width, height, index):
    # JS addresses use UTF-16 code units even for supplementary kanji.
    annotations = paragraph["ruby"]
    if not isinstance(annotations, list):
        raise ValueError(f"Invalid ruby list on page {index + 1}")
    encoded = paragraph["text"].encode("utf-16-le")
    cursor = 0
    for item in annotations:
        if not isinstance(item, dict) or not isinstance(item.get("bounding_box"), dict):
            raise ValueError(f"Invalid ruby on page {index + 1}")
        start, end, base, kana, score = (item.get(k) for k in ("start", "end", "base", "text", "confidence"))
        x, y, w, h = (item["bounding_box"].get(k) for k in ("x", "y", "w", "h"))
        if not (_integer(start, cursor) and _integer(end, start+1) and 2*end <= len(encoded)
                and isinstance(base, str) and base.encode("utf-16-le") == encoded[2*start:2*end]
                and isinstance(kana, str) and re.fullmatch("[ぁ-ゖァ-ヺゝゞヽヾー]+", unicodedata.normalize("NFKC", kana))
                and type(score) in (float, int) and 0 <= score <= 1
                and _integer(x) and _integer(y) and _integer(w, 1) and _integer(h, 1)
                and x+w <= width and y+h <= height):
            raise ValueError(f"Invalid ruby annotation on page {index + 1}")
        cursor = end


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
            if "ruby" in paragraph:
                _validate_annotations(paragraph, width, height, index)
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
    if not _integer(metadata.get("revision", 0)):
        raise ValueError("Invalid sense revision")
    return metadata.get("lookupVersion", 0)


def _decisions(book):
    for page in book["pages"]:
        if not page:
            continue
        for block in page["blocks"]:
            for paragraph in block["paragraphs"]:
                for word in paragraph["words"]:
                    if word.get("sense_ranking") is not None:
                        yield word["sense_ranking"]
                    if "sense_rankings" not in word:
                        continue
                    # In-box keys are JS string offsets. Zero is reserved for
                    # the primary decision and a surrogate pair is indivisible.
                    inside = word["sense_rankings"]
                    starts = set()
                    units = 0
                    for char in word["text"]:
                        if units:
                            starts.add(str(units))
                        units += 2 if ord(char) > 0xffff else 1
                    if not isinstance(inside, dict) or not starts.issuperset(inside):
                        raise ValueError("Invalid in-box Jev decision offset")
                    yield from inside.values()


def count_decisions(book):
    """Count stored decisions, including explicit abstentions and starts inside a word."""
    return sum(1 for _ in _decisions(book))


def _validate_jev(book, key):
    meta = book["sense_reranker"]
    digest = meta.get("dictionarySha256")
    if (meta.get("model") != jev.MODEL or meta.get("modelRevision") != jev.MODEL_REVISION
            or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not _integer(meta.get("revision"), 1) or not _integer(meta.get("occurrenceCount"))):
        raise ValueError(f"Invalid Jev metadata for {key}")
    count = 0
    for rank in _decisions(book):
        if not isinstance(rank, dict) or set(rank) != {"lookupVersion", "key", "target", "id", "score", "second"}:
            raise ValueError(f"Malformed Jev decision in {key}")
        sense, target = rank["id"], rank["target"]
        score, second = rank["score"], rank["second"]
        # The target may span boxes and reflect the reader's in-memory OCR
        # repairs. The reader checks its exact text and context against key.
        if (not _integer(rank["lookupVersion"]) or rank["lookupVersion"] != JEV_LOOKUP_VERSION
                or not isinstance(rank["key"], str) or not re.fullmatch(r"[0-9a-f]{16}", rank["key"])
                or not isinstance(target, str) or not target.strip()
                or sense is not None and (not isinstance(sense, str) or not sense.strip())
                or type(score) not in (int, float) or type(second) not in (int, float)
                or not 0 <= second <= score <= 1 or score + second > 1.00001
                or score + jev.MAX_CANDIDATES * second < 0.99999):
            raise ValueError(f"Invalid Jev decision in {key}")
        count += 1
    if count != meta["occurrenceCount"]:
        raise ValueError(f"Jev decision count mismatch for {key}")


def validate_book(book: dict, key: str) -> None:
    if not is_book_key(key) or not isinstance(book, dict) or book.get("filename") != key[:-5]:
        raise ValueError(f"Invalid or mismatched OCR key {key!r}")
    pages = book.get("pages")
    if (not isinstance(pages, list) or not _integer(book.get("page_count"), 1)
            or book["page_count"] != len(pages)):
        raise ValueError(f"Invalid page count for {key}")
    if not _integer(book.get("ocr_revision", 0)):
        raise ValueError(f"Invalid OCR revision for {key}")
    version = _version(book)
    if version > JEV_LOOKUP_VERSION:
        raise ValueError(f"Unsupported lookup version for {key}")
    for index, page in enumerate(pages):
        validate_page(page, index)
    if version == JEV_LOOKUP_VERSION:
        _validate_jev(book, key)
    elif (book.get("sense_reranker") or {}).get("model") == jev.MODEL:
        raise ValueError(f"Missing Jev lookup version for {key}")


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
                yield len(block["paragraphs"]), block.get("manga", False)
                for para in block["paragraphs"]:
                    yield para["text"], len(para["words"]), para.get("ruby", [])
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
    if (_version(old) == _version(new) and (old.get("sense_reranker") or {}).get("revision", 0)
            > (new.get("sense_reranker") or {}).get("revision", 0)):
        raise ValueError(f"An older sense revision cannot replace {key}")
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
