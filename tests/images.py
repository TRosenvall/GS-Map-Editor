"""The Images page's reading and writing (gsmap/images.py), on a copy of a
checkout's graphics folder: every picture listed comes back unchanged when
saved and brought in again, a written file keeps its format, art drawn bigger
comes back exactly, banked pictures keep each tile to its bank, and wrong
pictures and paths are refused.

Run: python3 tests/images.py ALCHEMY_ROOT
"""

import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PIL import Image  # noqa: E402

from gsmap import fsio, images, layout  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-port")
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


for game in layout.games(source):
    layout.select(game)
    tmp = tempfile.mkdtemp(prefix="gsmap-images-")
    try:
        here = images.graphics_dir(source)
        there = images.graphics_dir(tmp)
        shutil.copytree(here, there, ignore=shutil.ignore_patterns("sprite", "tileset"))
        im = images.Images(tmp)
        listed = im.list()
        check(f"{game}: the game's other pictures are listed", len(listed) > 1000, len(listed))
        check(f"{game}: sprites, tile sets and palettes are left to their own pages",
              not any(e["path"].split("/")[0] in images.SKIP or e["name"].endswith("_palette") for e in listed))

        # Every picture, as the page shows it, brought back gives the same colour numbers.
        differs = [e["path"] for e in listed
                   if list(im.fit(e["path"], im.png(e["path"]))[0].getdata())
                   != list(Image.open(im.path(e["path"])).getdata())]
        check(f"{game}: every picture brought back as saved keeps its colour numbers", not differs, differs[:3])

        some = next(e for e in listed if e["width"] >= 16 and e["colours"] >= 16)
        path = im.path(some["path"])
        before = open(path, "rb").read()
        original = list(Image.open(path).getdata())
        shown = Image.open(io.BytesIO(im.png(some["path"])))
        big = shown.resize((shown.width * 3, shown.height * 3), Image.NEAREST)
        out, report = im.fit(some["path"], png(big))
        check(f"{game}: art drawn 3 times bigger comes back exactly", list(out.getdata()) == original
              and report["scale"] == 3 and report["changed"] == 0, report)

        flipped = shown.transpose(Image.FLIP_LEFT_RIGHT)
        with fsio.transaction(tmp):
            report = im.replace(some["path"], png(flipped))
        after = open(path, "rb").read()
        meta = lambda data: [(k, v) for k, v in images._chunks(data) if k != b"IDAT"]  # noqa: E731
        check(f"{game}: a new picture is written in the file's own format, palette and all",
              meta(after) == meta(before) and report["changed"] > 0, report)
        check(f"{game}: and shows the new picture",
              list(Image.open(path).convert("RGB").getdata()) == list(flipped.convert("RGB").getdata()))
        with fsio.transaction(tmp):
            im.replace(some["path"], png(shown))
        # A palette may list a colour twice, so the numbers can differ where the colours can't.
        check(f"{game}: bringing the old one back shows it as it was",
              list(Image.open(path).convert("RGB").getdata()) == list(shown.convert("RGB").getdata()))

        # A banked picture keeps each tile to its bank whatever is drawn on it.
        banked = next((e for e in listed if im.info(e["path"])["banked"]), None)
        if banked:
            bpath = im.path(banked["path"])
            old = Image.open(bpath)
            pal = old.getpalette()
            noise = Image.new("RGB", old.size)
            noise.putdata([tuple(pal[((x * 7 + y * 13) % banked["colours"]) * 3:][:3])
                           for y in range(old.height) for x in range(old.width)])
            out, report = im.fit(banked["path"], png(noise))
            px = out.load()
            mixed = any(len({px[x, y] // 16 for y in range(ty, ty + 8) for x in range(tx, tx + 8) if px[x, y] % 16}) > 1
                        for ty in range(0, old.height, 8) for tx in range(0, old.width, 8))
            check(f"{game}: a picture whose tiles each use one row of colours keeps them so", report["banked"] and not mixed)

        wrong = Image.new("RGB", (some["width"] + 1, some["height"]))
        try:
            im.fit(some["path"], png(wrong))
            check(f"{game}: a picture of the wrong size is refused", False)
        except ValueError as e:
            check(f"{game}: a picture of the wrong size is refused, saying the size", f"{some['width']}×" in str(e), e)
        for bad in ("../../../../etc/passwd", "sprite/isaac.png", "/etc/hosts", some["path"][:-4] + ".tsv", ""):
            try:
                im.path(bad)
                check(f"{game}: only listed pictures can be read or written ({bad})", False)
            except ValueError:
                check(f"{game}: only listed pictures can be read or written ({bad!r})", True)
        exported = im.export(some["path"], os.path.join(tmp, "exports"))
        check(f"{game}: saving a picture copies its file", open(exported, "rb").read() == open(path, "rb").read())
        check(f"{game}: the checkout's own file is untouched", open(os.path.join(here, some["path"]), "rb").read() == before)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
