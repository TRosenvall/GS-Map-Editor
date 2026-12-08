"""Pictures of any size made to fit (gsmap/picfit.py), and the two importers
that use it, on copies: a picture brought to a size keeps its shape (fit,
fill) or doesn't (stretch); pixel art drawn big comes back exactly; colours
picked are ones the game can show; a picture's own colours go into a colour
row no block or scene code of the place uses, and no other row changes; a
sprite picture of any size is fitted to the sprite's.

Run: python3 tests/picfit.py ALCHEMY_ROOT
"""

import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from PIL import Image, ImageDraw  # noqa: E402

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, layout, picfit, sprites, tileset  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0
same_source = untouched(source)


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def refused(what, fn):
    try:
        fn()
        check(what, False, "accepted")
    except ValueError:
        check(what, True)


def png_of(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def palette_format(path):
    """What a palette file's format is: a JASC-PAL's header lines and count, or
    a palette picture's mode, size and entries."""
    if path.endswith(".pal"):
        with open(path, encoding="ascii", newline="") as f:
            text = f.read()
        return ("pal", text.splitlines()[:3], text.count("\n"), "\r\n" in text)
    with Image.open(path) as im:
        return (im.mode, im.size, len(im.getpalette()))


def landscape(w, h):
    img = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        d.line([(0, y), (w, y)], fill=(40 + y * 120 // h, 80 + y * 90 // h, 200 - y * 90 // h, 255))
    d.ellipse([w * 6 // 10, h // 8, w * 8 // 10, h // 2], fill=(255, 220, 60, 255))
    d.polygon([(0, h), (w // 3, h * 6 // 10), (w * 2 // 3, h * 8 // 10), (w, h // 2), (w, h)], fill=(30, 110, 40, 255))
    return img


# ---- fitting
pic = landscape(500, 300)
for shape in picfit.SHAPES:
    out = picfit.fitted(pic, (64, 64), shape)
    check(f"{shape}: the picture comes out the size asked for", out.size == (64, 64))
alpha = lambda img, x, y: img.getpixel((x, y))[3]  # noqa: E731
fit = picfit.fitted(pic, (64, 64), "fit")
check("fit keeps it whole: a clear border above and below a wide picture",
      alpha(fit, 32, 0) == 0 and alpha(fit, 32, 63) == 0 and alpha(fit, 32, 32) == 255)
fill = picfit.fitted(pic, (64, 64), "fill")
check("fill covers the size, its sides cut", alpha(fill, 0, 0) == 255 and alpha(fill, 63, 63) == 255)
art = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
for x in range(16):
    art.putpixel((x, x), (200, 30, 30, 255))
big = art.resize((64, 64), Image.NEAREST)
check("pixel art drawn four times bigger comes back exactly", picfit.fitted(big, (16, 16)).tobytes() == art.tobytes())
check("a colour is one the game can show", picfit.five_bit((255, 3, 130)) == (248, 0, 128))
own = picfit.own_colours(fit, 15)
check("a picture's own colours: at most 15, each one the game can show",
      0 < len(own) <= 15 and all(c == picfit.five_bit(c) for c in own), own)
plain, blended = picfit.match(fit, own), picfit.match(fit, own, dither=True)
check("matching keeps clear pixels clear and gives the rest a colour",
      all((p == 0) == (q[3] < picfit.ALPHA_CUT) for p, q in zip(plain, fit.getdata())))
check("blending mixes colours where plain matching makes bands", len(set(blended)) >= len(set(plain))
      and blended != plain)
refused("a shape the editor doesn't know is refused", lambda: picfit.fitted(pic, (8, 8), "squash"))
refused("something that isn't a picture is refused", lambda: picfit.open_picture(b"not a picture"))

# ---- tiles, on a copy of each game's places with art of their own
for game in layout.games(source):
    layout.select(game)
    real = Project(source)
    sc0 = Scenes(source)
    picks = [n for n in tileset.own_tileset_maps(real)
             if not tileset.colour_rows(real, sc0, real.maps[n])["why"]]
    if not picks:
        check(f"{game}: some place can give a picture colours of its own", False)
        continue
    m0 = real.maps[picks[0]]
    keep = {os.path.relpath(m0.folder, source), os.path.relpath(os.path.dirname(real.palette_path(m0)), source),
            layout.MOD}
    keep |= {os.path.relpath(os.path.dirname(real.label_path(label)), source) for label in m0.resources["blocks"] if label}
    tmp = tempfile.mkdtemp(prefix="gsmap-picfit-")
    try:
        mirror(source, tmp, sorted(k for k in keep if os.path.exists(os.path.join(source, k))))
        os.makedirs(os.path.join(tmp, layout.MOD), exist_ok=True)
        with fsio.transaction(tmp):
            pass
        p, sc = Project(tmp), Scenes(tmp)
        m = p.maps[m0.number]
        rows = tileset.colour_rows(p, sc, m)
        used = set(rows["used"])
        check(f"{game}: {m.number}'s free colour rows are ones no block uses", rows["free"] and not used & set(rows["free"]))
        png = png_of(landscape(500, 300))
        r = tileset.import_image(p, m, png, 1, True, size=(4, 3), shape="fill", scenes=sc)
        check(f"{game}: a 500×300 picture brought to 4×3 blocks", r["cells"] == [4, 3] and r["source"] == [500, 300])
        refused(f"{game}: more than 256 blocks is refused",
                lambda: tileset.import_image(p, m, png, 1, True, size=(20, 20), scenes=sc))
        before = p.palette_rows(m)
        fmt = palette_format(p.palette_path(m))
        with fsio.transaction(tmp):
            r = tileset.import_image(p, m, png, 1, False, size=(4, 3), colours="own", dither=True, scenes=sc)
        p2 = Project(tmp)
        m2 = p2.maps[m.number]
        after = p2.palette_rows(m2)
        row = r["own_row"]
        check(f"{game}: the picture's colours went into free row {row}", row in rows["free"])
        check(f"{game}: and no other colour row changed", all(after[i] == before[i] for i in range(len(before)) if i != row))
        check(f"{game}: the row holds the colours the report gave",
              [list(c) for c in after[row][1:16]] == r["own_colours"])
        check(f"{game}: the palette file keeps its format", palette_format(p2.palette_path(m2)) == fmt)
        mt = p2.load_metatiles(m2).rows
        new = [b for line in r["blocks"] for b in line if b is not None]
        check(f"{game}: its new blocks draw with that row",
              new and all(((e >> 12) & 15) == row for b in new for e in mt[b]
                          if e & 0x3FF), new[:3])
        check(f"{game}: the place still draws", p2.render(m2).size[0] > 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # A place sharing its colours with another can't take colours of its own.
    shared = next((n for n, m in real.maps.items() if m.resources and m.resources.get("palette") and any(
        o is not m and o.resources and o.resources.get("palette") == m.resources["palette"] for o in real.maps.values())), None)
    if shared:
        check(f"{game}: a place sharing its colours can't take colours of its own",
              bool(tileset.colour_rows(real, sc0, real.maps[shared])["why"]))

# ---- a sprite's picture, of any size
layout.select(next(iter(layout.games(source))))
tmp = tempfile.mkdtemp(prefix="gsmap-picfit-")
try:
    mirror(source, tmp, [layout.SPRITE_PICTURE_DIR, layout.MOD])
    with fsio.transaction(tmp):
        pass
    sp = sprites.Sprites(tmp)
    one = next(s for s in sp.summary() if s["frames"] >= 2 and s["width"] >= 16)
    info = sp.info(one["id"])
    out, rep = sp.fit(one["id"], png_of(landscape(300, 200)), 1, "fit", True)
    check("a 300×200 picture is fitted to one of a sprite's pictures",
          out.size == (info["width"], info["height"]) and rep["resized"] and rep["source"] == [300, 200])
    check("with the sprites' colours", set(out.getdata()) <= set(range(len(sp.palette()))))
    refused("a whole strip still has to be laid out as the strip is",
            lambda: sp.fit(one["id"], png_of(landscape(300, 200))))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

check("the real game source is as it was", same_source())
print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
