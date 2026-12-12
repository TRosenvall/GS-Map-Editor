"""The game's other pictures for the Images page: title screens, menu icons,
fonts, monsters in battle, effects and the rest of graphics/, less the
sprites (their own page), the tile sets (the place editor's) and the palette
files.

Each picture is an indexed PNG whose palette holds the colours the game shows
it with, and the build reads its colour numbers. So a picture brought in is
matched, pixel by pixel, to the nearest colour of that picture's own palette,
and written back with the file's palette, bit depth and transparency exactly
as they were: only the colour numbers change.

Two rules keep the numbers right where colours alone can't say:
- where the new pixel has exactly the colour the old one had, it keeps the
  old number (a palette may list one colour twice, or a 16-colour bank's
  colour 0 may be the backdrop);
- a picture whose every 8×8 tile keeps to one bank of 16 colours (16-colour
  tiles, each with its own palette) is matched tile by tile within that
  tile's bank, so no tile mixes palettes the game can't show together.
"""

import io
import os
import struct
import zlib

from PIL import Image

from . import battlepal, layout
from .fsio import atomic_write
from .i18n import tr
from .sprites import ALPHA_CUT, MAX_PIXELS, _shrink

SKIP = ("sprite", "tileset", "palettes")  # folders other pages own, or palettes only


def graphics_dir(root):
    return os.path.join(root, os.path.dirname(layout.SPRITE_PICTURE_DIR))


def _chunks(data):
    out, i = [], 8
    while i < len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        out.append((kind, data[i + 8:i + 8 + n]))
        i += 12 + n
    return out


def _chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


class Images:
    def __init__(self, root):
        self.root = root
        self.base = graphics_dir(root)

    def list(self):
        """Every picture the page offers: [{path, folder, name, width, height, colours}]."""
        out = []
        labels = battlepal.picture_labels(self.root)
        for folder, dirs, files in os.walk(self.base):
            rel_dir = os.path.relpath(folder, self.base)
            top = rel_dir.split(os.sep)[0]
            if top in SKIP:
                dirs[:] = []
                continue
            dirs.sort()
            for name in sorted(files):
                if not name.endswith(".png") or name.endswith("_palette.png"):
                    continue
                path = os.path.join(folder, name)
                try:
                    with Image.open(path) as img:
                        if img.mode != "P":
                            continue
                        size = img.size
                        colours = len(img.getpalette() or []) // 3
                except OSError:
                    continue
                rel = os.path.relpath(path, self.base).replace(os.sep, "/")
                out.append({"path": rel, "folder": "" if rel_dir == "." else rel_dir.replace(os.sep, "/"),
                            "name": name[:-4], "width": size[0], "height": size[1], "colours": colours})
                label = labels(rel)  # a monster's enemy, a portrait's person
                if label:
                    out[-1]["label"] = label
        return out

    def _as_drawn(self, rel, img):
        """img with the colours the game draws it with: a battle sprite's are
        the sprites' shared colours (its own palette is a copy the build
        ignores, which a change to them leaves behind)."""
        if rel not in battlepal.battle_pictures(self.root):
            return img
        from .sprites import game_palette
        pal = game_palette(self.root)
        if not pal:
            return img
        out = img.copy()
        old = out.getpalette() or []
        flat = [v for c in pal for v in c[:3]]
        out.putpalette(flat + old[len(flat):])
        return out

    def path(self, rel):
        """The file for a picture the page lists, never anything else."""
        rel = (rel or "").replace("\\", "/")
        full = os.path.normpath(os.path.join(self.base, rel))
        if (not rel or rel.startswith("/") or ".." in rel.split("/") or not full.startswith(self.base + os.sep)
                or not rel.endswith(".png") or rel.split("/")[0] in SKIP or not os.path.isfile(full)):
            raise ValueError(tr("There's no picture {name}.", name=rel))
        return full

    def info(self, rel):
        full = self.path(rel)
        with Image.open(full) as img:
            img.load()
            counts = img.histogram()
            pal = self._as_drawn(rel, img).getpalette() or []
            colours = len(img.getpalette() or []) // 3
            target, why = battlepal.colours_target(self.root, rel)
            return {"path": rel, "file": os.path.relpath(full, self.root), "width": img.width, "height": img.height,
                    "colours": colours, "palette": [pal[i:i + 3] for i in range(0, colours * 3, 3)],
                    "used": sum(1 for c in counts[:colours] if c), "banked": _banked(img, colours),
                    "label": battlepal.picture_label(self.root, rel), "colours_target": target, "colours_why": why}

    def png(self, rel):
        """The picture as the game colours it (no transparency), for the page."""
        with Image.open(self.path(rel)) as img:
            img.load()
            out = self._as_drawn(rel, img).convert("RGB")
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def export(self, rel, folder):
        """The picture's own file, palette and all, saved in folder to draw on
        elsewhere; its path. A battle sprite's carries the colours the game
        draws it with (see _as_drawn), so bringing it back unchanged changes nothing."""
        full = self.path(rel)
        os.makedirs(folder, exist_ok=True)
        name = rel[:-4].replace("/", "-") + ".png"
        out = os.path.join(folder, name)
        if rel in battlepal.battle_pictures(self.root):
            with Image.open(full) as img:
                img.load()
                drawn = self._as_drawn(rel, img)
                extra = {"transparency": img.info["transparency"]} if "transparency" in img.info else {}
                drawn.save(out, "PNG", **extra)
            return out
        with open(full, "rb") as f, open(out, "wb") as g:
            g.write(f.read())
        return out

    def fit(self, rel, png_bytes):
        """The picture matched to this one's palette: (indexed image, report)."""
        full = self.path(rel)
        with Image.open(full) as old:
            old.load()
            old = old.convert("P") if old.mode != "P" else old
        old = self._as_drawn(rel, old)  # matched to the colours the game shows; write_like keeps the file's
        w, h = old.size
        pal = old.getpalette() or []
        n = len(pal) // 3
        palette = [tuple(pal[i:i + 3]) for i in range(0, n * 3, 3)]
        try:
            img = Image.open(io.BytesIO(png_bytes), formats=["PNG", "GIF", "BMP"])
            if img.width * img.height > MAX_PIXELS:
                raise ValueError(tr("That picture is too big."))
            img.load()
        except (OSError, SyntaxError, Image.DecompressionBombError):
            raise ValueError(tr("That doesn't look like a PNG, GIF or BMP picture.")) from None
        scale = img.width // w if img.width % w == 0 else 0
        if not scale or img.height != h * scale:
            raise ValueError(tr("The picture must be {w}×{h} pixels, this picture's size (or the same drawn 2, 3 or "
                                "more times bigger). This one is {iw}×{ih}.", w=w, h=h, iw=img.width, ih=img.height))
        rgba = img.convert("RGBA")
        if scale > 1:
            rgba = _shrink(rgba, (w, h), scale)
        banked = _banked(old, n)
        before = old.load()
        src = rgba.load()
        out = Image.new("P", (w, h), 0)
        dst = out.load()
        cache = {}

        def nearest(rgb, choices):
            key = (rgb, choices)
            got = cache.get(key)
            if got is None:
                got = min(choices, key=lambda c: (rgb[0] - palette[c][0]) ** 2 * 3
                          + (rgb[1] - palette[c][1]) ** 2 * 4 + (rgb[2] - palette[c][2]) ** 2 * 2)
                cache[key] = got
            return got
        everything = range(n)
        err = opaque = 0
        for ty in range(0, h, 8):
            for tx in range(0, w, 8):
                xs, ys = range(tx, min(tx + 8, w)), range(ty, min(ty + 8, h))
                bank = None
                if banked:
                    inked = [before[x, y] // 16 for y in ys for x in xs if before[x, y] % 16]
                    bank = max(set(inked), key=inked.count) if inked else None
                    if bank is None:  # an empty tile: the bank that fits the new pixels best
                        def cost(b):
                            r, total = range(b * 16, min(b * 16 + 16, n)), 0
                            for y in ys:
                                for x in xs:
                                    q = src[x, y]
                                    if q[3] >= ALPHA_CUT:
                                        p = palette[nearest(q[:3], r)]
                                        total += sum((q[k] - p[k]) ** 2 for k in range(3))
                            return total
                        bank = min(range((n + 15) // 16), key=cost)
                choices = range(bank * 16, min(bank * 16 + 16, n)) if bank is not None else everything
                for y in ys:
                    for x in xs:
                        q, was = src[x, y], before[x, y]
                        if q[3] < ALPHA_CUT:
                            # Transparent: the old number where it was a bank's colour 0, else this bank's.
                            dst[x, y] = was if was % 16 == 0 and (bank is None or was // 16 == bank) \
                                else (bank or 0) * 16
                            continue
                        if was < n and palette[was] == q[:3] and (bank is None or was // 16 == bank or was % 16 == 0):
                            c = was
                        else:
                            c = nearest(q[:3], choices)
                        p = palette[c]
                        err += (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2
                        opaque += 1
                        dst[x, y] = c
        out.putpalette(pal)
        changed = sum(1 for y in range(h) for x in range(w) if dst[x, y] != before[x, y])
        report = {"scale": scale, "changed": changed, "closeness": round((err / opaque) ** 0.5, 1) if opaque else 0,
                  "banked": banked}
        return out, report

    def preview(self, rel, png_bytes):
        out, report = self.fit(rel, png_bytes)
        buf = io.BytesIO()
        out.convert("RGB").save(buf, "PNG")
        return buf.getvalue(), report

    def replace(self, rel, png_bytes):
        out, report = self.fit(rel, png_bytes)
        write_like(self.path(rel), out)
        return report

    def pixels(self, rel):
        """The picture's colour numbers, for drawing on in the editor."""
        info = self.info(rel)
        with Image.open(self.path(rel)) as img:
            img.load()
            px = list(img.getdata())
        return {"width": info["width"], "height": info["height"], "pixels": px, "palette": info["palette"],
                "transparent": [], "banked": info["banked"]}

    def set_pixels(self, rel, pixels):
        """Write the picture's colour numbers, as drawn in the editor; a banked
        picture's 8×8 squares must each keep to one row of 16 colours."""
        info = self.info(rel)
        w, h, n = info["width"], info["height"], info["colours"]
        if not isinstance(pixels, list) or len(pixels) != w * h \
                or not all(isinstance(v, int) and 0 <= v < n for v in pixels):
            raise ValueError(tr("That drawing doesn't fit this picture."))
        if info["banked"]:
            for ty in range(0, h, 8):
                for tx in range(0, w, 8):
                    banks = {pixels[y * w + x] // 16 for y in range(ty, ty + 8) for x in range(tx, tx + 8)
                             if pixels[y * w + x] % 16}
                    if len(banks) > 1:
                        raise ValueError(tr("Each 8×8 square can use colours from only one row."))
        out = Image.new("P", (w, h))
        out.putdata(pixels)
        write_like(self.path(rel), out)
        return {"changed": True}


def _banked(img, colours):
    """True when the picture has more than one bank of 16 colours and every
    8×8 tile keeps to one of them (colour 0 of a bank aside)."""
    if colours <= 16 or img.width % 8 or img.height % 8:
        return False
    px = img.load()
    for ty in range(0, img.height, 8):
        for tx in range(0, img.width, 8):
            banks = {px[x, y] // 16 for y in range(ty, ty + 8) for x in range(tx, tx + 8) if px[x, y] % 16}
            if len(banks) > 1:
                return False
    return True


def write_like(path, img):
    """Write the indexed image over the PNG at path, keeping that file's bit
    depth, palette and transparency exactly: only the pixels change. Through
    the editor's transaction, so Undo puts the old file back."""
    with open(path, "rb") as f:
        old = f.read()
    chunks = _chunks(old)
    ihdr = dict(chunks)[b"IHDR"]
    bits = ihdr[8]
    if max(img.getdata(), default=0) >= 1 << bits:
        raise ValueError(tr("The picture uses more colours than its file can hold."))
    buf = io.BytesIO()
    img = img.copy()
    img.putpalette((img.getpalette() or [])[:(1 << bits) * 3])
    img.save(buf, "PNG", bits=bits, optimize=False)
    new = dict((k, v) for k, v in _chunks(buf.getvalue()) if k == b"IHDR")
    if new[b"IHDR"][:10] != ihdr[:10]:  # width, height, bit depth and colour type
        raise ValueError(tr("Couldn't write the picture in its file's format."))
    idat = b"".join(v for k, v in _chunks(buf.getvalue()) if k == b"IDAT")
    parts = [old[:8]]
    wrote_idat = False
    for kind, body in chunks:
        if kind == b"IDAT":
            if not wrote_idat:
                parts.append(_chunk(b"IDAT", idat))
                wrote_idat = True
            continue
        parts.append(_chunk(kind, body))
    atomic_write(path, b"".join(parts))
