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
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image  # noqa: E402

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, layout  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.tileanim import SHEET_D, TILES, TileAnimations  # noqa: E402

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


def real_folder(path, tmp):
    """Whether writing `path` writes into the copy: no link on its way."""
    return os.path.realpath(path).startswith(os.path.realpath(tmp) + os.sep) and not os.path.islink(path)


def builds(game, tmp, table, what):
    """The checkout's ags-graphics takes the table, and ags-maps then writes
    the place's header pointing at it, which assembles with the build's
    flags; all in the copy."""
    tools = os.path.join(source, "tools", "out")
    if not os.path.exists(os.path.join(tools, "ags-graphics")):
        return print(f"skip {game}: the checkout's tools aren't built")
    packed = table[:-len(".tsv")] + ".script.lz"
    check(f"{game}: {what}: the build's packer is to write into the copy", real_folder(os.path.dirname(packed), tmp))
    r = subprocess.run([os.path.join(tools, "ags-graphics"), table, packed], capture_output=True, text=True)
    check(f"{game}: {what}: the build's packer takes the new table", r.returncode == 0 and os.path.getsize(packed) > 0,
          r.stderr[-300:])
    maps_s = os.path.join(tmp, "maps.check.s")
    r = subprocess.run([os.path.join(tools, "ags-maps"), layout.MAPS, maps_s], cwd=tmp, capture_output=True, text=True)
    rel = os.path.relpath(packed, tmp)
    check(f"{game}: {what}: the place's header points at it",
          r.returncode == 0 and f'.incbin "{rel}"' in open(maps_s, encoding="utf-8").read(), r.stderr[-300:])
    asm = shutil.which("arm-none-eabi-as")
    if not asm:
        return print(f"skip {game}: no GBA assembler to check the maps assemble")
    r = subprocess.run([asm, "--defsym", f"{layout.EDITION_DEFINE}=1", "-I" + os.path.join("out", layout.EDITION),
                        "-mcpu=arm7tdmi", "-mthumb-interwork", "-o", os.path.join(tmp, "maps.check.o"), maps_s],
                       cwd=tmp, capture_output=True, text=True)
    check(f"{game}: {what}: and the maps assemble with the build's flags", r.returncode == 0, r.stderr[-300:])


def new_tables(game, real, T, donor):
    """A place without animations gets a table of its own (a copy of
    `donor`'s, or one started afresh), and a place drawn with another's gets
    its own copy; Undo takes it all back."""
    first = next(iter(real.maps))
    bare = next((m for m in real.maps.values() if m.number != first and T.path(m) is None
                 and T.read(m).get("start", "") is None), None)
    if bare is None:
        return print(f"skip {game}: no place without animations to give some")
    check(f"{game}: the place the title screen loads isn't given animations",
          T.read(real.maps[first]).get("start") is not None or T.path(real.maps[first]) is not None)
    borrower = next((m for m in real.maps.values() if m.number != bare.number and T.read(m).get("own")
                     and T.read(m)["animations"]), None)
    folders = [os.path.relpath(bare.folder, source)] + ([os.path.relpath(borrower.folder, source)] if borrower else [])
    tmp = tempfile.mkdtemp(prefix="gsmap-tileanim-new-")
    try:
        mirror(source, tmp, sorted(set(folders)))
        history = os.path.join(tmp, "history")
        project = Project(tmp)
        A = TileAnimations(project)
        info = project.maps[bare.number]
        contents = os.path.join(info.folder, "contents.tsv")
        before = open(contents, "rb").read()
        d = A.read(info)
        check(f"{game}: a place without animations can start some, or copy another's ({bare.number})",
              d["start"] is None and donor.number in d["sources"] and not d["editable"])
        want = A.read(project.maps[donor.number])["animations"]
        made = {}

        def save(anims, **kw):
            with fsio.transaction(tmp, history, "tile animations", info.number):
                return A.write(info, anims, **kw)
        refused(f"{game}: starting with no animation at all is refused", lambda: save([]))
        refused(f"{game}: starting with one the build refuses is refused",
                lambda: save([{"id": 16, "frames": [{"copies": [[0, 1, 0]], "ticks": 30}], "loop": 0, "rows": None}]))
        check(f"{game}: nothing is written when refused", open(contents, "rb").read() == before
              and A.path(info) is None)
        # Where it writes: into the copy, never through a link into the checkout.
        check(f"{game}: the new table's folder is the copy's own", real_folder(info.folder, tmp)
              and real_folder(contents, tmp))
        r = save(copy.deepcopy(want))
        path = A.path(info)
        made["table"] = path
        check(f"{game}: copying another place's animations makes a table of its own",
              r.get("created") and path and os.path.dirname(path) == info.folder and os.path.exists(path), r)
        row = [line.split("\t") for line in open(contents, encoding="utf-8").read().splitlines()
               if line.startswith("animation\t")]
        check(f"{game}: contents.tsv points at it", len(row) == 1 and "/" not in row[0][1]
              and row[0][1].split(".")[0] == os.path.basename(path)[:-len(".tsv")], row)
        back = A.read(info)
        check(f"{game}: and it reads back as copied", back["editable"] and back["animations"] == want,
              (back["animations"][:1], want[:1]))
        check(f"{game}: the place is drawn with it", path in project.render_inputs(info))
        again = Project(tmp)
        check(f"{game}: read afresh, the place has it", TileAnimations(again).path(again.maps[bare.number]) == path)
        builds(game, tmp, path, "a copied table")

        # Undo takes the table, its paused list and the contents row back.
        fsio.undo_last(history, tmp)
        check(f"{game}: Undo removes the new table and puts contents.tsv back",
              not os.path.exists(path) and not os.path.exists(A._paused_path(path))
              and open(contents, "rb").read() == before)
        project.reload()
        info = project.maps[bare.number]
        check(f"{game}: and the place has no animations again", A.path(info) is None
              and A.read(info).get("start") is None)

        # Started afresh: one animation, one frame, its tiles to be picked.
        fresh = [{"id": 0, "paused": False, "frames": [{"copies": [[0, 1, 0]], "ticks": 30}], "loop": 0, "rows": None}]
        save(copy.deepcopy(fresh))
        path = A.path(info)
        check(f"{game}: a first animation started afresh is saved",
              path and A.read(info)["animations"] == fresh and not os.path.exists(A._paused_path(path)))
        builds(game, tmp, path, "a table started afresh")
        fsio.undo_last(history, tmp)
        check(f"{game}: and undone", not os.path.exists(path) and open(contents, "rb").read() == before)

        # A place drawn with another place's table gets its own copy; the other's is left as it is.
        if borrower:
            project.reload()
            binfo = project.maps[borrower.number]
            shared_path = A.path(binfo)
            shared_bytes = open(shared_path, "rb").read()
            paused_path = A._paused_path(shared_path)
            paused_before = open(paused_path, "rb").read() if os.path.exists(paused_path) else None
            bcontents = os.path.join(binfo.folder, "contents.tsv")
            bbefore = open(bcontents, "rb").read()
            others = A.shared(binfo)
            anims = A.read(binfo)["animations"]
            # (The shared table is in a linked folder: only the place's own folder is written.)
            with fsio.transaction(tmp, history, "tile animations", binfo.number):
                r = A.write(binfo, anims, own=True)
            own = A.path(binfo)
            check(f"{game}: a place drawn with another's table gets its own ({borrower.number})",
                  r.get("created") and own != shared_path and os.path.dirname(own) == binfo.folder)
            check(f"{game}: its copy is the same bytes", open(own, "rb").read() == shared_bytes)
            check(f"{game}: the waits for the story are copied too",
                  (paused_before is None) == (not os.path.exists(A._paused_path(own))))
            check(f"{game}: the table it shared is left as it was", open(shared_path, "rb").read() == shared_bytes
                  and all(project.maps[n].sources.get("ANIMATION") == shared_path for n in others))
            check(f"{game}: and the other places still share it", not A.read(binfo)["shared"]
                  and len(A.shared(project.maps[others[0]])) == len(others) - 1 if others else True)
            builds(game, tmp, own, "an own copy")
            fsio.undo_last(history, tmp)
            check(f"{game}: Undo puts it back to sharing", not os.path.exists(own)
                  and open(bcontents, "rb").read() == bbefore)
        else:
            print(f"skip {game}: no place drawn with another place's table")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def adapting(game, real, T, donor):
    """Copying another place's animations matches each copy's tiles by their
    pixels (TileAnimations.adapt): a place drawn with the same sheets keeps
    every number; one whose tiles stand elsewhere gets them renumbered; a copy
    the place has no tiles like is left as it is and named to pick again."""
    anims = T.read(donor)["animations"]
    sharer = next((m for m in real.maps.values() if m.number != donor.number
                   and T.path(m) == T.path(donor) and m.resources == donor.resources), None)
    if sharer is not None:
        r = T.adapt(donor, real.maps[sharer.number], anims)
        check(f"{game}: copied to a place with the same tiles, every copy keeps its numbers ({sharer.number})",
              r["animations"] == anims and not r["matched"] and not r["unmatched"] and not r["missing"], r)
    first = next(iter(real.maps))

    def own_sheets(m):
        """The one folder all of m's sheets are in, or None."""
        own, _, d = T._tiles(m)
        dirs = {os.path.dirname(os.path.abspath(p)) for p in own + [d] if p}
        return dirs.pop() if len(dirs) == 1 and all(own + [d]) else None
    bare = next((m for m in real.maps.values() if m.number not in (first, donor.number) and own_sheets(m)
                 and own_sheets(m) != own_sheets(donor)), None)
    if bare is None:
        return print(f"skip {game}: no other place with sheets of its own to copy animations to")
    tmp = tempfile.mkdtemp(prefix="gsmap-tileanim-adapt-")
    try:
        mirror(source, tmp, [os.path.relpath(own_sheets(bare), source)])
        project = Project(tmp)
        A = TileAnimations(project)
        info, dinfo = project.maps[bare.number], project.maps[donor.number]
        src_at = A._tile_set(dinfo)[0]
        at, shown, _, _ = A._tile_set(info)
        own, _, sheet_d = A._tiles(info)
        if not all(p and real_folder(p, tmp) for p in own + [sheet_d]):
            return print(f"skip {game}: {bare.number} draws with another place's sheets")
        # The donor's first copy, planted in the bare place's own sheets at other numbers.
        a0 = next(i for i, a in enumerate(anims) if a["frames"])
        v, n, dest = anims[a0]["frames"][0]["copies"][0]
        pics, under = [src_at(v + k) for k in range(n)], [src_at(dest + k) for k in range(n)]
        spot = next(s for s in sorted(shown) if s != dest and s + n <= TILES and (512 + s) // 512 == (512 + s + n - 1) // 512)
        d_tiles = len(A._raw_tiles(sheet_d))
        pic_at = SHEET_D + d_tiles - n  # the last tiles of its sheet D

        def plant(path, index, tile):
            img = Image.open(path)
            img.load()
            x, y = (index % 32) * 8, (index // 32) * 8
            for k, b in enumerate(tile):
                img.putpixel((x + k % 8, y + k // 8), b)
            img.save(path)
        for k in range(n):
            b, t = divmod(512 + spot + k, 512)
            plant(own[b - 1], t, under[k])
            plant(sheet_d, pic_at - SHEET_D + k, pics[k])
        project = Project(tmp)
        A = TileAnimations(project)
        info = project.maps[bare.number]
        r = A.adapt(project.maps[donor.number], info, anims)
        got = r["animations"][a0]["frames"][0]["copies"][0]
        at = A._tile_set(info)[0]
        check(f"{game}: copied to a place whose tiles stand elsewhere, the copy draws where its tiles are ({spot})",
              got[2] == spot and got[1] == n, (got, spot))
        check(f"{game}: and takes pictures that look the same",
              [at(got[0] + k) for k in range(n)] == pics, got)
        check(f"{game}: copies the place has no tiles like are left as they are and named",
              r["unmatched"] == len(r["missing"]) and all(
                  r["animations"][i]["frames"][j]["copies"][k] == anims[i]["frames"][j]["copies"][k]
                  for i, j, k in r["missing"]) and [a0, 0, 0] not in r["missing"], r["missing"][:5])
        # An animation the panel keeps as its rows (it can't show it as frames):
        # its picture rows are renumbered just as the frames' copies are.
        raw = dict(anims[a0], frames=[], loop=None, rows=A._rows(anims[a0], 1))
        r2 = A.adapt(project.maps[donor.number], info, [raw])
        pictures = lambda rows: [r[2:5] for r in rows if r[1] == "picture"]  # noqa: E731
        check(f"{game}: kept as rows, its picture rows are renumbered as its frames are",
              pictures(r2["animations"][0]["rows"]) == pictures(A._rows(r["animations"][a0], 1))
              and pictures(r2["animations"][0]["rows"])[0] == [str(got[0]), str(n), str(spot)], r2)
        check(f"{game}: and its unmatched ones are counted",
              r2["unmatched"] == sum(1 for i, _, _ in r["missing"] if i == a0)
              and all(j is None for _, j, _ in r2["missing"]), (r2["unmatched"], r2["missing"][:5]))
        rel = lambda path, root: path and os.path.relpath(path, root)  # noqa: E731
        check(f"{game}: adapting reads, never writes: the place's table is as it was",
              rel(A.path(info), tmp) == rel(T.path(bare), source))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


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

    new_tables(game, real, T, place)
    adapting(game, real, T, place)


check("the real source is untouched", same_source())
print("all ok" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
