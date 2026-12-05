"""Places made bigger and areas moved, on a copy of each game's places: the
place looks as it did with the new squares added, its frame files say the new
size, what counts from its corner follows, and what the editor can't do yet is
refused, changing nothing.

Run: python3 tests/reshape.py ALCHEMY_ROOT
"""

import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from PIL import ImageChops  # noqa: E402

from gsmap import fsio, layout, reshape  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402
from copies import mirror  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def same(a, b):
    return ImageChops.difference(a.convert("RGBA"), b.convert("RGBA")).getbbox() is None


def snapshot(folder):
    out = {}
    for f in sorted(os.listdir(folder)):
        p = os.path.join(folder, f)
        if os.path.isfile(p):
            with open(p, "rb") as fh:
                out[f] = fh.read()
    return out


for game in layout.games(source):
    layout.select(game)
    real = Project(source)
    sc0 = Scenes(source)
    # A place that can grow at the bottom and right (no layer has to move), and
    # one whose layers sit side by side with code copying cells (refused).
    picks = []
    for info in real.maps.values():
        if not info.tables_layout() or not info.resources or not sc0.for_rows(info.gmaps_rows()):
            continue
        try:
            plan = reshape.plan_resize(real, sc0, info, 0, 0, 1, 1)
        except ValueError:
            continue
        if not any(g["moves"] for g in plan["windows"]) and info.size[0] >= 10 and info.size[1] >= 10:
            picks.append(info)
        if len(picks) >= 1:
            break
    if not picks:
        check(f"{game}: some place can grow", False)
        continue
    info = picks[0]
    rel = os.path.relpath(info.folder, source)
    src = os.path.join(layout.SRC, "")
    keep = [rel, os.path.relpath(os.path.join(real.tbs, "system"), source), os.path.relpath(os.path.join(real.tbs, "mod"), source),
            os.path.relpath(os.path.join(os.path.dirname(real.tbs), "ld_script.ld"), source)]
    keep = [k for k in keep if os.path.exists(os.path.join(source, k))]
    tmp = tempfile.mkdtemp(prefix="gsmap-reshape-")
    try:
        mirror(source, tmp, keep)
        os.makedirs(os.path.join(tmp, os.path.relpath(os.path.join(real.tbs, "mod"), source)), exist_ok=True)
        with fsio.transaction(tmp):
            pass
        p = Project(tmp)
        sc = Scenes(tmp)
        m = p.maps[info.number]
        before = p.render(m)
        w, h = m.size
        with fsio.transaction(tmp):
            plan = reshape.resize(p, sc, m, 0, 0, 3, 2)
        p2 = Project(tmp)
        m2 = p2.maps[m.number]
        check(f"{game}: {m.number} is {w + 3}×{h + 2} after growing 3 right and 2 down", tuple(m2.size) == (w + 3, h + 2),
              m2.size)
        after = p2.render(m2)
        check(f"{game}: and looks as it did where it was", same(after.crop((0, 0, w * 16, h * 16)), before))
        check(f"{game}: the place in memory knows its new size", tuple(m.size) == (w + 3, h + 2), m.size)

        # Refused: too big, smaller, nothing; the files stay as they were.
        was = snapshot(m.folder)
        for sides, why in (((0, 0, 200, 0), "too wide"), ((0, 0, -1, 0), "smaller"), ((0, 0, 0, 0), "no change")):
            try:
                with fsio.transaction(tmp):
                    reshape.resize(p2, sc, m2, *sides)
                check(f"{game}: {why} is refused", False, "accepted")
            except ValueError:
                check(f"{game}: {why} is refused", snapshot(m.folder) == was)

        # An area moved: its cells land where it was dragged, the old spot is empty.
        p3 = Project(tmp)
        m3 = p3.maps[m.number]
        look = p3.render(m3)
        with fsio.transaction(tmp):
            got = reshape.move_area(p3, sc, m3, 1, 1, 4, 3, w + 3 - 6, h + 2 - 5, carry=True)
        p4 = Project(tmp)
        moved = p4.render(p4.maps[m.number])
        nx, ny = 1 + (w + 3 - 6), 1 + (h + 2 - 5)
        check(f"{game}: a moved area shows at its new spot",
              same(moved.crop((nx * 16, ny * 16, (nx + 4) * 16, (ny + 3) * 16)),
                   look.crop((16, 16, 5 * 16, 4 * 16))), got)
        try:
            with fsio.transaction(tmp):
                reshape.move_area(p4, sc, p4.maps[m.number], 0, 0, 3, 3, -1, 0)
            check(f"{game}: an area can't be moved out of the place", False, "accepted")
        except ValueError:
            check(f"{game}: an area can't be moved out of the place", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # Vale (The Broken Seal): its layers sit side by side and its code copies
    # cells in the second, so it can't grow wider yet; it can grow down.
    if game == "tbs" and "Vale" in real.maps:
        try:
            reshape.plan_resize(real, sc0, real.maps["Vale"], 0, 0, 2, 0)
            check("tbs: Vale can't grow wider while its code copies cells in the way", False, "accepted")
        except ValueError:
            check("tbs: Vale can't grow wider while its code copies cells in the way", True)
        plan = reshape.plan_resize(real, sc0, real.maps["Vale"], 0, 0, 0, 10)
        check("tbs: Vale can grow 10 down", plan["size"] == [30, 104], plan["size"])
        code = reshape.code_positions(real, sc0, real.maps["Vale"])
        check("tbs: Vale's scene code positions are found", len(code) > 100 and all(c["call"] != "ACTOR_PLACEMENT" for c in code),
              len(code))

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
