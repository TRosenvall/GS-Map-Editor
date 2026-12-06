"""Any picture made to fit the game: brought to a size (keeping its shape with
a clear border, keeping it and cutting the edges, or stretched), shrunk
smoothly, and its colours matched to the few the game has there, plainly or
blended (dithered). The tile importer (tileset.import_image) and the
Sprites page's pictures (sprites.Sprites.fit) both use it.

Colours are as the game shows them: five bits a channel, so a colour picked
here is one of the 32 levels the hardware has for each of red, green and
blue.
"""

import io

from PIL import Image

from .i18n import tr

MAX_PIXELS = 4096 * 4096   # a picture brought in, before it's decoded
ALPHA_CUT = 128            # less opaque than this is clear
SHAPES = ("fit", "fill", "stretch")


def open_picture(data):
    """The picture in these bytes, RGBA; refused if it isn't one or is huge."""
    try:
        img = Image.open(io.BytesIO(data), formats=["PNG", "GIF", "BMP", "JPEG", "WEBP"])
        if img.width * img.height > MAX_PIXELS:
            raise ValueError(tr("That picture is too big."))
        img.load()  # a damaged file only fails once its pixels are read
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError(tr("That doesn't look like a PNG, GIF, BMP, JPEG or WebP picture.")) from None
    return img.convert("RGBA")


def _pixel_scale(img, size):
    """The whole number the picture is bigger than size by, when it is pixel
    art drawn big (the same each way), else 0."""
    w, h = size
    if img.width % w or img.height % h:
        return 0
    s = img.width // w
    return s if s > 1 and img.height == h * s else 0


def fitted(img, size, shape="fit"):
    """img brought to size (w, h). fit: its shape kept, whole, a clear border
    around; fill: its shape kept, filling size, its edges cut; stretch: made
    exactly that size. Shrinking is smooth (clear parts don't darken the
    edges), except for pixel art drawn a whole number of times bigger, which
    comes back pixel for pixel."""
    if shape not in SHAPES:
        raise ValueError(tr("Unknown way to fit a picture: {shape}.", shape=shape))
    w, h = size
    if (img.width, img.height) == (w, h):
        return img.copy()
    scale = _pixel_scale(img, size)
    if scale:
        return shrink_pixel_art(img, size, scale)
    if shape == "stretch":
        return _resized(img, (w, h))
    k = min(w / img.width, h / img.height) if shape == "fit" else max(w / img.width, h / img.height)
    nw, nh = max(1, round(img.width * k)), max(1, round(img.height * k))
    small = _resized(img, (nw, nh))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(small, ((w - nw) // 2, (h - nh) // 2))
    return out


def _resized(img, size):
    # Premultiplied, so clear pixels' colours don't bleed into the edges.
    big = img.width > size[0] or img.height > size[1]
    method = Image.Resampling.LANCZOS if big else Image.Resampling.NEAREST
    return img.convert("RGBa").resize(size, method).convert("RGBA")


def shrink_pixel_art(rgba, size, scale):
    """Art drawn `scale` times bigger, down to size: each block of pixels
    becomes its most common colour, or clear where most of it is, so pixel
    art drawn big comes back exactly; a block with no colour in the majority
    (a painting rather than pixel art) takes their average."""
    w, h = size
    src = rgba.load()
    out = Image.new("RGBA", size)
    dst = out.load()
    half = scale * scale / 2
    for y in range(h):
        for x in range(w):
            counts = {}
            for dy in range(scale):
                for dx in range(scale):
                    q = src[x * scale + dx, y * scale + dy]
                    q = (0, 0, 0, 0) if q[3] < ALPHA_CUT else q[:3] + (255,)
                    counts[q] = counts.get(q, 0) + 1
            best, n = max(counts.items(), key=lambda kv: kv[1])
            if n <= half and best[3]:
                inked = [(q, c) for q, c in counts.items() if q[3]]
                total = sum(c for _, c in inked)
                if total > half:
                    best = tuple(round(sum(q[k] * c for q, c in inked) / total) for k in range(3)) + (255,)
            dst[x, y] = best
    return out


def five_bit(rgb):
    """A colour as the game can show it: each channel one of 32 levels,
    written as 8 bits the way the game's palettes write them (level × 8)."""
    return tuple(min(255, (v + 4)) >> 3 << 3 for v in rgb)


def own_colours(img, count=15):
    """The `count` colours that best draw the picture's opaque pixels, as
    the game can show them, fewer if it has fewer."""
    px = [q[:3] for q in img.getdata() if q[3] >= ALPHA_CUT]
    if not px:
        return []
    strip = Image.new("RGB", (len(px), 1))
    strip.putdata(px)
    distinct = len(set(px))
    q = strip.quantize(colors=min(count, distinct), method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = q.getpalette()[:3 * min(count, distinct)]
    out = []
    for i in range(0, len(pal), 3):
        c = five_bit(tuple(pal[i:i + 3]))
        if c not in out:
            out.append(c)
    return out


def _distance(a, b):
    # Weighted like the eye: green counts most, blue least.
    return (a[0] - b[0]) ** 2 * 3 + (a[1] - b[1]) ** 2 * 4 + (a[2] - b[2]) ** 2 * 2


def match(img, colours, dither=False):
    """Each pixel's colour among `colours` ([(r, g, b)]): a list, row by row,
    of 0 for a clear pixel and 1 + the colour's place for the rest. With
    dither, each pixel's miss is passed on to its neighbours (Floyd and
    Steinberg), so blends and gradients come through as mixed pixels."""
    if not colours:
        return [0] * (img.width * img.height)
    w, h = img.size
    src = list(img.getdata())
    cache = {}

    def nearest(rgb):
        got = cache.get(rgb)
        if got is None:
            got = cache[rgb] = min(range(len(colours)), key=lambda c: _distance(rgb, colours[c]))
        return got
    out = [0] * (w * h)
    if not dither:
        for i, q in enumerate(src):
            if q[3] >= ALPHA_CUT:
                out[i] = 1 + nearest(q[:3])
        return out
    err = [[0.0, 0.0, 0.0] for _ in range(w * h)]
    for y in range(h):
        for x in range(w):
            i = y * w + x
            q = src[i]
            if q[3] < ALPHA_CUT:
                continue
            want = [min(255.0, max(0.0, q[k] + err[i][k])) for k in range(3)]
            c = nearest(tuple(int(round(v)) for v in want))
            out[i] = 1 + c
            miss = [want[k] - colours[c][k] for k in range(3)]
            for dx, dy, part in ((1, 0, 7 / 16), (-1, 1, 3 / 16), (0, 1, 5 / 16), (1, 1, 1 / 16)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and ny < h and src[ny * w + nx][3] >= ALPHA_CUT:
                    e = err[ny * w + nx]
                    for k in range(3):
                        e[k] += miss[k] * part
    return out
