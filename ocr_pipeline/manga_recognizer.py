"""Offline second opinion for isolated manga lines and balloons, not entire pages.

Run with venv-reranker/bin/python ocr_pipeline/manga_recognizer.py and provide a
JSON array of image paths on stdin. Stdout is a same-order JSON array of strings.
The optional environment needs torch, transformers, numpy, Pillow and the cached
Hugging Face checkpoint. No tokenizer, network or model download is needed.

These are candidate transcripts only. The model can invent plausible text and
doesn't give character coordinates. Never replace OCR boxes with its output.
"""

import json
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image

MODEL = "kha-white/manga-ocr-base"
REVISION = "aa6573bd10b0d446cbf622e29c3e084914df9741"
BATCH_SIZE = 8


@lru_cache(maxsize=1)
def _load():
    # Optional dependencies stay out of the regular OCR pipeline.
    try:
        import numpy as np
        import torch
        from huggingface_hub import try_to_load_from_cache
        from transformers import VisionEncoderDecoderModel
    except ImportError as exc:
        raise RuntimeError("Run manga_recognizer.py with venv-reranker/bin/python") from exc

    config = try_to_load_from_cache(MODEL, "config.json", revision=REVISION)
    if not isinstance(config, str):
        raise RuntimeError(f"Offline manga OCR needs the cached {MODEL} revision {REVISION}")
    folder = Path(config).parent
    # Character-level decoding only requires the vocabulary, not MeCab.
    vocab = (folder / "vocab.txt").read_text(encoding="utf-8").splitlines()
    model = VisionEncoderDecoderModel.from_pretrained(folder, local_files_only=True).eval()
    if (len(vocab) != model.config.decoder.vocab_size
            or vocab[:5] != ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]"]):
        raise RuntimeError("Manga OCR checkpoint and character vocabulary disagree")
    return np, torch, model, vocab


def _decode(ids, vocab):
    if not ids or ids[0] != 2:  # [CLS]
        return ""
    chars = []
    # The decoder start token and first generated token can both be [CLS].
    for token in ids[2 if ids[:2] == [2, 2] else 1:]:
        if token == 3:  # [SEP] followed by batch padding
            return "".join(chars)
        if not 5 <= token < len(vocab) or vocab[token].startswith("<unused"):
            return ""  # Dropping unknown symbols would silently join unrelated spans.
        chars.append(vocab[token])
    return ""  # Reject truncated answers.


def _prepare(image):
    if image.width == 0 or image.height == 0:
        return None
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.new("L", image.size, 255)
        image.paste(rgba.convert("L"), mask=rgba.getchannel("A"))
    gray = image.convert("L")
    low, high = gray.getextrema()
    if low == high:
        return None
    return gray.resize((224, 224), Image.Resampling.BILINEAR)


def _infer(crops):
    np, torch, model, vocab = _load()
    # Match the checkpoint's ViT preprocessor: grayscale replicated to RGB,
    # then rescaled to [-1, 1]. Keep the checkpoint's four-beam generation.
    with torch.inference_mode():
        pixels = torch.from_numpy(np.stack([np.asarray(crop) for crop in crops]))
        pixels = pixels.float().div_(127.5).sub_(1.0)
        pixels = pixels[:, None].expand(-1, 3, -1, -1).contiguous()
        output = model.generate(pixels, max_length=128)
    return [_decode(row, vocab) for row in output.tolist()]


def recognize(images: list[Image.Image]) -> list[str]:
    """Return unmodified model text, or an empty string for unusable crops."""
    results = [""] * len(images)
    for start in range(0, len(images), BATCH_SIZE):
        crops = {}
        for index, image in enumerate(images[start:start + BATCH_SIZE], start):
            crop = _prepare(image)
            if crop is not None:
                crops[index] = crop
        if crops:
            for index, text in zip(crops, _infer(crops.values()), strict=True):
                results[index] = text
    return results


def _read_paths(paths):
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p for p in paths):
        raise ValueError("Expected a JSON array of local image paths")
    results = []
    for start in range(0, len(paths), BATCH_SIZE):
        images = []
        for path in paths[start:start + BATCH_SIZE]:
            with Image.open(path) as source:
                images.append(source.copy())
        results.extend(recognize(images))
    return results


def main():
    try:
        result = _read_paths(json.load(sys.stdin))
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Manga recognition failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
