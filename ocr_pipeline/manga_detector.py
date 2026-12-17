"""Local page rasterization and Manga text-region proposals. No network."""
import hashlib
import json
import os
import uuid
from pathlib import Path
import subprocess
from io import BytesIO

from PIL import Image

MODEL = Path(__file__).parent / "cache/manga/detector.onnx"
DIGEST = "065744e91c0594ad8663aa8b870ce3fb27222942eded5a3cc388ce23421bd195"
LABELS = ["bubble", "speech", "free"]


def raster(pdf, number, size=2160):
    if number < 1:
        raise ValueError("Page numbers start at 1")
    data = subprocess.run(["pdftoppm", "-f", str(number), "-l", str(number),
                           "-scale-to", str(size), "-singlefile", "-gray", str(Path(pdf).resolve())],
                          check=True, stdout=subprocess.PIPE).stdout
    return Image.open(BytesIO(data)).convert("L")


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
    os.replace(tmp, path)


class Detector:
    """Pinned RT-DETRv2 checkpoint. Coordinates relative to the original image."""
    def __init__(self, model=MODEL, threads=4):
        import onnxruntime as ort
        if hashlib.sha256(Path(model).read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Unexpected detector SHA-256")
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])

    def __call__(self, image):
        import numpy as np
        inp = image.resize((640, 640), Image.Resampling.BILINEAR).convert("RGB")
        labels, boxes, scores = self.session.run(None, {
            "images": np.array(inp, dtype=np.float32).transpose(2, 0, 1)[None] / 255.,
            "orig_target_sizes": np.array([[10000, 10000]], dtype=np.int64),
        })
        regions = []
        for label, box, score in zip(labels[0], boxes[0], scores[0]):
            if score < .26:
                continue
            xy = np.clip(box, 0, 10000).round().astype(int).tolist()
            if xy[0] < xy[2] and xy[1] < xy[3]:
                regions.append(dict(kind=LABELS[label], box=xy, score=round(float(score), 4)))
        return regions
