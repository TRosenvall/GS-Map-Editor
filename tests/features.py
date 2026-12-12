"""The newer features' edge cases: removing added people, Play's start point,
export names, world map step spots and town icons, encounter zones, Reset's
battles, the atlas cache and Check's world issues. Like safety.py, it works on
throwaway copies, with the built scene code read from the real checkout.

Run: python3 tests/features.py [path/to/built/alchemy]
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from gsmap import atlas as atlasmod  # noqa: E402
from gsmap import encounters as enc  # noqa: E402
from gsmap import layout  # noqa: E402
from gsmap import patch, playtest  # noqa: E402
from gsmap import reset as resetmod  # noqa: E402
from gsmap import world as worldmod  # noqa: E402
from gsmap.checks import Checker  # noqa: E402
from gsmap.doors import EVENT_EXIT, DoorEditor  # noqa: E402
from gsmap.events import EventEditor  # noqa: E402
from gsmap.modgen import Overrides  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402
from gsmap.setup import build_env  # noqa: E402
from gsmap.world import World  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-port")
os.environ["PATH"] = build_env()["PATH"]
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


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def fixture(tmp):
    """As safety.py's: the editable files copied, the rest linked to the real
    checkout (so nothing here may write under src/field, src/scene and the like)."""
    os.makedirs(os.path.join(tmp, "games/tbs/src"))
    os.makedirs(os.path.join(tmp, "games/tbs/text"))
    tbs, real = os.path.join(tmp, "games/tbs"), os.path.join(source, "games/tbs")
    for name in ("src/map", "src/mod", "src/graphics/tileset"):
        if os.path.exists(os.path.join(real, name)):
            shutil.copytree(os.path.join(real, name), os.path.join(tbs, name))
    shutil.copy(os.path.join(real, "text/en.po"), os.path.join(tbs, "text/en.po"))
    for name in ("ld_script.ld", "objects.tsv"):
        if os.path.exists(os.path.join(real, name)):
            shutil.copy(os.path.join(real, name), os.path.join(tbs, name))
    # Linked, except the files the editor writes or a check changes: the
    # hook's file and the resource directory (src/system, or src/game and
    # src/gamepak before alchemy d9f01a96fb), copied into real folders.
    copied = {os.path.relpath(layout.hook_file(source), layout.GAME_DIR),
              os.path.relpath(layout.directory(source), layout.GAME_DIR)}
    # A new town icon's pause-map marker is written to this one.
    markers = layout.first_existing(source, layout.AREA_MARKERS)
    if markers:
        copied.add(os.path.relpath(markers, layout.GAME_DIR))
    for name in ("src/scene", "src/debug", "src/field", "src/game", "src/gamepak", "src/system", "include"):
        if not os.path.exists(os.path.join(real, name)):
            continue
        if not any(c.startswith(name + "/") for c in copied):
            os.symlink(os.path.join(real, name), os.path.join(tbs, name))
            continue
        os.makedirs(os.path.join(tbs, name))
        for entry in os.listdir(os.path.join(real, name)):
            rel = f"{name}/{entry}"
            if rel in copied:
                shutil.copy(os.path.join(real, rel), os.path.join(tbs, rel))
            else:
                os.symlink(os.path.join(real, rel), os.path.join(tbs, rel))
    for name in os.listdir(os.path.join(real, "src/graphics")):
        if name != "tileset":
            os.symlink(os.path.join(real, "src/graphics", name), os.path.join(tbs, "src/graphics", name))
    os.symlink(os.path.join(source, "out"), os.path.join(tmp, "out"))
    return Project(tmp), Scenes(tmp), Names(tmp)


def copy_files(tmp, rels):
    for rel in rels:
        if not os.path.exists(os.path.join(source, rel)):  # what an older alchemy doesn't have
            continue
        os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
        shutil.copy(os.path.join(source, rel), os.path.join(tmp, rel))


with tempfile.TemporaryDirectory() as tmp:
    p, s, n = fixture(tmp)
    events = EventEditor(p, s, n)
    by_name = {x["name"]: x for x in s.scenes}
    overrides = os.path.join(tmp, "games/tbs/src/mod/overrides.json")
    if not os.path.exists(overrides):  # a fresh checkout: no edits yet
        os.makedirs(os.path.dirname(overrides), exist_ok=True)
        Overrides(tmp).save()
    stock_ov = read(overrides)
    stock_tables = sorted(Overrides(tmp).data["tables"])  # the mod's own edits, already there

    # ---- removing an added person leaves the other rooms of their overlay alone
    # Goma Cave's bridge has one table of people; the stream room beside it, in
    # the same overlay, talks to its own person 8, the number a new person on the
    # bridge takes.
    bridge = by_name["GomaCaveBridge"]["id"]
    bmap = next(m for m in p.maps.values() if by_name["GomaCaveBridge"]["layered_row"] in
                {r["row"] for r in [m.resources] + m.alternates if r})
    stage = events.describe(bmap, bridge)
    added = events.add_person(bridge, stage["symbol"], 100, 64, 64, "On the bridge.")
    events.remove_person(bridge, stage["symbol"], added["actor"])
    left = sorted(Overrides(tmp).data["tables"])
    check("removing a person leaves another room's lines to its own people",
          not any("GomaCaveStream" in k for k in left), left)
    check("and the place is as the game has it again", left == stock_tables, left)

    # ---- two added people: removing the last leaves the first, with their line
    vale = by_name["Vale"]["id"]
    vmap = next(m for m in p.maps.values() if by_name["Vale"]["layered_row"] in
                {r["row"] for r in [m.resources] + m.alternates if r})
    stage = events.describe(vmap, vale)
    one = events.add_person(vale, stage["symbol"], 100, 64, 64, "First.")
    two = events.add_person(vale, stage["symbol"], 101, 80, 64, "Second.")
    events.remove_person(vale, stage["symbol"], two["actor"])
    after = events.describe(vmap, vale)
    mine = [x for x in after["people"] if x["added"]]
    check("removing the last added person leaves the first", [x["actor"] for x in mine] == [one["actor"]], mine)
    check("still saying their line", any(e["actor"] == one["actor"] and "First" in (e["text"] or "") for e in after["events"]))
    check("and nothing of the second is left", not any(e["actor"] == two["actor"] for e in after["events"]))
    refused("a person already removed can't be removed again",
            lambda: events.remove_person(vale, stage["symbol"], two["actor"]))
    events.remove_person(vale, stage["symbol"], one["actor"])
    write(overrides, stock_ov)

    # ---- Play: the wall check reads the grid where the window starts
    class Grid:
        cells = [[255] * 128 for _ in range(128)]

    class Shifted:  # a map whose layer starts 46 rows down the grid, as map 104's does
        @staticmethod
        def load_grid(info, plane):
            return Grid

        @staticmethod
        def ground_height(info, x, z):
            return 0

        @staticmethod
        def layer_origin(info, layer):
            return 0, 46
    spot = {"entrance": 0, "x": 32, "z": 32}  # cell (2, 2) of the window, (2, 48) of the grid
    for gz, gx in ((48, 2), (48, 3)):
        Grid.cells[gz][gx] = 0
    check("Play reads walls where the map's window is in its grid",
          playtest.landing(Shifted, object(), [spot]) == (spot, True))

    class Walk:  # two rows for arrival point 0: the first is where arrivals lists it
        starts = [({"entrance": 0}, "near"), ({"entrance": 0}, "far")]

        @staticmethod
        def flood(starts):
            return set(range(500)) if starts == ["near"] else set()
    other = {"entrance": 1, "x": 32, "z": 32}
    check("an arrival point's room is the first row's of its number",
          playtest.landing(Shifted, object(), [spot, other], Walk) == (spot, True))

    # ---- export names
    check("a name Windows keeps for a device isn't used", patch.slug("CON") != "con" and patch.slug("lpt1") != "lpt1")
    check("a very long name is cut to fit", len(patch.slug("x" * 400)) <= patch.MAX_SLUG)
    check("a name with no letters still gets one", patch.slug("!!!") == "my-mod")
    outdir = os.path.join(tmp, "exports")
    os.makedirs(outdir)
    open(os.path.join(outdir, "a.ips"), "w").close()
    check("an IPS alone counts as taken when keeping", patch.file_base(outdir, "A", keep=True).endswith("a-2"))

    # Export again without IPS: the old IPS (an older mod) goes.
    rom_root = os.path.join(tmp, "romroot")
    os.makedirs(os.path.join(rom_root, "out", "tbs-en"))
    with open(os.path.join(rom_root, "out", "tbs-en", "tbs-en.gba"), "wb") as f:
        f.write(bytes(range(256)) * 4 + b"mod")
    stock_path = os.path.join(tmp, "stock.gba")
    with open(stock_path, "wb") as f:
        f.write(bytes(range(256)) * 4 + b"old")

    class FakeMake:
        stdout = []

        def __init__(self, *a, **k):
            pass

        @staticmethod
        def wait():
            return 0
    real_popen, real_stock = patch.subprocess.Popen, patch.stock_rom
    try:
        patch.subprocess.Popen = FakeMake
        patch.stock_rom = lambda *a, **k: (stock_path, "0" * 40)
        patch.export(rom_root, outdir, tmp, {}, lambda line: None, "Twice", ips=True)
        check("an export with IPS writes both", all(os.path.exists(os.path.join(outdir, "twice" + e)) for e in (".bps", ".ips")))
        patch.export(rom_root, outdir, tmp, {}, lambda line: None, "Twice")
        check("replacing it without IPS takes the old IPS away", not os.path.exists(os.path.join(outdir, "twice.ips")))
    finally:
        patch.subprocess.Popen, patch.stock_rom = real_popen, real_stock

    # ---- world step spots
    w = World(tmp)
    blocks_before = read(w.blocks_path)
    story = next(((gx, gy) for gy in range(256) for gx in range(256)
                  if (w.cell(gx, gy)[0] >> 16) & 0xFF == 90), None)
    if story:
        refused("a square that starts a story scene isn't removed as a step spot",
                lambda: worldmod.remove_step(w, p, s, n, story[0], story[1]))
        check("and its squares keep their code", read(w.blocks_path) == blocks_before)
    refused("a square outside the world is refused", lambda: worldmod.remove_step(w, p, s, n, -1, 3))
    free = [(gx, gy) for gy in range(60, 200, 7) for gx in range(60, 200, 7) if not (w.cell(gx, gy)[0] >> 16) & 0xFF]
    a = worldmod.add_step(w, p, s, n, free[0][0], free[0][1], vale, 0)
    b = worldmod.add_step(w, p, s, n, free[1][0], free[1][1], vale, 0)
    de = DoorEditor(p, s, n)
    o = s.overlay(next(x for x in s.scenes if x["id"] == worldmod.WORLD_SCENE)["overlay"])
    script_kinds = {k for ks in de._script_kinds(o).values() for k in ks}
    check("two spots take their own codes and exit kinds", a["code"] != b["code"] and a["kind"] != b["kind"], (a, b))
    check("and no kind a scene script asks for", not {a["kind"], b["kind"]} & script_kinds)
    worldmod.remove_step(w, p, s, n, free[0][0], free[0][1])
    places = worldmod.world_places(World(tmp), p, s, n)
    st = next((x for x in places["steps"] if (x["gx"], x["gy"]) == free[1]), None)
    check("removing the first leaves the second leading where it did", st and st["lead"] and st["lead"]["scene"] == vale, st)
    worldmod.extend_step(w, p, s, n, free[2][0], free[2][1], b["code"])
    found = []
    Checker(p, s, n)._world_issues(lambda *x, **k: found.append(x[5]), lambda sid: {99} if sid == vale else set(), False)
    check("Check names a wide spot once", found.count(f"step:{b['code']}") == 1, found)
    worldmod.remove_step(w, p, s, n, free[1][0], free[1][1])
    check("removing it takes every square", read(w.blocks_path) == blocks_before)
    check("and its tables", read(overrides) == stock_ov)

    # A step spot of the game's own whose exit kind a scene script also asks for:
    # the exit stays for the script.
    events_t = de._tables([o], Overrides(tmp), "events")
    shared_kind = next((r for _, _, rs in events_t for r in rs if r["control"] & 0xF == EVENT_EXIT
                        and r["value"] in script_kinds and r["trigger"] < worldmod.ICON_TRIGGER), None)
    if shared_kind:
        cell = next(((gx, gy) for gy in range(256) for gx in range(256)
                     if (w.cell(gx, gy)[0] >> 16) & 0xFF == shared_kind["trigger"]), None)
        if cell:
            worldmod.remove_step(w, p, s, n, *cell)
            exits = de._tables([o], Overrides(tmp), "exits")
            check("an exit a scene script takes stays when its step spot goes",
                  any(e["kind"] == shared_kind["value"] for _, _, segs in exits for seg in segs
                      if seg.get("scene") == worldmod.WORLD_SCENE for e in seg.get("exits", [])))
            write(w.blocks_path, blocks_before)
            write(overrides, stock_ov)
            w = World(tmp)

    # ---- town icons: removing the last added leaves the first
    sprite = worldmod.icon_sprites(p, s, n)[0]["sprite"]
    markers_path = os.path.join(tmp, layout.first_existing(tmp, layout.AREA_MARKERS))
    # Everything below writes the markers file: it must be the fixture's own copy.
    if os.path.islink(markers_path) or not os.path.realpath(markers_path).startswith(os.path.realpath(tmp) + os.sep):
        sys.exit(f"the fixture's {markers_path} is linked to the checkout: stopping before writing it")
    stock_markers = read(markers_path)
    stock_rows = worldmod.marker_rows(tmp)
    first = worldmod.add_icon(w, p, s, n, 4000, 4000, sprite, vale, 0)
    second = worldmod.add_icon(w, p, s, n, 4100, 4000, sprite, vale, 0)
    check("icons take kinds no scene script asks for", not {first["kind"], second["kind"]} & script_kinds)
    if markers_path.endswith(".c"):
        vale_area = next(x["group"] for x in s.scenes if x["id"] == vale) & 0x7F
        rows = worldmod.marker_rows(tmp)
        check("a new icon gets a pause-map marker, shown once its place's area is visited",
              first["marker"] and second["marker"] and rows == second["actor"] - worldmod.FIRST_MARKER_ACTOR + 1
              and read(markers_path).count(f"AREA_MARKER({vale_area}, ") >= 2, (rows, first, second))
        check("the game's own markers stay as they were",
              read(markers_path).startswith(stock_markers[:stock_markers.index("    -1")]))
        _, mtext, mrows, _ = worldmod._marker_table(tmp)
        pad = mrows[stock_rows:first["actor"] - worldmod.FIRST_MARKER_ACTOR]
        check("rows between the game's own and a new icon's are empty (`0, 0`)",
              all(r["values"] == ["0", "0"] for r in pad)
              and [r["values"][0].startswith("AREA_MARKER(") for r in mrows[len(mrows) - 2:]] == [True, True],
              [mtext[a:b] for a, b in (r["span"] for r in pad)])

        # Changing where an added icon leads moves its marker to the new place;
        # one the game's own icons have stays.
        def marked(scene):
            return worldmod._marker_for(p, s, scene)
        other = next((x["id"] for x in s.scenes if x["id"] != vale and marked(x["id"])
                      and marked(x["id"]) != marked(vale)), None)
        unmarkable = next((x["id"] for x in s.scenes if not marked(x["id"])), None)
        if other is not None:
            got = worldmod.relink_marker(p, s, n, second["actor"], other)
            _, _, mrows, _ = worldmod._marker_table(tmp)
            check("changing where an added icon leads moves its pause-map marker to the new place",
                  got is True and mrows[second["actor"] - worldmod.FIRST_MARKER_ACTOR]["values"] == [marked(other)]
                  and mrows[first["actor"] - worldmod.FIRST_MARKER_ACTOR]["values"] == [marked(vale)],
                  (got, mrows[-2:]))
            if unmarkable is not None:
                got = worldmod.relink_marker(p, s, n, second["actor"], unmarkable)
                check("a place that can't be marked leaves the icon without a marker (its row trimmed off the end)",
                      got is False and worldmod.marker_rows(tmp) == first["actor"] - worldmod.FIRST_MARKER_ACTOR + 1,
                      (got, worldmod.marker_rows(tmp)))
                got = worldmod.relink_marker(p, s, n, second["actor"], vale)
                check("and leading somewhere markable again gives it one",
                      got is True and worldmod.marker_rows(tmp) == second["actor"] - worldmod.FIRST_MARKER_ACTOR + 1)
            else:
                worldmod.relink_marker(p, s, n, second["actor"], vale)
            game_own = next(a for a in worldmod.actor_numbers(next(
                r for _, nm, r in de._tables([o], Overrides(tmp), "placements") if nm in layout.WORLD_PLACEMENTS))
                if a >= worldmod.FIRST_MARKER_ACTOR)
            before_own = read(markers_path)
            check("the game's own icons keep their markers when relinked",
                  worldmod.relink_marker(p, s, n, game_own, other) is None and read(markers_path) == before_own)
    worldmod.remove_icon(w, p, s, n, second["actor"])
    places = worldmod.world_places(World(tmp), p, s, n)
    mine = [i for i in places["icons"] if i["added"]]
    check("removing the last icon leaves the first where it was, leading where it did",
          len(mine) == 1 and mine[0]["actor"] == first["actor"] and mine[0]["x"] == 4000
          and mine[0]["lead"] and mine[0]["lead"]["scene"] == vale, mine)
    again = worldmod.add_icon(w, p, s, n, 4200, 4000, sprite, vale, 0)
    check("a new icon after a removal takes the freed number", again["actor"] == second["actor"], again)
    worldmod.remove_icon(w, p, s, n, first["actor"])
    worldmod.remove_icon(w, p, s, n, first["actor"])
    check("removing them all puts the tables back", read(overrides) == stock_ov)
    check("and the pause map's markers", read(markers_path) == stock_markers)

    if markers_path.endswith(".c"):
        # Comments and blank lines inside the table, a multi-line comment among
        # them, stay byte for byte through adding and removing icons.
        end = stock_markers.index("    -1")
        noted = (stock_markers[:end] + "    // the editor's rows follow\n\n    /* two\n       lines, with, commas */\n"
                 + stock_markers[end:])
        write(markers_path, noted)
        check("comment lines inside the table aren't rows", worldmod.marker_rows(tmp) == stock_rows)
        one = worldmod.add_icon(w, p, s, n, 4000, 4000, sprite, vale, 0)
        two = worldmod.add_icon(w, p, s, n, 4100, 4000, sprite, vale, 0)
        check("a new icon's marker goes after them", one["marker"] and read(markers_path).startswith(noted[:noted.index("    -1")]))
        worldmod.remove_icon(w, p, s, n, one["actor"])
        worldmod.remove_icon(w, p, s, n, one["actor"])
        check("removing the icons leaves the table's comments as they were", read(markers_path) == noted,
              read(markers_path)[end - 200:])
        write(markers_path, stock_markers)
        check("and the scene tables", read(overrides) == stock_ov)

        # Reset world map puts the markers file back with the world's files, so
        # the rows of icons it takes away don't stay behind. On a scratch git
        # copy of just that file: the world's other files aren't in it.
        rel = os.path.relpath(markers_path, tmp)
        check("Reset world map puts the pause-screen markers back", rel in resetmod.world_files(tmp))
        if layout.WORLD_SETS:
            from gsmap.palettes import Palettes
            pals = {os.path.relpath(Palettes(tmp).file("world:" + k), tmp) for k in layout.WORLD_SETS}
            check("and the world map's colours", pals <= set(resetmod.world_files(tmp)), pals)
        with tempfile.TemporaryDirectory() as rtmp:
            os.makedirs(os.path.dirname(os.path.join(rtmp, rel)))
            write(os.path.join(rtmp, rel), stock_markers)

            def rgit(*args):
                return subprocess.run(["git", "-C", rtmp, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                      capture_output=True, text=True)
            rgit("init", "-q")
            rgit("add", ".")
            rgit("commit", "-qm", "base")
            rbase = rgit("rev-parse", "HEAD").stdout.strip()
            write(os.path.join(rtmp, rel), noted)
            changed = sum(resetmod._restore(rtmp, rbase, f) for f in resetmod.world_files(rtmp))
            check("and gives it back as the game has it", changed == 1 and read(os.path.join(rtmp, rel)) == stock_markers)

    # ---- the atlas layout follows where doors are
    key = atlasmod.layout_key(p, "en")
    grid = bmap.grid_path()
    os.utime(grid, ns=(os.stat(grid).st_atime_ns, os.stat(grid).st_mtime_ns + 10**9))
    check("the atlas is laid out again when a map's squares change", atlasmod.layout_key(p, "en") != key)

# ---- encounter zones
with tempfile.TemporaryDirectory() as etmp:
    copy_files(etmp, (layout.ENCOUNTER_ZONES, layout.ENCOUNTER_RULES, *layout.ENCOUNTER_RULE_NAMES, layout.SCENE_ENCOUNTER_RULES, layout.FORMATIONS, layout.ENEMY_IDS, layout.FLAG_NAMES, "games/tbs/text/en.po"))
    zones_path = os.path.join(etmp, layout.ENCOUNTER_ZONES)
    original = read(zones_path)
    e = enc.Encounters(etmp)

    def split_comment(zone):
        # alchemy d9f01a96fb's formatter broke some zones' monster comment in two
        # with a blank line; a rewritten comment is one paragraph again.
        a, b = enc._entries(original, "gEncounterZones")[zone]
        return re.search(r"//[^\n]*\n\s*\n\s*//", original[a:b]) is not None

    last = max(z for z in e.editable_zones() if not split_comment(z))
    z = e.zones[last]
    groups = [{"formation": f, "weight": wt} for f, wt in zip(z["formations"], z["weights"])]
    e.set_zone(last, 100, [{"formation": groups[0]["formation"], "weight": 255}] * enc.MAX_GROUPS)
    again = enc.Encounters(etmp)
    check("a zone takes the most groups, rate and chance allowed",
          again.zones[last]["rate"] == 100 and again.zones[last]["weights"] == [255] * enc.MAX_GROUPS)
    check("and every other zone keeps its text", [again.zones[i] for i in range(len(again.zones)) if i != last]
          == [enc.Encounters.__new__(enc.Encounters)._zone(original[a:b])
              for i, (a, b) in enumerate(enc._entries(original, "gEncounterZones")) if i != last])
    for what, rate, gs in (("a rate over 100", 101, groups), ("a ninth group", 10, [groups[0]] * 9),
                           ("a chance over 255", 10, [dict(groups[0], weight=256)]), ("no group at all", 10, []),
                           ("a group that doesn't exist", 10, [dict(groups[0], formation=len(e.formations))])):
        refused(f"{what} is refused", lambda: again.set_zone(last, rate, gs))
    again.set_zone(last, z["rate"], groups)
    check("putting it back gives the file back byte for byte", read(zones_path) == original)

    # Braces in comments don't move the zones.
    plain = enc.Encounters(etmp).zones
    write(zones_path, original.replace("    // ENCOUNTER_ZONE_NONE\n", "    // ENCOUNTER_ZONE_NONE {\n    /* } */\n"))
    check("braces in comments don't change the zones", enc.Encounters(etmp).zones == plain)
    write(zones_path, original)

    # A name the editor can't look up would shift every rule after it.
    rules_path = os.path.join(etmp, layout.ENCOUNTER_RULES)
    rules = read(rules_path)
    known = enc.Encounters(etmp).rules
    check("the world's battle rules read as the game has them", len(known) == 32 and known[0]["zone"] == 7, known[:1])
    if "BATTLE_ENVIRONMENT_BEACH" in rules:
        write(rules_path, rules.replace("BATTLE_ENVIRONMENT_BEACH", "BATTLE_ENVIRONMENT_NOWHERE", 1))
    else:
        write(rules_path, rules.replace("1,  4,  -1, 7,", "1,  BATTLE_ENVIRONMENT_NOWHERE,  -1, 7,", 1))
    refused("world battle rules it can't read are said, not misread", lambda: enc.Encounters(etmp))
    write(rules_path, rules)

    # ---- Reset: the world map's zones go back, places' battles stay
    def git(*args):
        subprocess.run(["git", "-C", etmp, *args], capture_output=True, check=True)
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    base = subprocess.run(["git", "-C", etmp, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    e = enc.Encounters(etmp)
    world_zone = min(e.world_zones())
    place_zone = min(z for z in e.editable_zones() if z not in e.world_zones())
    for zid in (world_zone, place_zone):
        zz = e.zones[zid]
        e.set_zone(zid, 50, [{"formation": zz["formations"][0], "weight": 9}])
    check("Reset world puts the world map's zones back", resetmod._restore_zones(etmp, base, e.world_zones()) == 1)
    after = enc.Encounters(etmp)
    check("and leaves the places' battles as they were edited",
          after.zones[world_zone] == enc.Encounters.__new__(enc.Encounters)._zone(
              original[slice(*enc._entries(original, "gEncounterZones")[world_zone])])
          and after.zones[place_zone]["rate"] == 50)

    class FewScenes:
        scenes = [{"id": 1, "name": "SolSanctumCorridor"}, {"id": 2, "name": "SolSanctumReliefs"}]
    zones, shared = resetmod._place_zones(etmp, FewScenes, {2})
    reliefs = {r["zone"] for r in e.scene_rules if r["scene"] == "SolSanctumReliefs"}
    check("a place resets every zone its scenes use", zones == reliefs, zones)
    check("and knows which other places share", shared == reliefs & {
        r["zone"] for r in e.scene_rules if r["scene"] != "SolSanctumReliefs"}, shared)
    check("Reset place puts its own battles back", resetmod._restore_zones(etmp, base, {place_zone}) == 1
          and read(zones_path) == original)

    # An original in an older alchemy's layout isn't put back: it wouldn't build.
    e.set_zone(place_zone, 50, [{"formation": e.zones[place_zone]["formations"][0], "weight": 9}])
    edited = read(zones_path)
    old_layout = original.replace(".formations =", ".enemies =")
    check("zones from an older layout are left as they are",
          enc.restore_zones(etmp, old_layout, {place_zone}) is None and read(zones_path) == edited)
    write(zones_path, original)

# ---- the commit the mod starts from: the pin, not a stale local main
with tempfile.TemporaryDirectory() as gtmp:
    def git(*args):
        return subprocess.run(["git", "-C", gtmp, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q", "-b", "main")
    commits = []
    for name in ("old main", "the pin", "the mod"):
        if name == "the mod":
            git("checkout", "-q", "-b", "mod")
        write(os.path.join(gtmp, "f.txt"), name)
        git("add", ".")
        git("commit", "-qm", name)
        commits.append(git("rev-parse", "HEAD"))
    git("branch", "-f", "main", commits[0])  # a clone's main, never moved on
    import gsmap.setup as setupmod
    real_pin = setupmod.ALCHEMY_PIN
    try:
        setupmod.ALCHEMY_PIN = commits[1]
        check("the mod starts from the pin, not an old main", patch.base_commit(gtmp) == commits[1])
        git("checkout", "-q", commits[0])
        check("a checkout older than the pin starts from itself", patch.base_commit(gtmp) == commits[0])
        git("checkout", "-q", "mod")
        setupmod.ALCHEMY_PIN = "0" * 40
        check("with no pin in the clone, main is the fallback", patch.base_commit(gtmp) == commits[0])
        check("a base chosen at setup comes first", patch.base_commit(gtmp, {"base_commit": "abc"}) == "abc")
    finally:
        setupmod.ALCHEMY_PIN = real_pin

# ---- small helpers -------------------------------------------------------------------
from gsmap.chests import CHEST_CONTROL, placed_codes  # noqa: E402
from gsmap.events import plain_doc  # noqa: E402
from gsmap.sceneedit import EVENTS_END  # noqa: E402
rows = [{"control": CHEST_CONTROL, "trigger": 100, "condition": 1, "value": 0},
        {"control": 3, "trigger": 101, "condition": 2, "value": 0x300005},   # a Psynergy Stone
        {"control": 3, "trigger": 102, "condition": 3, "value": 0x100005},   # a plain search
        {"control": EVENTS_END, "trigger": 0, "condition": 0, "value": 0}]
check("only chests and Psynergy Stones count toward the 10", placed_codes(rows, {100, 101, 102, 103}) == {100, 101})
check("a script's comment loses its code names",
      plain_doc("Walking into the pillar (PushedActor_AdvancePair) pushes it.  More here.") == "Walking into the pillar pushes it.")
check("joined place names are split", plain_doc("At BabiLighthouseStoneDoor, a switch hides.") == "At Babi Lighthouse Stone Door, a switch hides.")
check("a comment that can't be said plainly is left out", plain_doc("Sets FLAG_X when it ends.") == "")


# ---- heights, grids and walking graphs read the same, only faster
from gsmap import grid as gridmod  # noqa: E402
from gsmap import walk as walkmod  # noqa: E402
ch = Project.cell_height
check("a step below level 0 reads its own samples, not the unread third",
      ch([3, -2, -1, 0]) == -8 and ch([8, -3, -1, 0]) == -8)
check("flat, ramp and three-sample heights",
      ch([0, 2, 5, 9]) == 16 and ch([15, 2, 5, 9]) == 16 and ch([1, 2, 4, 0]) == 24 and ch([5, -3, -2, -1]) == -8)
g = gridmod.parse("grid:4x4\tat:1,1\tfill:1c:0:0\nfff fff:30:1 fff\n\n4fff:255 1c\n")
check("a grid reads repeated cells and empty rows as written",
      g.planes["metatile"] == [[0x1c] * 4, [0x1c, 0xfff, 0xfff, 0xfff], [0x1c] * 4, [0x1c, 0x4fff, 0x1c, 0x1c]]
      and g.planes["collision"][1] == [0, 0, 30, 0] and g.planes["shape"][1] == [0, 0, 1, 0]
      and g.planes["collision"][3] == [0, 255, 0, 0]
      and g.to_text() == "grid:4x4\tat:1,1\tfill:1c:0:0\nfff fff:30:1 fff\n\n4fff:255\n")
walk_project = Project(source)
walk_map = walk_project.maps["SolSanctumLunaSolRooms" if "SolSanctumLunaSolRooms" in walk_project.maps else "009"]
first = walkmod.Walk(walk_project, walk_map, [], [])
again = walkmod.Walk(walk_project, walk_map, [], [])
check("a map's walking graph is reused when nothing it reads changed", again.edges is first.edges)
gx, gz = first.grid_cell(first.x0 + 40, first.z0 + 40)
walled = walkmod.Walk(walk_project, walk_map, [], [], [{"plane": "collision", "x": gx, "y": gz, "value": 255}])
check("and made afresh around an unsaved wall", walled.edges is not first.edges
      and walled.edges != first.edges and walled.edges == walkmod.Walk(walk_project, walk_map, [], [], [
          {"plane": "collision", "x": gx, "y": gz, "value": 255}]).edges)


# ---- what a room's own code opens (scene_cells.py)
from gsmap import scene_cells  # noqa: E402
pruned = scene_cells._prune("{ if (sceneId == (s32)&SceneId_A) { a(); } else if (sceneId == (s32)&SceneId_B) { b(); }"
                            " else { c(); } if (GameFlag_Get(1)) { d(); } }", "B")
check("a room keeps only its own branch, and both sides of a story test",
      "b()" in pruned and "a()" not in pruned and "c()" not in pruned and "d()" in pruned, pruned)
changed = walkmod._changed([[1, 2] + [0] * 126] + [[0] * 128 for _ in range(127)],
                           [(0, 0, 1, 1, 1, 0), (1, 0, 1, 1, 0, 1)])
check("a room's cell copies all read from the saved map, whatever their order",
      changed[0][:2] == [1, 1] and changed[1][0] == 2)
cell_scenes, cell_project = Scenes(source), Project(source)
babi = {s["name"]: s for s in cell_scenes.scenes if s["name"] and s["name"].startswith("BabiLighthouse")}
if {"BabiLighthouseEntry", "BabiLighthouseStoneDoor"} <= set(babi):
    ov = cell_scenes.overlay(babi["BabiLighthouseEntry"]["overlay"])
    entry = scene_cells.room_changes(cell_project.tbs, ov, "BabiLighthouseEntry")
    stone = scene_cells.room_changes(cell_project.tbs, ov, "BabiLighthouseStoneDoor")
    entry, stone = [c[:6] for c in entry], [c[:6] for c in stone]
    check("a room follows its own triggers to the cells they change",
          (82, 7, 1, 2, 18, 7) in entry and (81, 14, 4, 1, 17, 14) in stone, (entry, stone))
    check("and not the copies of the other rooms its code serves", (82, 7, 1, 2, 18, 7) not in stone, stone)
check("saving a part to spare ground and copying it back changes nothing",
      scene_cells._through_saves([(23, 34, 13, 3, 0, 34, False), (0, 34, 13, 3, 23, 34, False), (81, 14, 4, 1, 17, 14, False)])
      == [(0, 34, 13, 3, 0, 34, False), (23, 34, 13, 3, 23, 34, False), (81, 14, 4, 1, 17, 14, False)])
venus = next((s for s in cell_scenes.scenes if s["name"] == "AlpineCrossing"), None)
if venus:
    vmap = next(m for m in cell_project.maps.values()
                if venus["layered_row"] in {r["row"] for r in [m.resources] + m.alternates if r})
    vn = Names(source)
    vev = EventEditor(cell_project, cell_scenes, vn).describe(vmap, venus["id"])["events"]
    vent = DoorEditor(cell_project, cell_scenes, vn).entrances(venus["id"])
    vch = scene_cells.room_changes(cell_project.tbs, cell_scenes.overlay(venus["overlay"]), venus["name"])
    plain, opened = walkmod.Walk(cell_project, vmap, vev, vent), walkmod.Walk(cell_project, vmap, vev, vent, changes=vch)
    lost = [w for w in (plain, opened) if any(not w.target_reached(c, h, w.reach, w.standing()) for _, c, h in w.targets())]
    check("what Psynergy or the story opens shows as reached later, not cut off",
          "later" in opened.cells() and plain.reach <= opened.reach and opened.before_reach == plain.reach
          and opened.cells().count("cut") < plain.cells().count("cut") and lost == [plain])
    # A room's empty surroundings are often level floor: what a copy opens
    # stops where the map shows nothing, and at a door or event's square.
    blank = opened._blank(opened.blocks)
    check("and never reaches ground that shows nothing", not any(blank(*pt) for pt in opened.reach - opened.before_reach))


# ---- updating a player's copy (update.py)
from gsmap import update as updatemod  # noqa: E402
E = [0xFF, 0xFF, 0xFF]
check("a place's chests carry over: the new version's, less removed, plus added",
      updatemod.merge_rows([[1, 1, 100], [2, 2, 101], E], [[2, 2, 101], [5, 5, 102], E],
                           [[1, 1, 100], [2, 2, 101], [9, 9, 104], E], E) == [[2, 2, 101], [9, 9, 104], [5, 5, 102], E])
on_branch = subprocess.run(["git", "-C", source, "symbolic-ref", "-q", "HEAD"], capture_output=True).returncode == 0
if on_branch:
    check("a checkout on a branch of its own is never offered an update", updatemod.offer(source) is None)
with tempfile.TemporaryDirectory() as plain:
    check("nor is a folder that isn't a git copy", updatemod.offer(plain) is None)
# Alchemy's history was written anew on 2026-12-02: a copy on the old history
# shares no commit with the pin, and is older by when its commit was made.
with tempfile.TemporaryDirectory() as hist:
    def commit(when, *args):
        env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        subprocess.run(["git", "-C", hist, *args], env=env, capture_output=True, check=True)
        return subprocess.run(["git", "-C", hist, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", "init", "-q", hist], check=True)
    subprocess.run(["git", "-C", hist, "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", hist, "config", "user.name", "t"], check=True)
    old = commit("2026-12-01T00:00:00Z", "commit", "-q", "--allow-empty", "-m", "old history")
    commit("2026-12-02T00:00:00Z", "checkout", "-q", "--orphan", "new")
    pin = commit("2026-12-02T00:00:00Z", "commit", "-q", "--allow-empty", "-m", "new history")
    mine = commit("2026-12-03T00:00:00Z", "commit", "-q", "--allow-empty", "-m", "someone's own, after the pin")
    check("a copy on the old history is older than the pin on the new one", updatemod._older(hist, old, pin) is True)
    check("the pin isn't older than the old history", updatemod._older(hist, pin, old) is False)
    check("a commit after the pin on its own history isn't older", updatemod._older(hist, mine, pin) is False)
    check("a pin not here yet can't be told", updatemod._older(hist, old, "0" * 40) is None)


# ---- the table layout (alchemy 9bf56b6993 and later)
from gsmap import fsio  # noqa: E402
from gsmap import grid as gridmod  # noqa: E402
from gsmap.project import Spots  # noqa: E402
if os.path.exists(os.path.join(source, layout.MAP_LIST)):
    with tempfile.TemporaryDirectory() as tmp:
        p, s, n = fixture(tmp)
        hist = os.path.join(tmp, "history")
        # ags-graphics refuses a grid_actors.tsv with no rows: the last actor
        # painted away takes the file with it, and Undo brings it back.
        lent = {m.grid_path() for m in p.maps.values() if m.folder not in m.grid_path()}
        bare = next(m for m in p.maps.values() if os.path.exists(m.grid_path()) and m.folder in m.grid_path()
                    and m.grid_path() not in lent and len(m.grid_paths()) == 4 and not os.path.exists(m.grid_paths()[3]))
        actors = gridmod.table_paths(bare.grid_path())["grid_actors"]
        block = p.resolved_blocks(bare)[0][0] & 0xFFF
        with fsio.transaction(tmp, hist, "a roof"):
            p.apply_edits(bare, [{"plane": "block", "x": 0, "y": 0, "value": 0x1000 | block}])
        check("a cell given a layer marker adds grid_actors.tsv",
              read(actors) == "column\trow\tlayer\tpriority\n0\t0\t1\t0\n", read(actors) if os.path.exists(actors) else None)
        with fsio.transaction(tmp, hist, "no roof"):
            p.apply_edits(bare, [{"plane": "block", "x": 0, "y": 0, "value": block}])
        check("and painting the last one away removes it, never leaving a header alone", not os.path.exists(actors))
        fsio.undo_last(hist, tmp)
        check("Undo puts the file back", os.path.exists(actors) and read(actors).count("\n") == 2)

        # spots.tsv rows for one edition: only the English ones are edited,
        # each keeping its mark, and the others stay where they were.
        spots = os.path.join(tmp, "spots.tsv")
        text = "column\trow\tsubject\tedition\n1\t1\t100\tja\n2\t2\t101\ten\n3\t3\t102\n4\t4\t103\tde\n"
        write(spots, text)
        t = Spots(spots)
        check("only the English edition's chests are read", [r[:3] for r in t.rows[:-1]] == [[2, 2, 101], [3, 3, 102]], t.rows)
        t.save()
        check("an unchanged list saves byte for byte", read(spots) == text, read(spots))
        t.insert(2, [5, 5, 104])
        t.save()
        check("a chest added where editions differ is English only, the rest in place",
              read(spots) == text.replace("4\t4\t103\tde\n", "4\t4\t103\tde\n5\t5\t104\ten\n"), read(spots))
        t.delete(0)
        t.set(0, 0, 9)
        t.save()
        check("a chest marked English stays English: removing and moving keep the other editions'",
              read(spots) == "column\trow\tsubject\tedition\n1\t1\t100\tja\n9\t3\t102\n4\t4\t103\tde\n5\t5\t104\ten\n",
              read(spots))
        write(spots, "column\trow\tsubject\tedition\n3\t3\t102\n")
        with fsio.transaction(tmp, hist, "the last chest"):
            t = Spots(spots)
            t.delete(0)
            t.save()
        check("the last chest removed takes spots.tsv with it", not os.path.exists(spots))
        fsio.undo_last(hist, tmp)
        check("and Undo brings it back", os.path.exists(spots) and read(spots).endswith("3\t3\t102\n"))

        # Reset of a place drawing another's grid: an actors table the editor
        # made in that other folder goes, as the grid goes back.
        lender = next((m for m in p.maps.values() if m.folder not in m.grid_path()
                       and not os.path.exists(gridmod.table_paths(m.grid_path())["grid_actors"])), None)
        if lender is not None:
            def git(*args):
                return subprocess.run(["git", "-C", tmp, *args], capture_output=True, text=True)
            git("init", "-q")
            git("add", "-A")
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
            base = git("rev-parse", "HEAD").stdout.strip()
            lent = gridmod.table_paths(lender.grid_path())["grid_actors"]
            block = p.resolved_blocks(lender)[0][0] & 0xFFF
            p.apply_edits(lender, [{"plane": "block", "x": 0, "y": 0, "value": 0x1000 | block}])
            made = os.path.exists(lent)
            try:
                resetmod.reset_map(p, s, n, p.maps[lender.number], settings={"base_commit": base})
            except ValueError as e:
                check("Reset of a place drawing another's grid", False, e)
            check("Reset of a place drawing another's grid takes away the actors table the editor made there",
                  made and not os.path.exists(lent) and git("status", "--porcelain", "games").stdout == "",
                  git("status", "--porcelain", "games").stdout)

# A map table that doesn't name its rows' folders (maps.c, with numbered folders):
# the update finds each row's folder as the editor reads the copy.
table_text = read(os.path.join(source, layout.map_table(source)))
if not updatemod._table_folders(table_text):
    u = updatemod.Update.__new__(updatemod.Update)
    u.root = source
    rows = u._rows_by_project()
    check("each map table row's folder is found without folder comments",
          rows and all(rows[r["row"]] == os.path.basename(m.folder) for m in Project(source).maps.values()
                       for r in [m.resources] + m.alternates if r), rows[:5])

print("FAILED" if failed else "all ok")
sys.exit(1 if failed else 0)
