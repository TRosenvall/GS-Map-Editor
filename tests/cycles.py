"""Moving colours (gsmap/cycles.py): a place's own colour cycles are kept in
the mod folder's overrides.json and built into mod.c through the scene hook;
taking them all away gives back the very files there were before, values the
game can't take are refused with nothing written, Undo puts the files back,
and mod.c compiles with the checkout's compiler and flags, with and without
them.

python3 tests/cycles.py [alchemy checkout]   (default ~/gs_project/alchemy-test)
Writes only into a copy; the checkout is left as it was.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from copies import mirror, untouched  # noqa: E402
from gsmap import fsio, layout  # noqa: E402
from gsmap.checks import Checker  # noqa: E402
from gsmap.cycles import Cycles, check as check_cycles  # noqa: E402
from gsmap.modgen import Overrides, generate  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402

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


def real_file(path, tmp):
    """Whether writing `path` writes into the copy: no link on its way."""
    return os.path.realpath(path).startswith(os.path.realpath(tmp) + os.sep) and not os.path.islink(path)


def compiles(game, tmp, what):
    """The copy's mod.c compiles with the checkout's compiler and the flags
    its Makefile gives this game, into a scratch folder; the C it makes."""
    xgcc = os.path.join(source, "tools", "alchemy-gcc", "xgcc")
    if not os.path.exists(xgcc):
        print(f"skip {game}: the checkout's compiler isn't installed")
        return None
    flags = {"tbs": ["-O2", "-mthumb", "-mthumb-interwork", "-nostdinc", "-fcall-used-r4"],
             "tla": ["-O2", "-mthumb", "-nostdinc", "-fcall-used-r4", "-mtune=gba"]}[game]
    out = os.path.join(tmp, f"mod-{game}.check.s")
    r = subprocess.run([xgcc, "-B" + os.path.dirname(xgcc) + "/", *flags, "-Wall",
                        "-I" + os.path.join(source, layout.GAME_DIR, "include"), "-I" + os.path.join(source, "games/common"),
                        f"-D{layout.EDITION_DEFINE}=1", "-I" + os.path.join(source, "out", layout.EDITION),
                        "-S", "-o", out, os.path.join(tmp, layout.MOD, "mod.c")],
                       capture_output=True, text=True)
    check(f"{game}: {what}: mod.c compiles with the build's flags, without a warning",
          r.returncode == 0 and not r.stderr.strip(), r.stderr[-400:])
    return open(out, encoding="utf-8").read() if r.returncode == 0 else ""


# The rule mod.c turns colours by, and the preview's (static/paledit.js): after
# k steps, colour j of a forward run shows the one k before it.
def turn(colours, first, last, forward):
    c = list(colours)
    if forward:
        c[first:last + 1] = [c[last]] + c[first:last]
    else:
        c[first:last + 1] = c[first + 1:last + 1] + [c[first]]
    return c


row = list(range(10))
for forward in (True, False):
    got, n = row, 5
    for k in range(1, 8):
        got = turn(got, 2, 6, forward)
        want = row[:2] + [row[2 + ((j - k) % n if forward else (j + k) % n)] for j in range(n)] + row[7:]
        if got != want:
            break
    check(f"turning {'forwards' if forward else 'backwards'} step by step is the preview's rule", got == want,
          (got, want))

refused("not a list is refused", lambda: check_cycles({"row": 1}))
refused("a row past 13 is refused", lambda: check_cycles([{"row": 14, "first": 1, "last": 3, "frames": 4}]))
refused("colour 0 is refused", lambda: check_cycles([{"row": 1, "first": 0, "last": 3, "frames": 4}]))
refused("one colour alone is refused", lambda: check_cycles([{"row": 1, "first": 3, "last": 3, "frames": 4}]))
refused("colours past 15 are refused", lambda: check_cycles([{"row": 1, "first": 3, "last": 16, "frames": 4}]))
refused("no frames between steps is refused", lambda: check_cycles([{"row": 1, "first": 1, "last": 3, "frames": 0}]))
refused("256 frames between steps is refused", lambda: check_cycles([{"row": 1, "first": 1, "last": 3, "frames": 256}]))
refused("a fraction is refused", lambda: check_cycles([{"row": 1, "first": 1, "last": 3, "frames": 2.5}]))
refused("words for numbers are refused", lambda: check_cycles([{"row": "1", "first": 1, "last": 3, "frames": 2}]))
refused("true for a number is refused", lambda: check_cycles([{"row": True, "first": 1, "last": 3, "frames": 2}]))
refused("two sets moving one colour are refused", lambda: check_cycles(
    [{"row": 1, "first": 1, "last": 4, "frames": 2}, {"row": 1, "first": 4, "last": 6, "frames": 3}]))
refused("more than 8 sets are refused", lambda: check_cycles(
    [{"row": r, "first": 1, "last": 2, "frames": 2} for r in range(9)]))
check("sets in different rows or colours are kept as given", check_cycles(
    [{"row": 1, "first": 1, "last": 4, "frames": 2, "forward": False}, {"row": 2, "first": 1, "last": 4, "frames": 255}])
    == [{"row": 1, "first": 1, "last": 4, "frames": 2, "forward": False},
        {"row": 2, "first": 1, "last": 4, "frames": 255, "forward": True}])

for game in layout.games(source):
    layout.select(game)
    if not layout.sgl(source):
        print(f"skip {game}: this checkout is older than moving colours")
        continue
    real = Project(source)
    scenes = Scenes(source)

    def built(m):
        ss = scenes.for_rows(m.gmaps_rows())
        try:
            return ss and all(scenes.overlay(s["overlay"]).getters["initialize"] for s in ss)
        except FileNotFoundError:
            return False
    places = sorted((m for m in real.maps.values() if 1 <= len(scenes.for_rows(m.gmaps_rows())) <= 3 and built(m)),
                    key=lambda m: m.number)
    nowhere = next((m for m in real.maps.values() if not scenes.for_rows(m.gmaps_rows())), None)
    if len(places) < 2:
        print(f"skip {game}: no built places to try")
        continue
    place, other = places[0], places[len(places) // 2]

    hook_rel = layout.hook_file(source)
    objects_rel = layout.object_list(source)[0]
    copied = [layout.MOD, hook_rel, objects_rel] + ([layout.SPRITE_HOOK[0]] if getattr(layout, "SPRITE_HOOK", None) else [])
    tmp = tempfile.mkdtemp(prefix="gsmap-cycles-")
    try:
        mirror(source, tmp, sorted({c for c in copied if os.path.exists(os.path.join(source, c))}))
        os.makedirs(os.path.join(tmp, layout.MOD), exist_ok=True)
        history = os.path.join(tmp, "history")
        project = Project(tmp)
        sc = Scenes(tmp)
        C = Cycles(project, sc)
        mod = os.path.join(tmp, layout.MOD)
        files = [os.path.join(mod, n) for n in ("overrides.json", "mod.c", "mod_config.h")] + [
            os.path.join(tmp, hook_rel), os.path.join(tmp, objects_rel)]
        check(f"{game}: every file a save writes is the copy's own", all(real_file(f, tmp) for f in files
                                                                         if os.path.exists(f)) and real_file(mod, tmp))

        # As the copy stands with the hook in and no moving colours: what every change is compared with.
        generate(tmp, sc, Overrides(tmp))
        snap = lambda: {f: open(f, "rb").read() if os.path.exists(f) else None for f in files}  # noqa: E731
        before = snap()
        compiles(game, tmp, "with no moving colours")

        info, info2 = project.maps[place.number], project.maps[other.number]
        check(f"{game}: a place starts with none ({place.number})", C.read(info) == {
            "cycles": [], "why": None, "scenes": len(sc.for_rows(info.gmaps_rows()))})
        if nowhere is not None:
            n = project.maps[nowhere.number]
            check(f"{game}: a place no scene shows says why it can't have any ({nowhere.number})", bool(C.read(n)["why"]))
            refused(f"{game}: and adding some there is refused", lambda: C.write(n, [
                {"row": 1, "first": 1, "last": 3, "frames": 4}]))

        def save(m, cycles):
            with fsio.transaction(tmp, history, "moving colours", m.number):
                return C.write(m, cycles)
        refused(f"{game}: a bad set is refused", lambda: save(info, [{"row": 1, "first": 5, "last": 2, "frames": 4}]))
        check(f"{game}: nothing is written when refused", snap() == before)

        mine = [{"row": 2, "first": 1, "last": 6, "frames": 6, "forward": True},
                {"row": 3, "first": 9, "last": 12, "frames": 30, "forward": False}]
        r = save(info, mine)
        check(f"{game}: saved, the mod is on", r["enabled"] and "#define GSMOD 1" in open(files[2]).read(), r)
        stored = json.load(open(files[0]))["cycles"][info.number]
        check(f"{game}: overrides.json keeps them under the place, with its rows",
              stored == {"rows": sorted(info.gmaps_rows()), "cycles": mine}, stored)
        check(f"{game}: and they read back", C.read(info)["cycles"] == mine)
        text = open(files[1], encoding="utf-8").read()
        ids = [s["id"] for s in sc.for_rows(info.gmaps_rows())]
        cases = re.findall(r"case (\d+):\n    entries->initialize = (Mod_CyclesStart_\d+);", text)
        check(f"{game}: every scene of the place starts them ({ids})", sorted(int(c) for c, _ in cases) == sorted(ids),
              cases)
        inits = {sc.overlay(s["overlay"]).getters["initialize"] for s in sc.for_rows(info.gmaps_rows())}
        check(f"{game}: each wrapper then runs the scene's own start-up",
              all(f"return ((s32 (*)(void))0x{a:08x})();" in text for a in inits))
        check(f"{game}: the colours turn as set: row 2's 1 to 6 forwards every 6 frames, row 3's 9 to 12 back every 30",
              "if (tick % 6 == 0)" in text and "Mod_TurnColours(33, 38, 1);" in text
              and "if (tick % 30 == 0)" in text and "Mod_TurnColours(57, 60, 0);" in text)
        check(f"{game}: the game's own files aren't touched", all(snap()[f] == before[f] for f in files[3:]))
        asm = compiles(game, tmp, "with moving colours")
        if asm:
            check(f"{game}: the compiled start-up adds the frame function", "slSetEvent" in asm and "TickCount" in asm)

        # A second place: both are built; taking the first's away keeps the other's.
        save(info2, [{"row": 5, "first": 2, "last": 4, "frames": 2}])
        text = open(files[1], encoding="utf-8").read()
        check(f"{game}: a second place's are built beside ({other.number})", "Mod_TurnColours(82, 84, 1);" in text
              and "Mod_TurnColours(33, 38, 1);" in text)
        save(info, [])
        text = open(files[1], encoding="utf-8").read()
        check(f"{game}: taking the first's away keeps the second's", "Mod_TurnColours(82, 84, 1);" in text
              and "Mod_TurnColours(33, 38, 1);" not in text and info.number not in json.load(open(files[0]))["cycles"])

        # Undo steps back through both; the files are as they were.
        fsio.undo_last(history, tmp)
        check(f"{game}: Undo brings the first place's back", C.read(info)["cycles"] == mine)
        fsio.undo_last(history, tmp)
        fsio.undo_last(history, tmp)
        check(f"{game}: and undoing all gives back the very files there were", snap() == before)

        # Taking them all away by saving none: the same files again, byte for byte.
        # (Where there was no overrides.json, an empty one is left: the same as none.)
        save(info, mine)
        save(info, [])
        now = snap()
        if before[files[0]] is None and now[files[0]] is not None:
            check(f"{game}: the overrides.json left holds nothing",
                  json.loads(now[files[0]]) == {"version": 1, "tables": {}}, now[files[0]][:200])
            now[files[0]] = None
        check(f"{game}: saving none gives back the very files there were", now == before)

        # A damaged entry, edited by hand, is left out of the game, not a failed build.
        ov = Overrides(tmp)
        ov.data["cycles"] = {info.number: {"rows": sorted(info.gmaps_rows()), "cycles": [{"row": 99}]}}
        ov.save()
        s = generate(tmp, sc, Overrides(tmp))
        check(f"{game}: a damaged entry is left out of mod.c", s["cycles"] == 0
              and "Mod_TurnColours" not in open(files[1], encoding="utf-8").read())

        # The rows kept at saving may be out of date (a game source update moves
        # them): the place's rows now are what count. A place that's gone is left out.
        ov = Overrides(tmp)
        ov.data["cycles"] = {info.number: {"rows": [], "cycles": mine},
                             "NoSuchPlace": {"rows": sorted(info2.gmaps_rows()), "cycles": [
                                 {"row": 5, "first": 2, "last": 4, "frames": 2, "forward": True}]}}
        ov.save()
        generate(tmp, sc, Overrides(tmp))
        text = open(files[1], encoding="utf-8").read()
        check(f"{game}: kept rows out of date: the place's rows now are used", "Mod_TurnColours(33, 38, 1);" in text)
        check(f"{game}: a place no longer there is left out of mod.c", "Mod_TurnColours(82, 84, 1);" not in text)
        names = Names(tmp)
        found = []
        Checker(project, sc, names)._cycle_issues(lambda *a, **k: found.append(a[1]))
        check(f"{game}: Check says that place's moving colours are left out", found.count("cycle-no-place") == 1, found)

        # Two places one scene shows both (neither game has such, but a mod can
        # point two places at one gMaps row): they must not move the same colour.
        a, b = info, info2
        b.gmaps_rows = a.gmaps_rows  # only in memory: b now shown by a's scenes
        try:
            ov = Overrides(tmp)
            ov.data.pop("cycles", None)
            ov.save()
            save(a, [{"row": 4, "first": 3, "last": 8, "frames": 4}])
            before_b = snap()
            refused(f"{game}: moving a colour another place on the same scene moves is refused",
                    lambda: save(b, [{"row": 4, "first": 8, "last": 10, "frames": 4}]))
            check(f"{game}: and nothing is written", snap() == before_b)
            save(b, [{"row": 4, "first": 9, "last": 11, "frames": 4}])
            check(f"{game}: other colours of the same row are fine", len(C.read(b)["cycles"]) == 1)
            ov = Overrides(tmp)
            ov.data["cycles"][b.number]["cycles"][0]["first"] = 6  # as a hand edit, or an older editor, left it
            ov.save()
            found = []
            Checker(project, sc, names)._cycle_issues(lambda *x, **k: found.append(x[1]))
            check(f"{game}: Check finds two places' moving colours moving one colour",
                  found.count("cycle-overlap") == 1, found)
        finally:
            del b.gmaps_rows
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

check("the real checkout is untouched", same_source())
print("\nFAILED: %d" % failed if failed else "\nall ok")
sys.exit(1 if failed else 0)
