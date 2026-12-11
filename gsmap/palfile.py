"""A palette file, in either form alchemy has kept one: since alchemy
d35f847ff4 a JASC-PAL text file (NAME.pal: "JASC-PAL", "0100", the count, then
a line "r g b" per colour), before that a picture (NAME.png) whose pixels are
the colours, 16 a row. Either way colour n is row n // 16, place n % 16.
"""

import io
import os

from PIL import Image

from .fsio import atomic_write

JASC = "JASC-PAL"


def source(folder, stem):
    """The palette file a built palette (stem.gbapal.lz and so on) is made
    from: stem.pal, or stem.png in older checkouts; the .png when neither is
    there, for messages."""
    pal = os.path.join(folder, stem + ".pal")
    return pal if os.path.exists(pal) else os.path.join(folder, stem + ".png")


def is_jasc(path):
    return path.lower().endswith(".pal")


def _jasc_lines(path):
    with open(path, encoding="ascii", newline="") as f:
        text = f.read()
    lines = text.splitlines()
    if len(lines) < 3 or lines[0].strip() != JASC:
        raise ValueError(f"{path} isn't a JASC-PAL palette")
    return text, lines


def colours(path):
    """Every colour of the palette file, [(r, g, b)], in order."""
    if is_jasc(path):
        _, lines = _jasc_lines(path)
        count = int(lines[2])
        return [tuple(int(v) for v in line.split()[:3]) for line in lines[3:3 + count]]
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        return [rgb.getpixel((x, y)) for y in range(rgb.height) for x in range(rgb.width)]


def rows(path):
    """The palette as rows of 16 colours."""
    c = colours(path)
    return [c[i:i + 16] for i in range(0, len(c), 16)]


def write_row(path, row, new):
    """Colours 1-15 of row `row` set to `new`, the rest of the file as it was."""
    cols = list(colours(path))
    for c, rgb in enumerate(new[:15], start=1):
        if row * 16 + c >= len(cols):
            raise ValueError(f"{path} has no colour {row * 16 + c}")
        cols[row * 16 + c] = tuple(int(v) for v in rgb[:3])
    write_colours(path, cols)


def write_colours(path, new):
    """Every colour of the palette file set to `new` [(r, g, b)], as many as
    it holds, the file's format kept."""
    count = len(colours(path))
    if len(new) != count:
        raise ValueError(f"{path} holds {count} colours, not {len(new)}")
    if is_jasc(path):
        text, lines = _jasc_lines(path)
        newline = "\r\n" if "\r\n" in text else "\n"
        for n, rgb in enumerate(new):
            rgb = [int(v) for v in rgb[:3]]
            if [int(v) for v in lines[3 + n].split()[:3]] != rgb:  # the others' lines kept exactly
                lines[3 + n] = " ".join(map(str, rgb))
        atomic_write(path, (newline.join(lines) + (newline if text.endswith(("\n", "\r")) else "")).encode("ascii"))
        return
    with Image.open(path) as img:
        img.load()
        w = img.width
        n_pal = len(img.getpalette() or []) // 3
        if img.mode == "P":
            pal = img.getpalette()[:3 * n_pal]
            was = list(pal)
            for n, rgb in enumerate(new):
                i = img.getpixel((n % w, n // w))
                rgb = [int(v) for v in rgb[:3]]
                if was[3 * i:3 * i + 3] != rgb:  # only those that change: pixels may share an entry
                    pal[3 * i:3 * i + 3] = rgb
            img.putpalette(pal)
            out = img
        else:
            out = img.convert("RGB")
            for n, rgb in enumerate(new):
                out.putpixel((n % w, n // w), tuple(int(v) for v in rgb[:3]))
        buf = io.BytesIO()
        out.save(buf, "PNG")
        mode = img.mode
    data = buf.getvalue()
    if mode == "P":
        from .sprites import _palette_entries
        data = _palette_entries(data, n_pal)
    atomic_write(path, data)
