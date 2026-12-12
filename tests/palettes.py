"""The Colours panel's palettes (gsmap/palettes.py), on copies: a place's, the
world map's, the sprites' and a picture's colours are read and written in
their file's own format, put to colours the game can show, saved as a picture
and brought back exactly, and undone with the editor's transaction; the
sprites' pages show the new colours; wrong palettes and pictures are refused.

Run: python3 tests/palettes.py ALCHEMY_ROOT
"""

import io
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, images, layout, palettes, palfile, sprites  # noqa: E402
from gsmap import reset as resetmod  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-test")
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


def file_format(path):
    """A palette file's format, colours aside."""
    if path.endswith(".pal"):
        with open(path, encoding="ascii", newline="") as f:
            text = f.read()
        return ("pal", text.splitlines()[:3], text.count("\n"), "\r\n" in text)
    with Image.open(path) as im:
        return (im.mode, im.size, len(im.getpalette() or []))


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def png_meta(path):
    with open(path, "rb") as f:
        return [(k, v) for k, v in images._chunks(f.read()) if k != b"PLTE"]


check("a colour is put to one the game can show", palettes.snap((255, 3, 130)) == (248, 0, 128)
      and palettes.snap((4, 252, 7)) == (8, 248, 8))
refused("a target that isn't a palette is refused", lambda: palettes.parse("nonsense:1"))
refused("sprites take no name", lambda: palettes.parse("sprites:x"))

for game in layout.games(source):
    layout.select(game)
    real = Project(source)
    drawn = {n: real.label_path(m.resources["palette"]) for n, m in real.maps.items()
             if m.resources and m.resources.get("palette") and real.label_path(m.resources["palette"])}
    users = {}
    for m in real.maps.values():
        for row in [m.resources] + list(m.alternates):
            if row and row.get("palette"):
                users.setdefault(real.label_path(row["palette"]), set()).add(m.number)
    place = next((n for n, path in drawn.items() if users.get(path) == {n}), next(iter(drawn)))
    pal_dir = os.path.relpath(os.path.dirname(real.palette_path(real.maps[place])), source)
    gfx = os.path.dirname(layout.SPRITE_PICTURE_DIR)
    keep = [pal_dir, layout.WORLD_GRAPHICS, f"{gfx}/palettes", layout.SPRITE_PICTURE_DIR, layout.MOD,
            os.path.relpath(real.maps[place].folder, source)] + list(layout.MAP_TABLES)
    # A place the game switches to other colours at times (its further gMaps rows).
    # One whose colours no other place draws with, where there is one, for Reset place.
    switching = [n for n, m in real.maps.items() if len(real.colour_sets(m)) > 1]
    alt = next((n for n in switching if all(users.get(real.label_path(label)) == {n}
                                            for _row, label in real.colour_sets(real.maps[n]))),
               switching[0] if switching else None)
    if alt:
        for _row, label in real.colour_sets(real.maps[alt]):
            keep.append(os.path.relpath(os.path.dirname(real.label_path(label)), source))
        keep.append(os.path.relpath(real.maps[alt].folder, source))
    battle = next((f"{gfx}/{d}" for d in ("battle_backgrounds", "battle_bg") if os.path.isdir(os.path.join(source, gfx, d))), None)
    if battle:
        keep.append(battle)
    tmp = tempfile.mkdtemp(prefix="gsmap-palettes-")
    try:
        mirror(source, tmp, sorted(k for k in keep if os.path.exists(os.path.join(source, k))))
        project = Project(tmp)
        P = palettes.Palettes(tmp, project, Scenes(tmp))
        targets = [f"place:{place}", "sprites"] + [f"world:{s}" for s in sorted(layout.WORLD_SETS or {})]
        if battle:
            first = sorted(n for n in os.listdir(os.path.join(tmp, battle)) if n.endswith(".png"))[0]
            targets.append(f"image:{os.path.relpath(os.path.join(battle, first), gfx)}")
        else:
            check(f"{game}: battle backgrounds are pictures", False, "no battle background folder")

        for t in targets:
            d = P.describe(t)
            path = os.path.join(tmp, d["file"])
            cols = [tuple(c) for c in d["colours"]]
            check(f"{game} {t}: its colours are read ({len(cols)})", len(cols) >= 16, len(cols))
            fmt = file_format(path) if not t.startswith("image:") else png_meta(path)
            before = open(path, "rb").read()
            new = [list(c) for c in cols]
            new[1] = [255 - new[1][0], 3, 130]
            new[17 if len(new) > 17 else 2] = [10, 20, 30]
            with fsio.transaction(tmp):
                r = P.set_colours(t, new)
            got = [tuple(c) for c in P.colours(t)]
            want = [palettes.snap(c) for c in new]
            check(f"{game} {t}: new colours are written as the game can show them", got == want and r["changed"] >= 1,
                  (got[:3], want[:3], r["changed"]))
            check(f"{game} {t}: the file keeps its format",
                  (file_format(path) if not t.startswith("image:") else png_meta(path)) == fmt)
            check(f"{game} {t}: only the colours changed", sum(1 for a, b in zip(got, cols) if a != b) <= 2)

            # Saved as a picture and brought back: the same colours; drawn bigger too.
            pic = P.picture(t)
            back, report = P.read_picture(t, pic)
            check(f"{game} {t}: a saved palette picture comes back exactly", [tuple(c) for c in back] == got
                  and report["changed"] == 0 and report["rounded"] == 0, report)
            img = Image.open(io.BytesIO(pic))
            big = img.resize((img.width * 2, img.height * 2), Image.NEAREST)
            small = img.resize((16, img.height // palettes.CELL), Image.NEAREST)
            for name, im in (("twice as big", big), ("a pixel a colour", small)):
                buf = io.BytesIO()
                im.save(buf, "PNG")
                check(f"{game} {t}: and drawn {name}", [tuple(c) for c in P.read_picture(t, buf.getvalue())[0]] == got)
            jasc = "JASC-PAL\n0100\n%d\n" % len(got) + "".join("%d %d %d\n" % (c[0] + 1, c[1], c[2]) for c in got)
            back, report = P.read_picture(t, jasc.encode())
            check(f"{game} {t}: a JASC-PAL file is read, colours rounded", [tuple(c) for c in back] == got
                  and report["rounded"] > 0, report)
            refused(f"{game} {t}: a picture of the wrong shape is refused",
                    lambda: P.read_picture(t, _png(Image.new("RGB", (15, 3)))))
            refused(f"{game} {t}: too few colours are refused", lambda: P.set_colours(t, new[:-1]))

            # Undo: the transaction puts the file back.
            with fsio.transaction(tmp):
                P.set_colours(t, [list(c) for c in cols])
            check(f"{game} {t}: writing the old colours back restores the file", open(path, "rb").read() == before
                  or [tuple(c) for c in P.colours(t)] == cols)
            if t == "sprites":
                with fsio.transaction(tmp):
                    P.set_colours(t, new)
                sp = sprites.Sprites(tmp)
                check(f"{game}: the sprites page reads the new colours", [tuple(c) for c in sp.palette()] == want)
                sid = sp.summary()[0]["id"]
                frame = Image.open(io.BytesIO(sp.sheet_png(sid))).convert("RGBA")
                strip = Image.open(sprites.strip_path(tmp, sp.info(sid)["strip"]))
                idx = list(strip.getdata())
                shown = list(frame.getdata())
                ok = all(shown[i][:3] == want[v] for i, v in enumerate(idx) if v)
                check(f"{game}: a sprite is drawn in the new colours", ok)
                check(f"{game}: the strips themselves are left alone", open(sprites.strip_path(tmp, sp.info(sid)["strip"]), "rb").read()
                      == open(sprites.strip_path(source, sp.info(sid)["strip"]), "rb").read())
                with fsio.transaction(tmp):
                    P.set_colours(t, [list(c) for c in cols])

        # Only the colours that change are put to ones the game can show: the others stay exactly.
        t = f"place:{place}"
        pal_path = P.file(t)
        cols = [tuple(c) for c in P.colours(t)]
        odd = list(cols)
        odd[5] = (3, 5, 7)
        palfile.write_colours(pal_path, odd)
        new = [list(c) for c in odd]
        new[1] = [17, 33, 250]
        with fsio.transaction(tmp):
            P.set_colours(t, new)
        got = [tuple(c) for c in P.colours(t)]
        check(f"{game}: colours left alone aren't rounded", got[5] == (3, 5, 7) and got[1] == palettes.snap((17, 33, 250))
              and got[2:5] == odd[2:5], got[:6])
        palfile.write_colours(pal_path, cols)
        check(f"{game}: and the file is as it was once they're put back", [tuple(c) for c in P.colours(t)] == cols)

        # A palette that can't be saved leaves no file; a JASC-PAL line short of a colour is refused.
        out_dir = os.path.join(tmp, "exported")
        refused(f"{game}: exporting a palette that isn't there is refused", lambda: P.export("place:nowhere", out_dir))
        check(f"{game}: and leaves no empty file", not os.path.exists(out_dir) or not os.listdir(out_dir))
        refused(f"{game}: a JASC-PAL file with a short line is refused",
                lambda: P.read_picture(t, b"JASC-PAL\n0100\n%d\n1 2\n" % len(cols) + b"0 0 0\n" * len(cols)))

        # Colour 0: a place's rows 1 up see-through, row 0's the backdrop; the world map's 256 colours have one.
        d = P.describe(t)
        check(f"{game}: a place's rows' first colours are see-through, its first the backdrop",
              d["transparent"] and d["backdrop"])
        for s in sorted(layout.WORLD_SETS or {}):
            d = P.describe(f"world:{s}")
            check(f"{game} world:{s}: only colour 0 is special, the backdrop", not d["transparent"] and d["backdrop"])

        # Which colour each pixel of the panel's preview is: where one is, the preview shows that colour.
        def slots_match(what, target, shown, **kw):
            sl = Image.open(io.BytesIO(P.slots(target, **kw))).convert("RGB")
            pal = [tuple(c) for c in P.colours(target)]
            shown = shown.convert("RGBA")
            if sl.size != shown.size:
                return check(f"{game}: {what}: the colour numbers are the preview's size", False, (sl.size, shown.size))
            pairs = list(zip(sl.getdata(), shown.getdata()))
            numbered = [(n, px) for (n, _g, none), px in pairs if not none]
            check(f"{game}: {what}: each pixel's colour number is the colour it shows", numbered and all(
                px[3] == 255 and px[:3] == pal[n] for n, px in numbered), len(numbered))
            check(f"{game}: {what}: see-through pixels have none",
                  all(none for (_n, _g, none), px in pairs if px[3] == 0))
        slots_match("a place", t, project.render(project.maps[place]))
        sp = sprites.Sprites(tmp)
        sid = sp.summary()[0]["id"]
        slots_match("a sprite", "sprites", Image.open(io.BytesIO(sp.frame_png(sid, 1))), sprite=sid, frame=1)
        image_target = next((x for x in targets if x.startswith("image:")), None)
        if image_target:
            slots_match("a picture", image_target,
                        Image.open(io.BytesIO(images.Images(tmp).png(image_target.split(":", 1)[1]))))
        for s in sorted(layout.WORLD_SETS or {})[:1]:
            refused(f"{game}: the world map has no preview to number", lambda: P.slots(f"world:{s}"))

        if alt:
            d = P.describe(f"place:{alt}")
            sets = d["sets"]
            check(f"{game}: a place that switches colours offers each set ({alt})", len(sets) >= 2
                  and sets[0]["target"] == f"place:{alt}", sets)
            other = sets[1]["target"]
            od = P.describe(other)
            main_file, alt_file = os.path.join(tmp, d["file"]), os.path.join(tmp, od["file"])
            check(f"{game}: its other colours are another file", main_file != alt_file and od["sets"] == sets,
                  (d["file"], od["file"]))
            main_before = open(main_file, "rb").read()
            alt_before = open(alt_file, "rb").read()
            new = [list(c) for c in od["colours"]]
            new[1] = [0, 248, 0] if new[1] != [0, 248, 0] else [248, 0, 0]
            with fsio.transaction(tmp):
                P.set_colours(other, new)
            check(f"{game}: changing the other colours changes that file", open(alt_file, "rb").read() != alt_before
                  and [tuple(c) for c in P.colours(other)][1] == tuple(new[1]))
            check(f"{game}: and leaves the usual colours alone", open(main_file, "rb").read() == main_before)
            row = int(other.split("@")[1])
            view = project.variant(project.maps[alt], row)
            check(f"{game}: the place is drawn with its other colours",
                  project.render(view).tobytes() != project.render(project.maps[alt]).tobytes())
            check(f"{game}: drawing it so leaves the place as it is", project.maps[alt].resources["row"] != row)
            with fsio.transaction(tmp):
                P.set_colours(other, od["colours"])
            refused(f"{game}: a row that isn't the place's is refused", lambda: P.describe(f"place:{alt}@99999"))
            refused(f"{game}: a row that isn't a number is refused", lambda: P.describe(f"place:{alt}@x"))
        else:
            print(f"skip {game}: no place switches to other colours")

        d = P.describe(f"place:{place}")
        check(f"{game}: a place says which rows its blocks use and which the menus own",
              d["used"] and d["ui"] == [14, 15] if len(d["colours"]) > 224 else d["used"] is not None, d)
        # Reset place puts its colours back, where no other place draws with them.
        if not os.path.exists(os.path.join(source, layout.MAP_TABLES[0])):
            print(f"skip {game}: Reset place's colours, checked on alchemy's current layout (map/resources.tsv)")
        elif not d["shared"]:
            def git(*args):
                return subprocess.run(["git", "-C", tmp, *args], capture_output=True, text=True)
            # The copy's .git is a link to the real checkout's: a repository of its own, never that one.
            if os.path.islink(os.path.join(tmp, ".git")):
                os.remove(os.path.join(tmp, ".git"))
            git("init", "-q")
            if os.path.realpath(git("rev-parse", "--absolute-git-dir").stdout.strip()) != os.path.realpath(os.path.join(tmp, ".git")):
                raise SystemExit("the copy's git isn't its own: stopping before anything is committed")
            git("add", "-A")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
            base = git("rev-parse", "HEAD").stdout.strip()
            path = os.path.join(tmp, d["file"])
            before = open(path, "rb").read()
            new = [list(c) for c in d["colours"]]
            new[1] = [0, 248, 0] if new[1] != [0, 248, 0] else [248, 0, 0]
            with fsio.transaction(tmp):
                P.set_colours(f"place:{place}", new)
            try:
                with fsio.transaction(tmp):
                    resetmod.reset_map(project, P.scenes, Names(tmp), project.maps[place], settings={"base_commit": base})
                check(f"{game}: Reset place puts its colours back", open(path, "rb").read() == before)
            except ValueError as e:
                check(f"{game}: Reset place puts its colours back", False, e)
            # A place's other colours go back too, where no other place draws with them;
            # changed ones other places share stay, and Reset says so.
            if alt:
                other = P.describe(f"place:{alt}")["sets"][1]["target"]
                od = P.describe(other)
                alt_path = os.path.join(tmp, od["file"])
                alt_before = open(alt_path, "rb").read()
                new = [list(c) for c in od["colours"]]
                new[1] = [0, 248, 0] if new[1] != [0, 248, 0] else [248, 0, 0]
                with fsio.transaction(tmp):
                    P.set_colours(other, new)
                with fsio.transaction(tmp):
                    r = resetmod.reset_map(project, P.scenes, Names(tmp), project.maps[alt], settings={"base_commit": base})
                if od["shared"]:
                    check(f"{game}: Reset place leaves another set of colours other places share, and says so",
                          open(alt_path, "rb").read() != alt_before and r["shared_palettes"] >= 1, r)
                    with fsio.transaction(tmp):
                        P.set_colours(other, od["colours"])
                else:
                    check(f"{game}: Reset place puts its other colours back", open(alt_path, "rb").read() == alt_before
                          and not r["shared_palettes"], r)
            shutil.rmtree(os.path.join(tmp, ".git"), ignore_errors=True)
        else:
            check(f"{game}: a place with colours of its own to reset", False, place)
        refused(f"{game}: a place that doesn't exist is refused", lambda: P.describe("place:nowhere"))
        refused(f"{game}: a picture outside graphics is refused", lambda: P.describe("image:../Makefile"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# An older palette picture (before alchemy d35f847ff4) whose cells share palette
# entries: changing one cell's colour changes no other.
tmp = tempfile.mkdtemp(prefix="gsmap-palfile-")
try:
    path = os.path.join(tmp, "old.png")
    img = Image.new("P", (16, 2))
    img.putpalette([0, 0, 0, 8, 8, 8, 16, 16, 16] + [0, 0, 0] * 253)
    for n in range(32):
        img.putpixel((n % 16, n // 16), 1 if n in (3, 7, 20) else 2 if n == 5 else 0)
    img.save(path)
    want = palfile.colours(path)
    want[7] = (248, 0, 0)       # shares entry 1 with cells 3 and 20
    want[0] = (40, 40, 40)      # entry 0, shared by most cells
    want[5] = (16, 16, 24)      # entry 2, its own
    palfile.write_colours(path, want)
    check("a picture whose cells share an entry: only the changed cells change", palfile.colours(path) == want,
          palfile.colours(path))
    data = open(path, "rb").read()
    palfile.write_colours(path, palfile.colours(path))
    check("and writing it back unchanged keeps the file", open(path, "rb").read() == data)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

check("the real source is untouched", same_source())
print("all ok" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
