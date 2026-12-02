"""The Lost Age's chests and mod build on a throwaway copy of games/tla: the
chest table and points round-trip untouched, the Chest tool adds, changes,
moves and removes treasure with the least change to them, Reset puts a
place's rows back, and the mod's hook, link and mod.c take The Lost Age's
names.
Run: python3 tests/tla_chests.py [path/to/alchemy]
"""

import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from gsmap import layout  # noqa: E402

layout.select("tla")
from gsmap import treasure  # noqa: E402
from gsmap.chests import ChestEditor  # noqa: E402
from gsmap.modgen import Overrides, generate, hook_without_files  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-port")
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def refused(what, fn):
    try:
        fn()
        check(what, False)
    except ValueError:
        check(what, True)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True).stdout


def fixture(tmp):
    """games/tla's source (not its build) and the root files, in a git
    repository of its own whose one commit is the original."""
    os.makedirs(os.path.join(tmp, "games"))
    real = os.path.join(source, "games/tla")
    ignore = shutil.ignore_patterns("out", "*.lz", "*.d", "*.png", "*.wav", "*.mid", "*.bin")
    shutil.copytree(real, os.path.join(tmp, "games/tla"), ignore=ignore)
    git(tmp, "init", "-q")
    git(tmp, "add", "-A")
    git(tmp, "-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-qm", "original")


tmp = tempfile.mkdtemp(prefix="gsmap-tla-")
try:
    fixture(tmp)
    p = Project(tmp)
    names = Names(tmp)
    ce = ChestEditor(p, None, names)
    te = ce.treasure()
    check("The Lost Age's chests go through gsmap.treasure", te is not None)

    def place(*folders):
        """The place in the first of these folders this checkout has (alchemy
        3a55647bcc renamed some: airs_rock_storm_brand_chest is airs_rock_entrance)."""
        for folder in folders:
            found = [n for n, m in p.maps.items() if m.folder.endswith("/" + folder)]
            if found:
                return p.maps[found[0]]
        raise KeyError(folders)

    def changed():
        return sorted(git(tmp, "status", "--short", "--untracked-files=all").split("\n"))

    # ---- reading, and round trips of what isn't changed
    items_path = os.path.join(tmp, layout.SCENE_ITEMS)
    text = read(items_path)
    check("the chest table reads back to the same text", treasure.ItemsFile(text).text() == text)
    blocks = treasure.ItemsFile(text).blocks
    check("every scene's header and rows are found", len(blocks) > 150 and sum(len(b["rows"]) for b in blocks) > 300,
          f"{len(blocks)} headers")
    sym = treasure.Symbols(tmp, text)
    unknown = [r for b in blocks for r in b["rows"] if None in (sym.eval(r["kind"]), sym.eval(r["flag"]),
                                                                sym.eval(r["contents"]))]
    check("every row's kind, flag and contents have a value", not unknown, unknown[:3])
    bad = []
    for info in p.maps.values():
        path = te.points_path(info)
        if path and os.path.exists(path):
            raw = read(path)
            if treasure.PointsFile(path).lines != raw.split("\n") or "\n".join(treasure.PointsFile(path).lines) != raw:
                bad.append(path)
    check("every points.tsv reads back to the same text", not bad, bad[:3])

    daila = place("daila")
    listed = te.list(daila)
    check("Daila lists its jar, barrel and buried Psy Crystal",
          [(c["kind"], c["contents"]) for c in listed] ==
          [("EXAMINE_JAR", "Herb"), ("EXAMINE_BARREL", "Smoke Bomb"), ("CONTAINER_GROUND", "Psy Crystal")], listed)
    check("a marker per point, at its cell", [(m["x"], m["z"], m["id"]) for m in te.markers(daila)] ==
          [(23, 8, 1), (8, 30, 2), (30, 22, 100)])
    check("a place with its own points is editable", te.editable(daila))
    check("no edit, no change", changed() == [""])

    # ---- adding
    col = p.load_grid(daila, "collision").cells
    free = [(x, z) for z in range(10, 60) for x in range(10, 60) if col[z][x] == 0]
    herb = next(i for i, it in names.items.items() if it["name"] == "Herb")
    a, b, c, far = free[0], free[5], free[10], free[200]
    r = ce.add(daila, *a, {"item": herb})
    check("a chest is added with the item", r["contents"] == "Herb" and r["code"] >= 100, r)
    first_flag = r["flag"]
    check("its opened flag is one of The Lost Age's free ones", first_flag in treasure._free_chest_flags())
    r2 = ce.add(daila, *b, {"coins": 50})
    check("a second chest gets its own point and flag", r2["code"] != r["code"] and r2["flag"] != first_flag, r2)
    r3 = ce.add(daila, *c, {"stone": True})
    check("a Psynergy Stone takes an area flag", 0x300 <= r3["flag"] <= 0x3FF, r3)
    diff = git(tmp, "diff", "-U0", "--", layout.SCENE_ITEMS)
    added = [line for line in diff.split("\n") if line.startswith("+") and not line.startswith("+++")]
    removed = [line for line in diff.split("\n") if line.startswith("-") and not line.startswith("---")]
    check("the table gains three rows in Daila's block and loses none",
          len(added) == 3 and not removed and all(line.startswith("+\titem ") for line in added), diff)
    check("rows are written as the table writes them",
          f"+\titem CONTAINER_CHEST, {r['code']}, {first_flag:#x}, ITEM_HERB" in added
          and any(line.endswith("CONTAINER_COINS + 50") for line in added)
          and any("CONTAINER_PSYNERGY_STONE" in line and "FLAG_AREA_TEMP_" in line and line.endswith(", 0")
                  for line in added), added)
    check("only the table and Daila's points.tsv changed", changed() == ["", " M games/tla/src/field/scene_items.s",
                                                                        " M games/tla/src/map/daila/points.tsv"],
          changed())
    pdiff = git(tmp, "diff", "-U0", "--", "games/tla/src/map/daila/points.tsv")
    check("three points, at the cells' centres", pdiff.count("\n+") - pdiff.count("\n+++") == 3
          and f"\n+{r['code']}\t{a[0] * 16 + 8}\t{a[1] * 16 + 8}" in pdiff, pdiff)
    refused("a cell that already holds one is refused", lambda: ce.add(daila, *a, {"coins": 5}))
    wall = next((x, z) for z in range(128) for x in range(128) if col[z][x] == 255)
    refused("a wall is refused", lambda: ce.add(daila, *wall, {"coins": 5}))
    jar = next(m for m in te.markers(daila) if m["id"] == 1)
    refused("a jar's square is refused", lambda: ce.add(daila, jar["x"], jar["z"], {"coins": 5}))
    refused("outside the grid is refused", lambda: ce.add(daila, 200, 3, {"coins": 5}))
    refused("no contents is refused", lambda: ce.add(daila, *far, {}))
    refused("too many coins is refused", lambda: ce.add(daila, *far, {"coins": 40000}))

    # ---- changing and moving
    r = ce.set_contents(daila, *b, {"mimic": True})
    check("a chest can become a Mimic", r["contents"] == "Mimic" and
          any(line.startswith("\titem CONTAINER_MIMIC") and "MIMIC_" in line for line in read(items_path).split("\n")))
    r = ce.set_contents(daila, *b, {"coins": 7})
    check("and back into a chest of coins", "CONTAINER_CHEST" in [x["kind"] for x in te.list(daila) if x["code"] == r["code"]])
    r = ce.set_contents(daila, jar["x"], jar["z"], {"coins": 9})
    check("a jar keeps being a jar with new contents",
          next(x for x in te.list(daila) if x["code"] == 1)["kind"] == "EXAMINE_JAR")
    refused("a jar can't become a stone", lambda: ce.set_contents(daila, jar["x"], jar["z"], {"stone": True}))
    ce.set_contents(daila, jar["x"], jar["z"], {"item": herb})
    marker = next(m for m in te.markers(daila) if (m["x"], m["z"]) == a)
    saved = p.apply_edits(daila, [], [{"index": marker["index"], "x": far[0], "z": far[1], "restore": 0}])["saved"]
    moved = next(x for x in te.list(daila) if x["code"] == marker["id"])
    check("a saved move puts its point on the new cell and rewrites no cell",
          (moved["x"], moved["z"]) == far and all(s.endswith("points.tsv") for s in saved), saved)
    refused("a move onto another one is refused",
            lambda: p.apply_edits(daila, [], [{"index": marker["index"], "x": c[0], "z": c[1], "restore": 0}]))

    # ---- the sixteen a scene places
    for i in range(treasure.SPOT_MAX - 6):
        ce.add(daila, *free[20 + i], {"coins": i + 1})
    refused("a seventeenth in one scene is refused", lambda: ce.add(daila, *free[60], {"coins": 1}))

    # ---- removing everything added gives the original back
    for x in [m for m in te.list(daila) if m["code"] not in (1, 2, 100)]:
        ce.remove(daila, x["x"], x["z"])
    check("removing what was added gives the original files back", changed() == [""], changed())

    # A point an actor placement of the overlay may stand on stays where it is.
    storm = place("airs_rock_storm_brand_chest", "airs_rock_entrance")
    shared = next(m for m in te.markers(storm) if m["id"] in te.actor_points(storm))
    scol = p.load_grid(storm, "collision").cells
    taken = {(m["x"], m["z"]) for m in te.markers(storm)}
    to = next((x, z) for z in range(128) for x in range(128) if scol[z][x] == 0 and (x, z) not in taken)
    points_before = te.points(storm).points()
    te.move(storm, [{"index": shared["index"], "x": to[0], "z": to[1]}])
    after = te.points(storm).points()
    moved = next(m for m in te.markers(storm) if (m["x"], m["z"]) == to)
    check("a point actors may use is kept, and the moved rows take a new one",
          after[shared["id"]] == points_before[shared["id"]] and moved["id"] not in points_before, moved)
    git(tmp, "checkout", "--", ".")

    # ---- a place that borrows another's points (the test rooms read empty_map's)
    test0 = place("test_0")
    check("Test0 is editable: it gets its own scene tables on the first edit", te.editable(test0))
    tcol = p.load_grid(test0, "collision").cells
    tfree = next((x, z) for z in range(128) for x in range(128) if tcol[z][x] == 0)
    ce.add(test0, *tfree, {"item": herb})
    contents = read(os.path.join(test0.folder, "contents.tsv"))
    check("Test0 now names its own scene", "scene\tscene.scene.lz\t4" in contents
          and "empty_map/scene.scene.lz" not in contents, contents)
    check("with copies of empty_map's tables", all(os.path.exists(os.path.join(test0.folder, f"{t}.tsv"))
                                                   for t in ("points", "entrances", "bounds")))
    check("empty_map's own tables are unchanged", not git(tmp, "status", "--short", "games/tla/src/map/empty_map"))
    check("a new header for Test0 sits before the end", "\tscene_items Test0, -1\n\titem CONTAINER_CHEST" in read(items_path)
          and read(items_path).rstrip("\n").endswith(".2byte 0, 0 @ the end"))

    # ---- Reset puts a place's rows back, the others' stay
    ce.add(daila, *a, {"item": herb})
    original = git(tmp, "show", f"HEAD:{layout.SCENE_ITEMS}")
    treasure.restore_scenes(tmp, original, ["Test0"])
    now = read(items_path)
    check("Reset of Test0 drops its rows and keeps Daila's new chest",
          "scene_items Test0" not in now and now.count("\n") == original.count("\n") + 1, git(tmp, "diff"))
    treasure.restore_scenes(tmp, original, ["Daila"])
    check("Reset of Daila gives the original table back", read(items_path) == original)

    # ---- summon tablets: the summon is both the contents and the flag
    tablet = place("madra_catacombs_tablet")
    items_before = read(items_path)
    stone = next(c for c in te.list(tablet) if c["tablet"] is not None)
    summons = {s["name"]: s["id"] for s in te.summons()}
    check("tablets teach Zagan to Iris, not the Djinn's summons",
          "Moloch" in summons and "Iris" in summons and "Venus" not in summons and "Ramses" not in summons, summons)
    check("the tablet lists what it teaches", stone["contents"] == "a summon tablet (Moloch)", stone)
    refused("a Djinn's summon can't go on a tablet", lambda: ce.set_contents(tablet, stone["x"], stone["z"], {"summon": 0}))
    ce.set_contents(tablet, stone["x"], stone["z"], {"summon": summons["Iris"]})
    check("another summon is written as both its contents and its flag",
          "\titem CONTAINER_STONE_TABLET, 2, SUMMON_IRIS, SUMMON_IRIS" in read(items_path))
    r = ce.set_contents(tablet, stone["x"], stone["z"], {"item": herb})
    check("a tablet can become a chest, with a chest's flag", r["contents"] == "Herb"
          and "\titem CONTAINER_CHEST, 2, 0x" in read(items_path), r)
    ce.set_contents(tablet, stone["x"], stone["z"], {"summon": summons["Moloch"]})
    check("and back, to the original line", read(items_path) == items_before)
    col_t = p.load_grid(tablet, "collision").cells
    spot = next((x, z) for z in range(len(col_t)) for x in range(len(col_t[0])) if col_t[z][x] == 0
                and not any((c["x"], c["z"]) == (x, z) for c in te.list(tablet)))
    r = ce.add(tablet, *spot, {"summon": summons["Eclipse"]})
    check("a new tablet is added", r["contents"] == "a summon tablet (Eclipse)"
          and f"\titem CONTAINER_STONE_TABLET, {r['code']}, SUMMON_ECLIPSE, SUMMON_ECLIPSE" in read(items_path), r)
    ce.remove(tablet, *spot)
    check("removing it gives the table back", read(items_path) == items_before)
    git(tmp, "checkout", "-q", "--", ".")

    # ---- checks
    check("the unmodified table's shared flags are found (two barrels, one Oil Drop)",
          any(len({(pt, ct) for _, pt, ct in who}) > 1 for who in te.opened_flags().values()))

    # ---- the mod: hook, link and mod.c with The Lost Age's names
    class NoScenes:
        scenes = []
    ov = Overrides(tmp)
    ov.data["playable"] = True
    generate(tmp, NoScenes(), ov)
    mod = read(os.path.join(tmp, layout.MOD, "mod.c"))
    sgl = layout.sgl(tmp)  # SGL's names since alchemy d9f01a96fb
    check("mod.c is The Lost Age's", "#ifdef TLA_EDITION_EN" in mod
          and ("struct SCENE_ENTRY_TABLE *entries" if sgl else "struct SceneEntries *entries") in mod
          and ("MainRoutineStateWork" if sgl else "gMainRoutineState") in mod and "TITLE_START" in mod
          and "field/scene.h" not in mod, mod[:400])
    ld = read(os.path.join(tmp, layout.GAME_DIR, "ld_script.ld"))
    check("the mod links after the overlays' list",
          '"*/games/tla/src/system/overlay/overlays.list.o"(.rodata)\n        "*/games/tla/src/mod/mod.o"(.text)' in ld)
    hook = read(os.path.join(tmp, layout.hook_file(tmp)))
    load, call = layout.hook(tmp)
    check("the hook follows the overlay load", load + call in hook and '#include "../mod/mod_hook.h"' in hook)
    check("its header names struct SceneEntries", ("struct SCENE_ENTRY_TABLE;" if sgl else "struct SceneEntries;")
          in read(os.path.join(tmp, layout.MOD, "mod_hook.h")))
    before = {f: read(os.path.join(tmp, f)) for f in (layout.hook_file(tmp), "games/tla/ld_script.ld")}
    ov.data["playable"] = False
    generate(tmp, NoScenes(), ov)
    check("generating again adds nothing twice", all(read(os.path.join(tmp, f)) == t for f, t in before.items()))
    check("with nothing to build, the mod is off", "/* #define GSMOD 1 */" in read(os.path.join(tmp, layout.MOD, "mod_config.h")))
    check("with its files in place, the hook needs nothing", not hook_without_files(tmp))
    shutil.rmtree(os.path.join(tmp, layout.MOD))
    check("a hook whose mod folder is gone is noticed", hook_without_files(tmp))
    generate(tmp, NoScenes(), Overrides(tmp))
    check("and generating writes the folder again, the mod off", not hook_without_files(tmp)
          and "/* #define GSMOD 1 */" in read(os.path.join(tmp, layout.MOD, "mod_config.h")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
    layout.select("tbs")

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
