"""Tile animations (gsmap/tileanim.py): every place's table reads and writes
back byte for byte, changed frames are written as the build takes them, the
build's limits are refused before anything is written, and previews draw.

python3 tests/tileanim.py [alchemy checkout]   (default ~/gs_project/alchemy-test)
Writes only into a copy; the checkout is left as it was.
"""

import copy
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image  # noqa: E402

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, layout  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.tileanim import TileAnimations  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-test")
same_source = untouched(source)
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else f"  ({info})"))
    if not ok:
        failed += 1


def refused(what, fn):
    try:
        fn()
    except ValueError:
        check(what, True)
    else:
        check(what, False, "accepted")


for game in layout.games(source):
    layout.select(game)
    real = Project(source)
    T = TileAnimations(real)
    tables = {}
    for m in real.maps.values():
        p = T.path(m)
        if p and p not in tables:
            tables[p] = m
    if not tables:
        print(f"skip {game}: no animation tables in this layout")
        continue
    editable = [m for m in tables.values() if T.read(m)["editable"]]
    if not editable:
        print(f"skip {game}: this checkout keeps animations in a form the editor doesn't change")
        continue

    # Every table, read and made again, is the same bytes.
    differ = []
    for path, m in tables.items():
        d = T.read(m)
        if not d["editable"]:
            continue
        lines, nl, end = T._lines(path)
        text = nl.join([lines[0]] + ["\t".join(r) for r in T.check(d["animations"])]) + (nl if end else "")
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() != text:
                differ.append(os.path.relpath(path, source))
    check(f"{game}: every animation table reads and writes back the same ({len(editable)})", not differ, differ[:3])

    # The place to change: its own table, the most animations; and one with a paused list.
    place = max((m for m in editable if not T.shared(m)), key=lambda m: len(T.read(m)["animations"]))
    folder = os.path.relpath(os.path.dirname(T.path(place)), source)
    waiting = next((m for m in editable if not T.shared(m) and m is not place
                    and os.path.exists(T._paused_path(T.path(m)))
                    and any(a["paused"] and a["rows"] is None for a in T.read(m)["animations"])
                    and sum(a["rows"] is None for a in T.read(m)["animations"]) > 1), None)
    folders = [folder] + ([os.path.relpath(os.path.dirname(T.path(waiting)), source)] if waiting else [])
    tmp = tempfile.mkdtemp(prefix="gsmap-tileanim-")
    try:
        mirror(source, tmp, sorted(set(folders)))
        project = Project(tmp)
        A = TileAnimations(project)
        info = project.maps[place.number]
        path = A.path(info)
        before = open(path, "rb").read()
        d = A.read(info)
        anims = d["animations"]
        first = next(i for i, a in enumerate(anims) if a["rows"] is None)
        check(f"{game}: an animation reads as frames ({place.number})", anims[first]["frames"]
              and all(f["copies"] for f in anims[first]["frames"]))

        # Preview: a GIF of the blocks it moves, a picture a frame that waits.
        def ms(frames):
            return sum(min(10000, max(20, round(f["ticks"] * 1000 / 60))) for f in frames)

        def played(gif):
            """(the GIF's whole length, its loop count or None: plays once)."""
            im = Image.open(io.BytesIO(gif))
            total = 0
            for k in range(getattr(im, "n_frames", 1)):
                im.seek(k)
                total += im.info.get("duration", 0)
            return total, im.info.get("loop")

        def plays_like(what, anim):
            gif = A.preview_gif(info, anim)
            if not gif:
                return check(what, False, "no preview")
            total, loops = played(gif)
            fr, loop = anim["frames"], anim["loop"]
            # Two frames alike in a row are one longer frame in a GIF: the whole length counts.
            if loop is None:
                check(what, loops is None and abs(total - ms(fr)) <= 10 * len(fr), (total, ms(fr), loops))
            elif loop == 0:
                check(what, loops == 0 and abs(total - ms(fr)) <= 10 * len(fr), (total, ms(fr), loops))
            else:  # the opening once, then the rest repeated some whole number of times
                intro, body = ms(fr[:loop]), ms(fr[loop:])
                times = round((total - intro) / body)
                check(what, loops == 0 and times >= 1 and abs(total - intro - times * body) <= 10 * len(fr) * times,
                      (total, intro, body, loops))

        plays_like(f"{game}: the preview moves at the game's speed", anims[first])
        plays_like(f"{game}: a preview of one that stops plays once", dict(anims[first], loop=None))
        if len(anims[first]["frames"]) > 1:
            plays_like(f"{game}: a preview of one starting over from frame 2 shows the opening once",
                       dict(anims[first], loop=1))
        huge = copy.deepcopy(anims[first])
        huge["frames"][0]["copies"][0][1] = 3000000
        refused(f"{game}: a preview of an animation the build refuses is refused",
                lambda: A.preview_gif(info, huge))
        png = A.copy_png(info, *anims[first]["frames"][0]["copies"][0])
        check(f"{game}: a copy's tiles are drawn", Image.open(io.BytesIO(png)).size[1] == 8)

        # Change it: slower, a frame copied, playing once; written as the build takes it.
        new = copy.deepcopy(anims)
        a = new[first]
        for f in a["frames"]:
            f["ticks"] = f["ticks"] + 2 if f["ticks"] else 0
        a["frames"].insert(1, copy.deepcopy(a["frames"][0]))
        a["loop"] = None
        with fsio.transaction(tmp):
            r = A.write(info, new)
        check(f"{game}: changed animations are written", r["changed"] and open(path, "rb").read() != before)
        back = A.read(info)["animations"]
        check(f"{game}: and read back as they were saved", back == new, (back[first], new[first]))
        rows = [line.split("\t") for line in open(path, encoding="utf-8").read().splitlines()[1:]]
        mine = [r for r in rows if r[0] == str(a["id"])]
        check(f"{game}: an animation that plays once ends with stop", mine[-1][1:] == ["stop"], mine[-1])
        check(f"{game}: a frame's wait is on its last copy only",
              all(r[5] == "0" for r in mine[:len(a["frames"][0]["copies"]) - 1]))
        others = [r for r in rows if r[0] != str(a["id"])]
        orig = [line.split("\t") for line in before.decode().splitlines()[1:] if line.split("\t")[0] != str(a["id"])]
        check(f"{game}: the other animations are left as they were", others == orig)

        # Writing what it read changes nothing; a second animation, a copy, gets its own number.
        with fsio.transaction(tmp):
            check(f"{game}: writing what was read changes nothing", not A.write(info, back)["changed"])
        if len(new) < 16:
            used = {x["id"] for x in new}
            extra = copy.deepcopy(new) + [dict(copy.deepcopy(a), id=min(set(range(16)) - used))]
            with fsio.transaction(tmp):
                A.write(info, extra)
            check(f"{game}: a new animation is added", len(A.read(info)["animations"]) == len(new) + 1)

        # The build's limits, refused before anything is written.
        now = open(path, "rb").read()
        def bad(change):
            b = copy.deepcopy(new)
            change(b[first])
            return lambda: A.write(info, b)
        refused(f"{game}: an animation numbered past 15 is refused", bad(lambda x: x.update(id=16)))
        refused(f"{game}: two animations with one number are refused",
                lambda: A.write(info, copy.deepcopy(new) + [copy.deepcopy(new[first])]))
        refused(f"{game}: an animation with no frames is refused", bad(lambda x: x.update(frames=[])))
        refused(f"{game}: starting over from a frame it lacks is refused", bad(lambda x: x.update(loop=99)))
        refused(f"{game}: a frame copying no tiles is refused", bad(lambda x: x["frames"][0].update(copies=[])))
        refused(f"{game}: a wait the game can't count is refused", bad(lambda x: x["frames"][0].update(ticks=70000)))
        refused(f"{game}: a tile past the game's is refused", bad(lambda x: x["frames"][0]["copies"][0].__setitem__(0, 0xFD00)))
        refused(f"{game}: copying past char block 3 is refused", bad(lambda x: x["frames"][0]["copies"][0].__setitem__(2, 1535)))
        one = {"copies": [copy.deepcopy(new[first]["frames"][0]["copies"][0])], "ticks": 1}
        refused(f"{game}: starting over from past the jump's reach is refused",
                bad(lambda x: x.update(frames=[copy.deepcopy(one) for _ in range(130)], loop=128)))
        refused(f"{game}: a frame that doesn't wait is refused", bad(lambda x: x["frames"][0].update(ticks=0)))
        refused(f"{game}: an animation numbered true is refused", bad(lambda x: x.update(id=True)))
        refused(f"{game}: a tile count of true is refused",
                bad(lambda x: x["frames"][0]["copies"][0].__setitem__(1, True)))
        kept = {"id": 15, "paused": False, "frames": [], "loop": None, "rows": [["15", "stop"]]}
        ok_kept = [a for a in new if a["id"] != 15] + [kept]
        try:
            A.check(ok_kept)
            check(f"{game}: an animation kept as its rows is taken", True)
        except ValueError as e:
            check(f"{game}: an animation kept as its rows is taken", False, e)
        refused(f"{game}: rows kept with a tab in a cell are refused",
                lambda: A.write(info, ok_kept[:-1] + [dict(kept, rows=[["15", "stop\t"]])]))
        refused(f"{game}: rows kept numbered as another animation are refused",
                lambda: A.write(info, ok_kept + [dict(kept, rows=[[str(new[first]["id"]), "stop"]])]))
        long_one = dict(copy.deepcopy(new[first]), frames=[copy.deepcopy(one) for _ in range(200)], loop=None)
        try:
            A.check([long_one])
            check(f"{game}: 200 frames that stop are taken", True)
        except ValueError as e:
            check(f"{game}: 200 frames that stop are taken", False, e)
        refused(f"{game}: something that isn't animations is refused", lambda: A.write(info, {"a": 1}))
        check(f"{game}: nothing is written when refused", open(path, "rb").read() == now)

        # Undo: the transaction puts it back.
        with fsio.transaction(tmp):
            A.write(info, anims)
        check(f"{game}: writing the old animations back restores the file", open(path, "rb").read() == before)

        # An animation's rows in two places: kept as they are, all of them, and saved back the same.
        lines = before.decode("utf-8").split("\n")
        moved = next(i for i, line in enumerate(lines[1:-2], 1)
                     if line.split("\t")[0] != lines[i + 1].split("\t")[0])
        split = lines[:moved] + lines[moved + 1:-1] + [lines[moved]] + lines[-1:]  # its last row, at the end
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(split))
        two = A.read(info)["animations"]
        name = lines[moved].split("\t")[0]
        mine = [a for a in two if a["rows"] and a["rows"][0][0] == name]
        check(f"{game}: an animation in two places is kept as its rows", len(mine) == 2 and mine[1].get("part"),
              [a["id"] for a in two])
        try:
            with fsio.transaction(tmp):
                check(f"{game}: and saves back unchanged", not A.write(info, two)["changed"])
        except ValueError as e:
            check(f"{game}: and saves back unchanged", False, e)
        with open(path, "wb") as f:
            f.write(before)

        # The paused list: an animation that's gone is taken off it, the rest kept as written.
        if waiting:
            winfo = project.maps[waiting.number]
            wpath = A._paused_path(A.path(winfo))
            wbefore, tbefore = open(wpath, "rb").read(), open(A.path(winfo), "rb").read()
            wanims = A.read(winfo)["animations"]
            gone = next(a for a in wanims if a["paused"] and a["rows"] is None)
            left = [a for a in wanims if a is not gone]
            if any(a["rows"] is None for a in left):
                with fsio.transaction(tmp):
                    A.write(winfo, left)
                lines = wbefore.decode("utf-8").split("\n")
                want = "\n".join(line for line in lines if line.strip() != str(gone["id"]))
                check(f"{game}: a removed animation is taken off the paused list",
                      open(wpath, encoding="utf-8", newline="").read() == want)
                # Its number used again: a new animation doesn't wait for the story.
                again = left + [dict(copy.deepcopy(next(a for a in left if a["rows"] is None)), id=gone["id"],
                                     paused=False)]
                with fsio.transaction(tmp):
                    A.write(winfo, again)
                got = A.read(winfo)["animations"]
                check(f"{game}: a new animation with a removed one's number doesn't wait",
                      not next(a for a in got if a["id"] == gone["id"])["paused"])
                with fsio.transaction(tmp):
                    A.write(winfo, wanims)
                check(f"{game}: writing them all back restores the table; the paused list isn't added to",
                      open(A.path(winfo), "rb").read() == tbefore
                      and open(wpath, encoding="utf-8", newline="").read() == want)
                with open(wpath, "wb") as f:
                    f.write(wbefore)
                with fsio.transaction(tmp):
                    check(f"{game}: saving unchanged animations leaves the paused list as it is",
                          not A.write(winfo, wanims)["changed"] and open(wpath, "rb").read() == wbefore)
        else:
            print(f"skip {game}: no place of its own with a paused animation")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


check("the real source is untouched", same_source())
print("all ok" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
