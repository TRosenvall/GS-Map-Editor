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
from copies import mirror, untouched  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0
same_source = untouched(source)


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
        if not info.tables_layout() or not info.resources or not sc0.for_rows(info.gmaps_rows()) \
                or info.number == "EmptyMap":
            continue
        try:
            plan = reshape.plan_resize(real, sc0, info, 0, 0, 1, 1)
            if reshape.plan_resize(real, sc0, info, 2, 1, 0, 0)["problems"]:
                continue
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
    # Real copies of everything a resize writes: the place, the scene code,
    # the mod's files and the hook's (system/ or game/ main_routine.c).
    keep = [rel] + [os.path.relpath(os.path.join(real.tbs, d), source) for d in ("system", "game", "scene", "mod")] \
        + [os.path.relpath(os.path.join(os.path.dirname(real.tbs), "ld_script.ld"), source)]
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

        # Bigger on the left and at the top: the place moves on, its people with it.
        before2 = after
        people = reshape._own_tables(p2, sc, m2, "placements")[0]
        xs = [r["x"] for _, _, rows in people for r in rows if r["sprite"] >= 0 and not r.get("flags", 0) & 2]
        with fsio.transaction(tmp):
            reshape.resize(p2, sc, m2, 2, 1, 0, 0)
        p2 = Project(tmp)
        m2 = p2.maps[m.number]
        grown = p2.render(m2)
        W, H = before2.size
        check(f"{game}: grown 2 left and 1 up, it looks as it did, moved on",
              same(grown.crop((32, 16, 32 + W, 16 + H)), before2))
        people = reshape._own_tables(p2, sc, m2, "placements")[0]
        xs2 = [r["x"] for _, _, rows in people for r in rows if r["sprite"] >= 0 and not r.get("flags", 0) & 2]
        check(f"{game}: and its people stand 32 pixels further right", [x + (32 << 16) for x in xs] == xs2,
              (len(xs), len(xs2)))

        # Reset place puts the place's own scene code back with it.
        from gsmap import reset as resetmod
        from gsmap.sceneedit import SceneEditor
        from gsmap.names import Names
        mine = SceneEditor(p2, sc, Names(tmp))._map_scene_ids(m2)
        resetmod._restore_scene_code(p2, sc, mine)
        scene_dir = os.path.join(p2.tbs, "scene")
        differ = [f for f in os.listdir(scene_dir) if f.endswith(".c") and
                  open(os.path.join(scene_dir, f), "rb").read() != open(os.path.join(real.tbs, "scene", f), "rb").read()]
        check(f"{game}: Reset's scene code step puts the place's code back", not differ, differ[:3])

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
        W3, H3 = m3.size
        with fsio.transaction(tmp):
            got = reshape.move_area(p3, sc, m3, 1, 1, 4, 3, W3 - 6, H3 - 5, carry=True)
        p4 = Project(tmp)
        moved = p4.render(p4.maps[m.number])
        nx, ny = 1 + (W3 - 6), 1 + (H3 - 5)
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

    # Vale (The Broken Seal): its layers sit side by side, so growing wider
    # moves the upper two and the code's cell copies into them; growing left
    # moves every position in its code, the pillar puzzle's tests included.
    if game == "tbs" and "Vale" in real.maps:
        vale = real.maps["Vale"]
        plan = reshape.plan_resize(real, sc0, vale, 0, 0, 2, 0)
        check("tbs: Vale grows wider by moving its upper layers aside",
              not plan["problems"] and any(g["moves"] for g in plan["windows"]), plan["problems"][:1])
        plan = reshape.plan_resize(real, sc0, vale, 0, 0, 0, 10)
        check("tbs: Vale can grow 10 down", plan["size"] == [30, 104] and not plan["code"], plan["size"])
        plan = reshape.plan_resize(real, sc0, vale, 4, 0, 0, 0)
        new = {}
        for path, changes in plan["code"].items():
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for s_, e_, t_ in changes:
                new[(os.path.basename(path), text[s_:e_].strip())] = t_.strip()
        check("tbs: Vale grown 4 left moves its code's positions", not plan["problems"] and len(plan["code"]) >= 1
              and sum(len(v) for v in plan["code"].values()) > 100, plan["problems"][:1])
        check("tbs: and its pillar puzzle tests column 26, not 22", new.get(("vale.c", "22")) == "26", new.get(("vale.c", "22")))

check("the real game source is as it was", same_source())
print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
