"""Run the pinned offline clock reader on pixels produced by native replay."""

from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory


ASSETS = {
    'tesseract.mjs': '047f2c228776ce2ed7c3451049ccf8f5754ae556d0d8ba601d5c4aae93187494',
    'tesseract-core.wasm': '9d923238a5f02bed97ac789f7819f51aa9b591f14d41cb0d96dc690aae833390',
    'eng.traineddata.gz': '45b4cb346724ac1774f1c36f42f182b887bcdb28ebe63e6fff90ac41f3fcff91',
}


def verify_assets(directory):
    for name, digest in ASSETS.items():
        path = directory / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'installed offline clock OCR asset is missing or changed: {name}')


def normalize(image):
    from PIL import Image, ImageOps

    gray = image.convert('L')
    width, height = gray.size
    darkest, lightest = gray.getextrema()
    if darkest == lightest:
        raise ValueError('offline clock OCR crop has no text pixels')
    corners = [gray.getpixel((x, y)) for x in (0, width - 1) for y in (0, height - 1)]
    if median(corners) < 128:
        gray = ImageOps.invert(gray)
    gray = ImageOps.autocontrast(gray)
    bounds = gray.point(lambda value: 255 if value <= 175 else 0).getbbox()
    if bounds is None:
        raise ValueError('offline clock OCR crop has no text pixels')
    text = gray.crop(bounds)
    # Normalize type scale and add whitespace for the single-line OCR model.
    width = round(text.width * 41 / text.height)
    if not 1 <= width <= 4096:
        raise ValueError('offline clock OCR crop has invalid text geometry')
    return ImageOps.expand(text.resize((width, 41), Image.Resampling.LANCZOS), 12, 255)


def read_frames(node, frames):
    from PIL import Image

    helper = Path(__file__).with_name('native_countdown_ocr.mjs')
    environment = {key: value for key, value in os.environ.items() if key not in ('NODE_OPTIONS', 'NODE_PATH')}
    with TemporaryDirectory(prefix='i2h-clock-ocr-') as scratch:
        images = []
        for index, path in enumerate(frames):
            output = Path(scratch) / f'{index:04d}.pgm'
            with Image.open(path) as image:
                normalize(image).save(output, format='PPM')
            images.append(str(output))
        try:
            result = subprocess.run([node, helper], input=json.dumps(images), env=environment,
                                    capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError('offline clock OCR did not complete') from exc
    if result.returncode != 0:
        raise ValueError('installed offline clock OCR failed')
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    if len(rows) != len(frames) or not all(isinstance(row, list) and len(row) == 1 for row in rows):
        raise ValueError('offline clock OCR did not produce one reading per original frame')
    return [row[0] for row in rows]
