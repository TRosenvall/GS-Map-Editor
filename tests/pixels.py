"""The pixel editor's reading and writing, on a copy of each game's pictures
and of the places drawn on: a sprite's picture, a picture of the Images page
and a block's tiles each come back as drawn, change nothing else, keep their
file's format, and refuse drawings that don't fit; a block given tiles of its
own looks the same and shares no tile afterwards.

Run: python3 tests/pixels.py ALCHEMY_ROOT
"""

import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PIL import Image  # noqa: E402

from gsmap import fsio, images, layout, sprites, tileset  # noqa: E402
from gsmap.project import Project  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0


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


def mirror(real, mine, copy):
    """mine/ as real/: the entries in `copy` (relative paths, nested with /)
    copied or made real, everything else linked."""
    os.makedirs(mine, exist_ok=True)
    for name in os.listdir(real):
        here = [c.split("/", 1)[1] for c in copy if "/" in c and c.split("/", 1)[0] == name]
        if here:
            mirror(os.path.join(real, name), os.path.join(mine, name), here)
        elif name in copy:
            (shutil.copytree if os.path.isdir(os.path.join(real, name)) else shutil.copy)(
                os.path.join(real, name), os.path.join(mine, name))
        else:
            os.symlink(os.path.join(real, name), os.path.join(mine, name))


def meta(path):
    with open(path, "rb") as f:
        return [(k, v) for k, v in images._chunks(f.read()) if k != b"IDAT"]


def pixels_of(path, box=None):
    with Image.open(path) as img:
        img.load()
        return list((img.crop(box) if box else img).getdata())


for game in layout.games(source):
    layout.select(game)
    p = Project(source)
    own = p.maps[tileset.own_tileset_maps(p)[0]]
    shared = next(m for m in p.maps.values() if not tileset.own_tileset(p, m) and m.resources
                  and len(p.load_metatiles(m).rows) > 50)  # a place, not a placeholder like EmptyMap
    gdir = os.path.relpath(images.graphics_dir(source), source)
    keep = [gdir] + [os.path.relpath(m.folder, source) for m in (own, shared)]
    tmp = tempfile.mkdtemp(prefix="gsmap-pixels-")
    try:
        mirror(source, tmp, keep)
        with fsio.transaction(tmp):
            pass  # a transaction folder of its own

        # ---- a sprite's picture
        sp = sprites.Sprites(tmp)
        one = next(s for s in sp.summary() if s["frames"] >= 2 and s["width"] >= 8)
        info = sp.info(one["id"])
        strip = os.path.join(tmp, info["file"])
        before = pixels_of(strip)
        got = sp.pixels(one["id"], 1)
        check(f"{game}: a sprite's picture reads as its colour numbers",
              got["width"] * got["height"] == len(got["pixels"]) and len(got["palette"]) == 224, got["width"])
        with fsio.transaction(tmp):
            sp.set_pixels(one["id"], 1, got["pixels"])
        check(f"{game}: saved as read, the strip's pictures are the same", pixels_of(strip) == before)
        drawn = list(got["pixels"])
        drawn[0] = 5 if drawn[0] != 5 else 6
        with fsio.transaction(tmp):
            sp.set_pixels(one["id"], 1, drawn)
        check(f"{game}: a pixel drawn comes back", sprites.Sprites(tmp).pixels(one["id"], 1)["pixels"] == drawn)
        w, h = info["width"], info["height"]
        after = pixels_of(strip)
        check(f"{game}: and the sprite's other pictures are untouched",
              after[:w * h] == before[:w * h] and after[2 * w * h:] == before[2 * w * h:])
        refused(f"{game}: a drawing of the wrong size is refused", lambda: sp.set_pixels(one["id"], 1, drawn[:-1]))
        refused(f"{game}: a colour the sprites haven't got is refused",
                lambda: sp.set_pixels(one["id"], 1, [224] + drawn[1:]))
        refused(f"{game}: a picture the sprite hasn't got is refused",
                lambda: sp.set_pixels(one["id"], info["frames"], drawn))

        # ---- a picture of the Images page
        im = images.Images(tmp)
        listed = im.list()
        for e in [next((e for e in listed if im.info(e["path"])["banked"]), None),
                  next(e for e in listed if e["width"] >= 16 and e["colours"] >= 16)]:
            if e is None:
                continue
            path = im.path(e["path"])
            fmt, before = meta(path), pixels_of(path)
            got = im.pixels(e["path"])
            with fsio.transaction(tmp):
                im.set_pixels(e["path"], got["pixels"])
            check(f"{game}: {e['path']} saved as read keeps its file's format and pixels",
                  meta(path) == fmt and pixels_of(path) == before)
            drawn = list(got["pixels"])
            drawn[0] = 1 if drawn[0] != 1 else 2
            with fsio.transaction(tmp):
                im.set_pixels(e["path"], drawn)
            check(f"{game}: a pixel drawn on it comes back", pixels_of(path) == drawn)
            if got["banked"]:
                mixed = list(drawn)
                mixed[0], mixed[1] = 1, 17
                refused(f"{game}: two rows of colours in one 8×8 square are refused",
                        lambda: im.set_pixels(e["path"], mixed))
            refused(f"{game}: a colour the picture hasn't got is refused",
                    lambda: im.set_pixels(e["path"], [e["colours"]] + drawn[1:]))

        # ---- a block's tiles
        tp = Project(tmp)
        for m in (tp.maps[own.number], tp.maps[shared.number]):
            mt = tp.load_metatiles(m)
            layer = next(i for i in range(len(m.layers)) if m.priority[i])
            block = next(b for b in range(1, len(mt.rows))
                         if all(not e["locked"] for e in tileset.block_tiles(tp, m, b, layer)["entries"]))
            got = tileset.block_tiles(tp, m, block, layer)
            check(f"{game}: {m.number}'s block {block} reads as four tiles with their rows",
                  len(got["entries"]) == 4 and all(len(v) == 64 for v in got["tiles"].values()))
            check(f"{game}: {m.number} says which places share its art",
                  bool(got["places"]) != got["own_tileset"], got["places"])
            key = got["entries"][0]["tile"]
            b, t = map(int, key.split(":"))
            sheet = tp.label_path(m.resources["blocks"][b - 1])
            fmt, before = meta(sheet), pixels_of(sheet)
            drawn = list(got["tiles"][key])
            drawn[9] = (drawn[9] + 1) % 16
            with fsio.transaction(tmp):
                tileset.set_block_tiles(tp, m, block, layer, {key: drawn})
            again = tileset.block_tiles(Project(tmp), m, block, layer)
            check(f"{game}: a pixel drawn on the block comes back", again["tiles"][key] == drawn)
            after = pixels_of(sheet)
            x, y = (t % 32) * 8 + 1, (t // 32) * 8 + 1
            sw = Image.open(sheet).width
            check(f"{game}: only that pixel of the sheet changed, and its format stayed",
                  [i for i in range(len(after)) if after[i] != before[i]] == [y * sw + x] and meta(sheet) == fmt)
            refused(f"{game}: a tile the block doesn't use is refused",
                    lambda: tileset.set_block_tiles(tp, m, block, layer, {"1:0" if key != "1:0" else "1:1": drawn}))
            refused(f"{game}: a value over 15 is refused",
                    lambda: tileset.set_block_tiles(tp, m, block, layer, {key: [16] + drawn[1:]}))

        # ---- a block given tiles of its own
        m = tp.maps[own.number]
        layer = next(i for i in range(len(m.layers)) if m.priority[i])
        mt = tp.load_metatiles(m)
        busy = next((b for b in range(1, len(mt.rows))
                     if any(tileset.block_tiles(tp, m, b, layer)["users"].values())
                     and all(not e["locked"] for e in tileset.block_tiles(tp, m, b, layer)["entries"])), None)
        if busy is not None:
            was = tileset.block_tiles(tp, m, busy, layer)
            others = {r: list(v) for r, v in enumerate(mt.rows) if r != busy}
            with fsio.transaction(tmp):
                report = tileset.separate_block(tp, m, busy, layer)
            tp2 = Project(tmp)
            now = tileset.block_tiles(tp2, tp2.maps[m.number], busy, layer)
            looks = lambda d: [(d["tiles"][e["tile"]], e["hflip"], e["vflip"], e["row"]) for e in d["entries"]]  # noqa: E731
            check(f"{game}: a block given its own tiles looks the same", looks(now) == looks(was), report)
            check(f"{game}: and shares no tile with another block now",
                  not any(now["users"].values()) and report["copied"] > 0, now["users"])
            rows = tp2.load_metatiles(tp2.maps[m.number]).rows
            check(f"{game}: and every other block is as it was", {r: list(v) for r, v in enumerate(rows) if r != busy} == others)
        # ---- tiles the place's animations draw over
        found = False
        for mm in tp.maps.values():
            anim = tp.animated_tiles(mm) if mm.resources else {}
            if not anim:
                continue
            rows_ = tp.load_metatiles(mm).rows
            for li in range(len(mm.layers)):
                b = next((b for b, r in enumerate(rows_)
                          if any(mm.char_base[li] * 512 + (e & 0x3FF) in anim for e in r)), None)
                if b is not None:
                    d = tileset.block_tiles(tp, mm, b, li)
                    check(f"{game}: an animated block of {mm.number} is shown as animated and can't be drawn on",
                          any(e["animated"] and e["locked"] for e in d["entries"]))
                    check(f"{game}: its animated tiles come from the place's animation sheet",
                          any(path == tp.label_path(mm.resources["sheet_d"]) for path, _ in anim.values()))
                    found = True
                    break
            if found:
                break
        check(f"{game}: some place has animated tiles", found)
        refused(f"{game}: a place sharing its art can't give a block tiles of its own",
                lambda: tileset.separate_block(tp, tp.maps[shared.number], 1, 0))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
