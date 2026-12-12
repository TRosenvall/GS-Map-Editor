"""Check my mod's newer checks (gsmap/checks.py): a person drawn with a sprite
the game doesn't have, tile animations that copy tiles the place's sheets
don't have or draw where no block shows, and moving colours on a colour row
nothing uses. Each is made in a copy and must be found; the game as it is
must have none of them.

python3 tests/checks.py [alchemy checkout]   (default ~/gs_project/alchemy-test)
Writes only into a copy; the checkout is left as it was.
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, layout  # noqa: E402
from gsmap.checks import Checker  # noqa: E402
from gsmap.cycles import Cycles  # noqa: E402
from gsmap.doors import DoorEditor  # noqa: E402
from gsmap.events import EventEditor  # noqa: E402
from gsmap.modgen import Overrides  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402
from gsmap.sprites import Sprites  # noqa: E402
from gsmap.tileanim import SHEET_D, TileAnimations  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-test")
same_source = untouched(source)
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else f"  ({info})"))
    failed += not ok


def found(fn, *args):
    """The issues one of Checker's checks adds: [(severity, kind, info, message, ...)]."""
    out = []
    fn(*args, lambda *a, **k: out.append(a))
    return out


def own_copy(path, tmp):
    return os.path.realpath(path).startswith(os.path.realpath(tmp) + os.sep)


for game in layout.games(source):
    layout.select(game)
    real = Project(source)
    T = TileAnimations(real)
    # A place with frames of its own to change, and its tile sheets (written below).
    place = next((m for m in real.maps.values() if m.resources and T.read(m)["editable"]
                  and any(a["frames"] for a in T.read(m)["animations"])
                  and os.path.dirname(T.path(m)) == m.folder), None)
    if place is None:
        print(f"skip {game}: no place with animations of its own")
        continue
    # A place drawn with another's table, which can be given its own copy of it.
    sharer = next((m for m in real.maps.values() if m.resources and m.number != place.number and T.path(m)
                   and os.path.dirname(T.path(m)) != m.folder and T.read(m)["editable"]
                   and any(a["frames"] for a in T.read(m)["animations"]) and T.can_have_own(m) is None), None)
    # Saving turns the mod on, which hooks the game's code (modgen.ensure_hook): every
    # file that writes is copied, not linked, or it would write into the checkout.
    # ---- doors that leave by the code of the square stepped on (most of The Lost Age's town houses)
    if game == "tla":
        rn = Names(source)
        de0 = DoorEditor(real, Scenes(source), rn, stock=True)
        for town, codes in (("Daila", range(1, 7)), ("Mikasalla", range(1, 6))):
            m = next((m for m in real.maps.values() if m.resources and any(
                rn.scene_label(sid) == town for sid in de0._map_scene_ids(m))), None)
            if m is None:
                print(f"skip {game}: no {town}")
                continue
            ds = next(ds for sid, ds in de0.list(m).items() if rn.scene_label(sid) == town)
            got = {d["code"]: d for d in ds}
            check(f"{game}: {town}'s house, inn and shop doors are listed, each to its own arrival point",
                  all(c in got and got[c]["scripted"] and got[c]["kind"] == c and got[c]["scene"] is not None
                      for c in codes), sorted(got))
        # ---- Mikasalla's ladders: one script, whose own exit variable is set by the scene it
        # runs in (MainRoutineStateWork.next), reached from each way of stepping onto them
        sc0 = Scenes(source)
        north = next((s for s in sc0.scenes if s["name"] == "MikasallaNorth"), None)
        for scene, codes, kind, entrance, where in (
                ("Mikasalla", (30, 31, 32), 12, 1, "Mikasalla's dug ladder leads down to the tunnels"),
                ("MikasallaNorth", (33, 34), 3, 2, "the hole in Mikasalla's tunnel chamber leads down to the cave")):
            sc = next((s for s in sc0.scenes if s["name"] == scene), None)
            m = de0.scene_map(sc["id"]) if sc else None
            if m is None or north is None:
                print(f"skip {game}: no {scene}")
                continue
            got = {d["code"]: d for d in de0.list(m).get(sc["id"], [])}
            check(f"{game}: {where}, from each way onto it",
                  all(c in got and got[c]["scripted"] and got[c]["kind"] == kind and got[c]["scene"] == north["id"]
                      and got[c]["entrance"] == entrance and not got[c]["fallback"] for c in codes),
                  {c: (got[c]["kind"], got[c]["scene"], got[c]["entrance"]) for c in codes if c in got})
            legend = rn.map_legend([sc], sc0)
            check(f"{game}: and the legend calls those squares a door",
                  all(any(t.startswith("Door to") for t in legend.get(c, [])) for c in codes),
                  {c: legend.get(c) for c in codes})
        # Loho's hatch: each way onto its ladder ends in one that leaves by the square's code.
        loho = next((s for s in sc0.scenes if s["name"] == "Loho"), None)
        m = de0.scene_map(loho["id"]) if loho else None
        if m is not None:
            got = {d["code"]: d for d in de0.list(m).get(loho["id"], [])}
            check(f"{game}: Loho's hatch ladder leads down to its room below",
                  all(c in got and got[c]["scripted"] and got[c]["kind"] == c and got[c]["entrance"] == 6
                      for c in (6, 8, 9)), sorted(got))
        # Osenia Cavern's holes: the script keeps the square's code in a local read through a cast.
        osenia = next((s for s in sc0.scenes if s["name"] == "OseniaCavern"), None)
        m = de0.scene_map(osenia["id"]) if osenia else None
        if m is not None:
            got = {d["code"]: d for d in de0.list(m).get(osenia["id"], [])}
            check(f"{game}: Osenia Cavern's two holes lead down to the tunnel's two ends",
                  all(c in got and got[c]["scripted"] and got[c]["scene"] == osenia["id"]
                      and got[c]["entrance"] == e for c, e in ((2, 4), (3, 5))), sorted(got))

    hooked = [layout.hook_file(source), layout.object_list(source)[0]] + (
        [layout.SPRITE_HOOK[0]] if getattr(layout, "SPRITE_HOOK", None) else []) + [
        os.path.dirname(layout.TEXT_EN)]  # a sign's words go into the game's text
    copied = [layout.MOD, os.path.relpath(place.folder, source)] + hooked + (
        [os.path.relpath(sharer.folder, source)] if sharer else [])
    tmp = tempfile.mkdtemp(prefix="gsmap-checks-")
    try:
        mirror(source, tmp, sorted({c for c in copied if os.path.exists(os.path.join(source, c))}))
        os.makedirs(os.path.join(tmp, layout.MOD), exist_ok=True)
        p, s, n = Project(tmp), Scenes(tmp), Names(tmp)
        C = Checker(p, s, n)
        info = p.maps[place.number]
        mine = [info.folder, os.path.join(tmp, layout.MOD)] + ([p.maps[sharer.number].folder] if sharer else []) + [os.path.join(tmp, r) for r in hooked
                                                                 if os.path.exists(os.path.join(source, r))]
        if not all(own_copy(f, tmp) and not os.path.islink(f) for f in mine):
            sys.exit(f"{game}: a file the test writes is linked to the checkout: stopping before writing it")
        check(f"{game}: every file the test writes is the copy's own", True)

        # ---- people: the game as it is draws everyone with a sprite it has
        doors = DoorEditor(p, s, n)
        check(f"{game}: the game's own people all have their sprites",
              not found(C._people_issues, doors), found(C._people_issues, doors)[:2])
        sid = next((sc["id"] for sc in s.for_rows(info.gmaps_rows())), None)
        ee = EventEditor(p, s, n)
        tables = ee._tables(ee._overlays(info, sid), Overrides(tmp), "placements", need=False,
                            scene_ids={sid}) if sid is not None else []
        if tables:
            symbol = tables[0][1]
            gone = len(Sprites(tmp).rows) + 3
            with fsio.transaction(tmp):
                try:
                    ee.add_person(sid, symbol, gone, 64, 64)
                    added = True
                except ValueError as e:
                    added = False
                    print(f"skip {game}: can't add a person here ({e})")
            if added:
                got = found(C._people_issues, DoorEditor(Project(tmp), Scenes(tmp), n))
                check(f"{game}: someone drawn with sprite {gone}, past the table's end, is found",
                      len(got) == 1 and got[0][0] == "error" and got[0][1] == "person-no-sprite"
                      and str(gone) in got[0][3], got)
                check(f"{game}: and the issue opens the Events tool at their scene and square",
                      got and got[0][7] == "events" and got[0][8] == sid and got[0][6] == [4, 4], got)
        else:
            print(f"skip {game}: {place.number} has no people table to add to")

        # ---- a sign whose square is painted over with a wall
        ev = ee._tables(ee._overlays(info, sid), Overrides(tmp), "events", need=False,
                        scene_ids={sid}) if sid is not None else []
        if ev:
            floor = (DoorEditor(Project(tmp), s, n)._window_cells(info).get(0) or [None])[0]
            if floor is None:
                print(f"skip {game}: {place.number} shows no plain floor")
            else:
                x, z = floor
                with fsio.transaction(tmp):
                    EventEditor(Project(tmp), s, n).add_spot(Project(tmp).maps[place.number], sid, ev[0][1], x, z,
                                                             "search", "A sign.")
                p2 = Project(tmp)
                code = p2.load_grid(p2.maps[place.number], "collision").cells[z][x]
                de2 = DoorEditor(p2, s, n)
                check(f"{game}: the sign's code is one the Walkability tool leaves alone",
                      code in de2.event_codes(p2.maps[place.number]), (code, de2.event_codes(p2.maps[place.number])))
                C4 = Checker(p2, s, n)
                check(f"{game}: a sign on its square isn't named", not found(C4._lost_event_issues, p2.maps[place.number], de2),
                      found(C4._lost_event_issues, p2.maps[place.number], de2))
                with fsio.transaction(tmp):
                    p2.apply_edits(p2.maps[place.number], [{"plane": "collision", "x": x, "y": z, "value": 255}])
                p3 = Project(tmp)
                got = found(Checker(p3, s, n)._lost_event_issues, p3.maps[place.number], DoorEditor(p3, s, n))
                check(f"{game}: painted over with a wall, it's found, in the Events panel at its scene",
                      len(got) == 1 and got[0][1] == "event-no-square" and got[0][7] == "events" and got[0][8] == sid
                      and f"{code:02x}" in got[0][3], got)
        else:
            print(f"skip {game}: {place.number} has no events table")

        # ---- tile animations
        T2 = TileAnimations(p)
        check(f"{game}: the game's own animations here are fine", not C._anim_problems(info), C._anim_problems(info))
        anims = T2.read(info)["animations"]
        first = next(a for a in anims if a["frames"])
        _, _, sheet_d = T2._tiles(info)
        past = SHEET_D + T2.sheet_tiles(sheet_d)  # one past sheet D's last tile
        shown = T2.shown(info)
        unseen = next((d for d in range(1535, -1, -1) if d not in shown), None)
        first["frames"][0]["copies"].append([past, 1, first["frames"][0]["copies"][0][2]])
        if unseen is not None:
            first["frames"][-1]["copies"].append([first["frames"][-1]["copies"][0][0], 1, unseen])
        with fsio.transaction(tmp):
            T2.write(info, anims)
        C = Checker(Project(tmp), s, n)
        info = C.project.maps[place.number]
        probs = [pr[:4] for pr in C._anim_problems(info)]
        check(f"{game}: a copy from past the end of sheet D is found",
              ("anim-no-tiles", first["id"], 0, len(first["frames"][0]["copies"]) - 1) in probs, probs)
        # Through a whole Check, as the panel runs it (the Lost Age's places with treasure took
        # another way through once, and never got here); not hidden as the game's own.
        ran = [i for i in Checker(Project(tmp), s, n).run() if i["map"] == place.number and i["kind"].startswith("anim-")]
        check(f"{game}: a whole Check lists them, as the mod's",
              {i["kind"] for i in ran} == {k for k, *_ in probs} and not any(i["original"] for i in ran), ran)
        if unseen is not None:
            check(f"{game}: a copy the mod made onto a tile no block shows is found",
                  ("anim-unseen", first["id"], len(first["frames"]) - 1, len(first["frames"][-1]["copies"]) - 1)
                  in probs, probs)
        check(f"{game}: the game's own copies aren't named", len(probs) == 1 + (unseen is not None), probs)
        # A game's own copy reading past a sheet the mod made smaller (sheets live
        # outside the place's folder, so the place counts as unchanged): the pass
        # over the unmodified game mustn't have it, or it's hidden as the game's own.
        C._anim_found = {info.number: [("anim-no-tiles", first["id"], 0, 0, True)]}
        C._stock_pass = True
        in_stock = found(C._anim_issues, info)
        C._stock_pass = False
        check(f"{game}: a game copy past a shrunk sheet isn't taken for the game's own",
              not in_stock and len(found(C._anim_issues, info)) == 1, in_stock)
        C._anim_found = {}
        said = found(C._anim_issues, info)
        check(f"{game}: they're said once an animation, with its frames",
              sorted(a[1] for a in said) == sorted({k for k, *_ in probs}) and all("frames" in a[3] for a in said), said)

        # ---- a place given its own copy of the table it shared: nothing it inherits is named
        if sharer:
            sh = C.project.maps[sharer.number]
            with fsio.transaction(tmp):
                T2.write(sh, T2.read(sh)["animations"], own=True)
            C3 = Checker(Project(tmp), s, n)
            sh = C3.project.maps[sharer.number]
            moved = os.path.dirname(T2.path(sh)) == sh.folder
            probs = C3._anim_problems(sh)
            check(f"{game}: {sharer.number} given its own table: the copies it had aren't named as the mod's",
                  moved and not [pr for pr in probs if pr[0] == "anim-unseen"], (moved, probs[:3]))
        else:
            print(f"skip {game}: no place shares another's animations")

        # ---- moving colours on a row none of the place's blocks use
        used = {e >> 12 for es in C.project.load_metatiles(info).rows for e in es}
        idle = next((r for r in range(1, 14) if r not in used), None)
        busy = next((r for r in range(1, 14) if r in used), None)
        cyc = Cycles(C.project, s)
        if cyc.why_not(info) is None and busy is not None:
            sets = [{"row": busy, "first": 1, "last": 4, "frames": 8, "forward": True}]
            if idle is not None:
                sets.append({"row": idle, "first": 1, "last": 4, "frames": 8, "forward": True})
            with fsio.transaction(tmp):
                cyc.write(info, sets)
            got = found(C._cycle_issues)
            check(f"{game}: moving colours on a row nothing uses are found, and only those",
                  [a[1] for a in got] == (["cycle-unused-row"] if idle is not None else [])
                  and (idle is None or f" {idle} " in got[0][3]), got)
        else:
            print(f"skip {game}: {place.number} can't have moving colours")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

check("the real source is untouched", same_source())
print("all ok" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
