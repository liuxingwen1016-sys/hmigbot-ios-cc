"""Measure isolated, corresponding single-line text directly in bound screenshots."""
from io import BytesIO
import math
from statistics import median


CONTRACT = 'single-line-ink-v1'
MAX_PIXELS = 24_000_000
CONTRAST = 55
MIN_CORRELATION = 0.82


def checked_image(raw, viewport):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('rendered text replay requires Pillow on the host') from exc

    try:
        with Image.open(BytesIO(raw), formats=('PNG', 'JPEG')) as encoded:
            width, height = encoded.size
            native_width, native_height = viewport[2] - viewport[0], viewport[3] - viewport[1]
            if (width * height > MAX_PIXELS
                    or abs((width / height) / (native_width / native_height) - 1.0) > .01):
                raise ValueError('rendered text screenshot does not match its native viewport')
            if 'transparency' in encoded.info or (
                    'A' in encoded.getbands() and encoded.getchannel('A').getextrema() != (255, 255)):
                raise ValueError('rendered text screenshot contains transparent pixels')
            return encoded.convert('RGB')
    except Image.DecompressionBombError as exc:
        raise ValueError('rendered text screenshot exceeds supported dimensions') from exc


def _contrast_mask(crop, *, contrast=None):
    from PIL import Image, ImageChops

    width, height = crop.size
    edges = (crop.crop((0, 0, width, 1)), crop.crop((0, height - 1, width, height)),
             crop.crop((0, 0, 1, height)), crop.crop((width - 1, 0, width, height)))
    samples = b''.join(edge.tobytes() for edge in edges)
    border = list(zip(samples[::3], samples[1::3], samples[2::3]))
    color = tuple(round(median(channel)) for channel in zip(*border))
    if sum(max(abs(a - b) for a, b in zip(pixel, color)) > 32 for pixel in border) > len(border) * .03:
        return None
    red, green, blue = ImageChops.difference(crop, Image.new('RGB', crop.size, color)).split()
    peak = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    cutoff = CONTRAST if contrast is None else contrast
    return peak.point([0] * cutoff + [255] * (256 - cutoff))


def _line(image, frame, width, height):
    from PIL import Image, ImageFilter

    sx, sy = image.width / width, image.height / height
    left, top, right, bottom = (fn(value * scale) for fn, value, scale in
        zip((math.ceil, math.ceil, math.floor, math.floor), frame, (sx, sy, sx, sy)))
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height
            and right - left >= 16 and bottom - top >= 12 and (right - left) * (bottom - top) <= 700_000):
        return None
    mask = _contrast_mask(image.crop((left, top, right, bottom)))
    box = mask.getbbox() if mask is not None else None
    if not box or not (0 < box[0] < box[2] < mask.width and 0 < box[1] < box[3] < mask.height):
        return None
    tight = mask.crop(box)
    line_width, line_height = tight.width / sx, tight.height / sy
    if not (7 <= line_height <= 34 and line_width >= 1.6 * line_height
            and .06 < tight.histogram()[255] / (tight.width * tight.height) < .76):
        return None
    occupied_rows = tight.resize((1, tight.height), Image.Resampling.BOX).tobytes()
    if b'\x00' * max(2, math.ceil(sy)) in occupied_rows:
        return None
    fingerprint = tight.resize((120, 24), Image.Resampling.BOX).filter(ImageFilter.GaussianBlur(1.3)).tobytes()
    normalized = ((left + box[0]) / sx, (top + box[1]) / sy,
                  (left + box[2]) / sx, (top + box[3]) / sy)
    return tuple(round(value, 6) for value in normalized), fingerprint


def corresponding_boxes(source_image, target_image, source_frame, target_frame, width, height):
    source = _line(source_image, source_frame, width, height)
    target = _line(target_image, target_frame, width, height)
    if source is None or target is None:
        return None
    first, second = source[1], target[1]
    n, first_sum, second_sum = len(first), sum(first), sum(second)
    cov = n * sum(a * b for a, b in zip(first, second)) - first_sum * second_sum
    variance_a = n * sum(a * a for a in first) - first_sum * first_sum
    variance_b = n * sum(b * b for b in second) - second_sum * second_sum
    if cov <= 0 or variance_a <= 0 or variance_b <= 0:
        return None
    correlation = cov / math.sqrt(variance_a * variance_b)
    if correlation < MIN_CORRELATION:
        return None
    return source[0], target[0], round(correlation, 6)
