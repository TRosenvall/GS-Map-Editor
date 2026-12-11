"""The Lost Age's world map, battles and walking: the world loads, draws and
saves back byte for byte, edits read back and undo to the same bytes, its
town icons come from gWorldMapPlaces, every battle region and place rule
reads, and a walking graph builds for every place. Writes go to throwaway
copies; the rest is read from the real checkout.

Run: python3 tests/tla_world.py [path/to/built/alchemy]
"""

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from gsmap import layout  # noqa: E402

layout.select("tla")
from gsmap import walk as walkmod  # noqa: E402
from gsmap import world as worldmod  # noqa: E402
from gsmap.encounters import Encounters  # noqa: E402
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


def read(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        return f.read()


def fixture(tmp):
    """games/tla with the files these tests write copied (the world map, its
    places table, the zones, and what the mod writes: its folder, the hook
    and the link script), everything else linked to the checkout."""
    real, mine = os.path.join(source, "games/tla"), os.path.join(tmp, "games/tla")
    os.makedirs(os.path.join(mine, "src/map"))
    os.makedirs(os.path.join(mine, "src/field"))
    for name in os.listdir(real):
        if name == "ld_script.ld":
            shutil.copy(os.path.join(real, name), os.path.join(mine, name))
        elif name != "src":
            os.symlink(os.path.join(real, name), os.path.join(mine, name))
    for name in os.listdir(os.path.join(real, "src")):
        # The hook's file: system/main_routine.c, game/ since alchemy 3a55647bcc.
        if name in ("mod", "system", "game"):
            shutil.copytree(os.path.join(real, "src", name), os.path.join(mine, "src", name), symlinks=True)
        elif name not in ("map", "field"):
            os.symlink(os.path.join(real, "src", name), os.path.join(mine, "src", name))
    for name in os.listdir(os.path.join(real, "src/map")):
        src = os.path.join(real, "src/map", name)
        if name in ("world", "default"):
            shutil.copytree(src, os.path.join(mine, "src/map", name))
        else:
            os.symlink(src, os.path.join(mine, "src/map", name))
    for name in os.listdir(os.path.join(real, "src/field")):
        src = os.path.join(real, "src/field", name)
        if name in ("world_map_places.tsv", "world_map_places.s", "encounter_zones.c"):
            shutil.copy(src, os.path.join(mine, "src/field", name))
        else:
            os.symlink(src, os.path.join(mine, "src/field", name))
    os.symlink(os.path.join(source, "out"), os.path.join(tmp, "out"))


# ---- the world map ----------------------------------------------------------------

w = worldmod.World(source)
blocks_text = read(source, layout.WORLD_BLOCKS)
check("the world is 32 chunks a side, layer 1 at c + 1024", w.chunks == 32 and w.layer1 == 1024 and len(w.rows) == 1024)
check("blocks.tsv saves back byte for byte", worldmod.format_blocks(w.rows) == blocks_text)
check("the cells' tiles are 4 per block", len(w.block_tiles) > 10000 and all(len(b) == 4 for b in w.block_tiles))
check("the walkability bytes are 8 per tile, lower and upper", len(w.attr) == 4096)
missing = sum(w.word(w.chunk_of(cx, cy), 0, 0) is None for cy in range(32) for cx in range(32))
check("chunks the game leaves out read as missing", 0 < missing < 1024, missing)
sets = {w.set_of(word) for _, _, word in w.shown_words()}
check("every graphics set is used somewhere", sets == {"a", "b", "c", "d"}, sets)
icons = worldmod.place_icons(source)
check("town icons are gWorldMapPlaces' rows", len(icons) > 50 and icons[0]["actor"] == 0, len(icons))
check("their sprites are numbers from enum SpriteId", all(ic["sprite"] > 0 for ic in icons))
daila = icons[0]
img = w.render_chunk(daila["x"] // 512, daila["z"] // 512)
check("the chunk under the first icon draws", len(set(img.getdata())) > 50)
check("its walkability draws", w.render_walk(daila["x"] // 512, daila["z"] // 512).size == (256, 256))
check("the region overlay draws",
      w.render_kind(daila["x"] // 512, daila["z"] // 512, worldmod.region_colours()).getbbox() is not None)
word = w.cell(daila["x"] // 32, daila["z"] // 32)[0]
d = w.decode(word)
check("a cell decodes to block, code, region, landing and beach",
      set(d) == {"block", "code", "kind", "landing", "beach"} and d["kind"] == worldmod.region_of(word))
steps = [(gx, gy, (v >> 16) & 0xFF) for gx, gy, v in w.shown_words() if 1 <= (v >> 16) & 0xFF <= 230]
check("some cells carry step codes 1-230", len(steps) > 0, len(steps))
m = worldmod.model()
check("the page is told the world's size and region bits",
      m["chunks"] == 32 and m["region_mask"] == 0x3F and m["encounter_regions"] == 20 and m["can_add_icons"])

with tempfile.TemporaryDirectory() as tmp:
    fixture(tmp)
    tw = worldmod.World(tmp)
    gx, gy = daila["x"] // 32 + 3, daila["z"] // 32 + 3
    before = worldmod.apply_world_edits(tw, [{"gx": gx, "gy": gy, "layer": 0, "block": 1, "kind": 5},
                                             {"gx": gx, "gy": gy, "layer": 1, "block": 2},
                                             {"gx": gx + 1, "gy": gy, "layer": 0, "code": 77}])
    again = worldmod.World(tmp)
    g0, g1 = again.cell(gx, gy)
    check("painted ground, overlay and region read back",
          g0 & 0xFFFF == 1 and worldmod.region_of(g0) == 5 and g1 & 0xFFFF == 2, (g0, g1))
    check("the cell's landing and beach bits stay", g0 >> 30 == before[0]["word"] >> 30)
    check("a step code reads back", (again.cell(gx + 1, gy)[0] >> 16) & 0xFF == 77)
    worldmod.apply_world_edits(again, [dict(b) for b in reversed(before)])
    check("undoing the words gives the file back byte for byte", read(tmp, layout.WORLD_BLOCKS) == blocks_text)
    hole = next((cx, cy) for cy in range(32) for cx in range(32) if tw.word(tw.chunk_of(cx, cy), 0, 0) is None)
    refused("a chunk the game leaves out can't be painted",
            lambda: worldmod.apply_world_edits(worldmod.World(tmp), [{"gx": hole[0] * 16, "gy": hole[1] * 16, "block": 1}]))
    refused("a region past 63 is refused",
            lambda: worldmod.apply_world_edits(worldmod.World(tmp), [{"gx": gx, "gy": gy, "kind": 64}]))
    refused("a cell past the world's edge is refused",
            lambda: worldmod.apply_world_edits(worldmod.World(tmp), [{"gx": 512, "gy": 0, "block": 1}]))
    check("and nothing was written by the refusals", read(tmp, layout.WORLD_BLOCKS) == blocks_text)

    places_text = read(tmp, layout.places_table(tmp))
    worldmod.set_place_position(tmp, 6, icons[6]["x"] + 40, icons[6]["z"] - 8)
    moved = worldmod.place_icons(tmp)[6]
    check("moving an icon rewrites its row's x and z", (moved["x"], moved["z"]) == (icons[6]["x"] + 40, icons[6]["z"] - 8))
    check("and only those", worldmod.place_icons(tmp)[7] == icons[7] and
          places_text.count("\n") == read(tmp, layout.places_table(tmp)).count("\n"))
    worldmod.set_place_position(tmp, 6, icons[6]["x"], icons[6]["z"])
    check("moving it back gives the file back byte for byte", read(tmp, layout.places_table(tmp)) == places_text)

    # ---- new town icons: rows after the ship's, their triggers follow them ------------
    from gsmap.names import Names
    from gsmap.scenes import Scenes
    tp, tsc, tnames = Project(tmp), Scenes(tmp), Names(tmp)
    places_text = read(tmp, layout.places_table(tmp))
    sprites = worldmod.icon_sprites(tp, tsc, tnames)
    check("new icons can use the world map's pictures of places",
          sprites and all(tnames.sprite_name(s["sprite"]) for s in sprites), sprites[:3])
    stock = len(icons)
    one = worldmod.add_icon(tw, tp, tsc, tnames, 10300, 8400, sprites[0]["sprite"], 16, 0)
    two = worldmod.add_icon(tw, tp, tsc, tnames, 10400, 8400, sprites[1]["sprite"], 17, 0)
    check("a new icon goes after the ship's row, with trigger 100 + its row",
          one["actor"] == stock and one["trigger"] == 100 + stock and two["actor"] == stock + 1, (one, two))
    # The map screen marks a new place once it's visited, as the game's own with its picture.
    rows = worldmod.read_places(tmp)
    by_scene = {sc["id"]: sc["name"] for sc in tsc.scenes}
    ok, why = True, []
    for made, scene in ((rows[stock], 16), (rows[stock + 1], 17)):
        own = [r for r in rows[:stock] if r["sprite"] == made["sprite"]]
        marked = any((r["marker"], r["map_marker"]) != ("0", "0") for r in own)
        first = next((r for r in rows[:stock] if r["visit"] == by_scene[scene]), None)
        if marked and first and first["number"] == worldmod.NEW_PLACE:
            # The game sets only the first such row's flag, 120's, which nothing reads.
            good = made["number"] == worldmod.NEW_PLACE and made["visit"] == "never"
        elif marked:
            want_number = first["number"] if first else None
            good = (made["visit"] == by_scene[scene] and made["visit_entrance"] == "-1"
                    and (made["marker"], made["map_marker"]) != ("0", "0")
                    and (made["number"] == want_number if want_number else
                         made["number"] not in {r["number"] for r in rows[:stock]}))
        else:
            good = made["number"] == worldmod.NEW_PLACE and (made["marker"], made["map_marker"]) == ("0", "0")
        ok &= good
        why.append((made["number"], made["marker"], made["map_marker"], made["visit"], marked, first and first["number"]))
    check("a new place is marked on the map screen once visited, as the game's own with its picture", ok, why)
    check("and the two take different numbers unless they share a scene's",
          rows[stock]["number"] != rows[stock + 1]["number"] or rows[stock]["number"] == worldmod.NEW_PLACE
          or rows[stock]["visit"] == rows[stock + 1]["visit"])
    now = worldmod.world_places(tw, tp, tsc, tnames)["icons"]
    check("both are listed as added, leading where they were told",
          [(i["added"], i["lead"] and i["lead"]["scene"]) for i in now[-3:]] == [(False, None), (True, 16), (True, 17)],
          [(i["added"], i["lead"]) for i in now[-3:]])
    check("the original rows are untouched", worldmod.place_icons(tmp)[:stock] == icons)
    check("the English edition's rows only: the last original row is the ship's",
          stock == 81 and icons[-1]["marker"] == worldmod.SHIP_MARKER, stock)
    refused("one of the game's own places can't be removed", lambda: worldmod.remove_icon(tw, tp, tsc, tnames, 5))
    worldmod.remove_icon(tw, tp, tsc, tnames, one["actor"])
    now = worldmod.world_places(tw, tp, tsc, tnames)["icons"]
    check("removing the first moves the second up, its trigger with it",
          len(now) == stock + 1 and now[-1]["lead"] and now[-1]["lead"]["scene"] == 17, now[-1])
    worldmod.remove_icon(tw, tp, tsc, tnames, stock)
    check("removing both gives the places table back byte for byte", read(tmp, layout.places_table(tmp)) == places_text)
    check("and the world map's triggers and exits as they were",
          not worldmod.world_places(tw, tp, tsc, tnames)["icons"][stock:])

    # A scene whose first place row has the shared unvisitable number (120):
    # the game sets that row's flag and stops, so a new place there is unmarked.
    by_name = {sc["name"]: sc["id"] for sc in tsc.scenes}
    venus = by_name.get("VenusLighthouseEntrance")
    enum_of = {v: k for k, v in worldmod._sprite_numbers(tmp).items()}
    marked_sprite = next((sp["sprite"] for sp in sprites if any(
        r["sprite"] == enum_of.get(sp["sprite"]) and (r["marker"], r["map_marker"]) != ("0", "0")
        and r["marker"] != str(worldmod.SHIP_MARKER) for r in rows[:stock])), sprites[0]["sprite"])
    if venus is not None and any(r["visit"] == "VenusLighthouseEntrance" and r["number"] == worldmod.NEW_PLACE
                                 for r in rows[:stock]):
        made = worldmod.add_icon(tw, tp, tsc, tnames, 10300, 8400, marked_sprite, venus, 0)
        row = worldmod.read_places(tmp)[made["actor"]]
        check("a new place where the first row visiting its scene is number 120 is reported unmarked",
              made["marker"] is False and row["number"] == worldmod.NEW_PLACE and row["visit"] == "never"
              and (row["marker"], row["map_marker"]) == ("0", "0"), (made, row))
        worldmod.remove_icon(tw, tp, tsc, tnames, made["actor"])
        check("and removing it gives the table back", read(tmp, layout.places_table(tmp)) == places_text)

    # Changing where an added place leads: its number, markers and visit follow,
    # as a new one leading there would have them; the game's own rows stay.
    made = worldmod.add_icon(tw, tp, tsc, tnames, 10300, 8400, marked_sprite, 16, 0)
    as_added = worldmod.read_places(tmp)[made["actor"]]
    daila_scene = by_name.get("DailaFlooded")
    daila_row = next((r for r in rows[:stock] if r["visit"] == "DailaFlooded"), None)
    if venus is not None:
        got = worldmod.relink_marker(tp, tsc, tnames, made["actor"], venus)
        row = worldmod.read_places(tmp)[made["actor"]]
        check("relinked to a scene number 120 catches, an added place is unmarked",
              got is False and row["number"] == worldmod.NEW_PLACE and row["visit"] == "never"
              and row["visit_entrance"] == "-2", row)
    if daila_scene is not None and daila_row is not None and daila_row["visit_entrance"] == "-1":
        got = worldmod.relink_marker(tp, tsc, tnames, made["actor"], daila_scene)
        row = worldmod.read_places(tmp)[made["actor"]]
        check("relinked to a scene a game's place catches, it shares that place's number",
              got is True and row["number"] == daila_row["number"] and row["visit"] == "DailaFlooded"
              and row["visit_entrance"] == "-1", (got, row))
    worldmod.relink_marker(tp, tsc, tnames, made["actor"], 16)
    row = worldmod.read_places(tmp)[made["actor"]]
    check("relinked back, its row is as adding it there made it",
          {k: row[k] for k in worldmod.PLACE_FIELDS} == {k: as_added[k] for k in worldmod.PLACE_FIELDS}, (row, as_added))
    before_own = read(tmp, layout.places_table(tmp))
    check("the game's own places keep their markers when relinked",
          worldmod.relink_marker(tp, tsc, tnames, 0, 17) is None and read(tmp, layout.places_table(tmp)) == before_own)
    worldmod.remove_icon(tw, tp, tsc, tnames, made["actor"])
    check("removing it gives the places table back byte for byte", read(tmp, layout.places_table(tmp)) == places_text)

    # The rule itself, on rows in memory: a row after the new one's position
    # that visits the scene shares its number, or the new one would catch it first.
    def place(number, visit, entrance="-1", sprite="SPRITE_X", marker="1"):
        return {"number": number, "marker": marker, "map_marker": "0", "sprite": sprite, "visit": visit,
                "visit_entrance": entrance}
    scene_name = by_scene[16]
    mark = worldmod._new_place_marking
    check("no other row visits the scene: a number of its own",
          mark([place("5", "Elsewhere")], tsc, "SPRITE_X", 16)[0] == "119")
    check("an earlier catch-all row with a real number: shared",
          mark([place("7", scene_name)], tsc, "SPRITE_X", 16)[0] == "7")
    check("an earlier catch-all row numbered 120: unmarked",
          mark([place("120", scene_name)], tsc, "SPRITE_X", 16) == (worldmod.NEW_PLACE, "0", "0", "never"))
    check("a later row it would catch first: shares that row's number",
          mark([place("5", "Elsewhere"), place("119", "Elsewhere"), place("9", scene_name)], tsc, "SPRITE_X", 16, at=1)[0] == "9")
    check("earlier rows by different entrances with different numbers: unmarked",
          mark([place("7", scene_name, "0"), place("8", scene_name, "1")], tsc, "SPRITE_X", 16)[3] == "never")

    # ---- battles ---------------------------------------------------------------------
    e = Encounters(tmp)
    zones_text = read(tmp, layout.ENCOUNTER_ZONES)
    regions = e.regions()
    check("every world rule's region reads with its zones", regions and all(r["zones"] for r in regions), len(regions))
    check("the ship's rules are there", any(r["ship"] for r in e.rules))
    check("rule regions are below 20 (cells read region % 20)", all(0 < r["region"] < 20 for r in e.rules))
    check("every zone a rule names exists", all(0 <= r["zone"] < len(e.zones) for r in e.rules + e.scene_rules))
    check("places' rules give a second zone", any(r.get("second") for r in e.scene_rules))
    scenes = {r["scene"] for r in e.scene_rules}
    check("every place with rules lists its battles", all(e.scene_battles(sc) for sc in scenes if any(
        r["zone"] for r in e.scene_rules if r["scene"] == sc)), len(scenes))
    zone = regions[0]["zones"][0]
    groups = [{"formation": g["formation"], "weight": g["weight"]} for g in zone["groups"]]
    check("saving a zone unchanged changes nothing", not e.set_zone(zone["zone"], zone["rate"], groups)
          and read(tmp, layout.ENCOUNTER_ZONES) == zones_text)
    e.set_zone(zone["zone"], zone["rate"] + 5, groups[:2])
    back = Encounters(tmp).zones[zone["zone"]]
    check("a changed zone reads back", back["rate"] == zone["rate"] + 5 and len(back["formations"]) == 2, back)
    noless = next(z for z, v in enumerate(e.zones) if v["rate"] == 0 and v["formations"] and z in e.editable_zones()) \
        if any(v["rate"] == 0 and v["formations"] and z in e.editable_zones() for z, v in enumerate(e.zones)) else None
    if noless is not None:
        f = e.zones[noless]
        e.set_zone(noless, 10, [{"formation": x, "weight": max(1, y)} for x, y in zip(f["formations"], f["weights"])])
        check("a zone written without .rate takes one", Encounters(tmp).zones[noless]["rate"] == 10)

# ---- walking ------------------------------------------------------------------------

idx = [(i * 7) % 3 for i in range(256)]
ok = all(walkmod.height_at([10, 1, 2, 3], x, y, None, idx, "tla") == [1, 2, 3][idx[y + (x << 4)]] << 19 and
         walkmod.height_at([11, 1, 2, 3], x, y, None, idx, "tla") == [1, 2, 3][idx[(y << 4) - x + 15]] << 19
         for x in range(16) for y in range(16))
check("kinds 10 and 11 read the sample table transposed (and mirrored)", ok)
check("kind 14 is a step along x above y 8, sample 2 below",
      [walkmod.height_at([14, 1, 2, 3], x, y, None, idx, "tla") >> 19 for x, y in ((0, 0), (8, 0), (0, 8), (15, 15))] == [1, 2, 3, 3])
check("kind 15 is sample 0 above y 8, a step along x below",
      [walkmod.height_at([15, 1, 2, 3], x, y, None, idx, "tla") >> 19 for x, y in ((0, 0), (8, 0), (0, 8), (15, 15))] == [1, 1, 2, 3])
check("The Broken Seal's kinds 14 and 15 stay flat",
      walkmod.height_at([14, 1, 2, 3], 15, 15, None, idx, "tbs") >> 19 == 1)

p = Project(source)


def entrances(info):
    """The arrival points in the place's entrances.tsv, or the one whose scene it borrows."""
    folder = os.path.dirname(info.path)
    scene = next((line.split("\t")[1] for line in read(folder, "contents.tsv").splitlines()
                  if line.startswith("scene\t")), "")
    if "/" in scene:
        folder = os.path.join(os.path.dirname(folder), scene.split("/")[0])
    path = os.path.join(folder, "entrances.tsv")
    if not os.path.exists(path):
        return []
    rows = [line.split("\t") for line in read(folder, "entrances.tsv").splitlines()[1:] if line.strip()]
    return [{"entrance": int(r[0]), "x": int(r[1]), "z": int(r[2])} for r in rows]


t0 = time.time()
built, broken, reached, kinds = 0, [], 0, set()
for info in p.maps.values():
    try:
        wk = walkmod.Walk(p, info, [], entrances(info))
        cells = wk.cells()
        built += 1
        reached += "good" in cells
        kinds |= {k for moves in wk.edges.values() for _, k in moves}
    except Exception as ex:  # noqa: BLE001 (each place reported)
        broken.append((os.path.basename(info.folder), repr(ex)))
check(f"a walking graph builds for every place ({built} in {time.time() - t0:.0f}s)", not broken, broken[:3])
check("most places have somewhere to stand", reached > built * 0.8, f"{reached} of {built}")
check("hops, climbs and jumps come from the flags", {"hop", "climb", "jump"} <= kinds, kinds)

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
