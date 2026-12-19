"""A private, standalone contact sheet. No scripts, external links or fonts."""

import base64
from html import escape
from io import BytesIO

from PIL import Image, ImageDraw


def _preview(image, box):
    if not box:
        box = dict(x=0, y=0, w=image.width, h=image.height)
    x, y, w, h = (box[k] for k in ("x", "y", "w", "h"))
    pad = min(64, max(28, w, h))
    left, top = max(x-pad, 0), max(y-pad, 0)
    thumb = image.crop((left, top, min(x+w+pad, image.width), min(y+h+pad, image.height)))
    ImageDraw.Draw(thumb).rectangle((x-left-2, y-top-2, x+w-left+1, y+h-top+1), outline="#cc4422")
    thumb.thumbnail((210, 260))
    data = BytesIO()
    thumb.save(data, format="PNG")
    return '<img alt="Scan" src="data:image/png;base64,' + base64.b64encode(data.getvalue()).decode() + '">'


def review_html(rows, directory):
    groups = {}
    for row in rows:
        events = [e for e in row["novel"]["events"] if e["action"] == "review"]
        events.extend(dict(g, kind="glyph") for g in row["glyphs"] if not g["changed"])
        if not events:
            continue
        n = row["page"]
        with Image.open(directory / f"page_{n-1:04d}.jpg") as source:
            image = source.convert("RGB")
            for e in events:
                preview = _preview(image, e.get("bounding_box"))
                detail = [e.get("base") or e.get("before"), e.get("after") or e.get("reading")]
                description = " → ".join(escape(v) for v in detail if v)
                opinions = "<br>".join(escape(k.split("/")[-1]) + " · " + escape(v or "unclear")
                                       for k, v in e.get("visual", {}).items())
                groups.setdefault(e["kind"], []).append(
                    f"<article><b>Page {n}</b>{preview}{description}<br>"
                    f"{escape(e.get('reason', ''))}<br>{opinions}</article>")
    parts = ['''<!doctype html><meta charset="utf-8"><title>Novel OCR review</title>
<style>body{font:16px system-ui;margin:2rem;color:#202124}section{display:grid;gap:1em;
grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}article{border:1px solid #ccc;
padding:12px;overflow-wrap:anywhere}img,b{display:block;margin-bottom:10px}</style>
<h1>Unresolved OCR findings</h1><p>Boxes outline the scanned ink. Alternatives are unverified.</p>''']
    if not groups:
        parts.append("<p>No open findings.</p>")
    for key, group in sorted(groups.items(), key=lambda entry: entry[0] == "disagreement"):
        parts.append(f"<h2>{escape(key.replace('_', ' ').title())} ({len(group)})</h2><section>")
        parts.extend(group)
        parts.append("</section>")
    return "".join(parts).encode()
