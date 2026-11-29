"""The Lost Age's scenes: every place's scene tables, events, doors, arrival
points and room cell changes load, a few towns agree with their C, and a
map's own arrival points (entrances.tsv) save back byte for byte.

The saving checks write to the checkout, so give them a copy: they change a
file and put it back.

Run: python3 tests/tla_scenes.py [path/to/alchemy] [--quick]
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from gsmap import layout  # noqa: E402

layout.select("tla")
from gsmap import map_entrances  # noqa: E402
from gsmap.doors import DoorEditor, overlay_sources  # noqa: E402
from gsmap.events import EventEditor  # noqa: E402
from gsmap.getters import tables_for_scene  # noqa: E402
from gsmap.names import Names  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scene_cells import room_changes  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402
from gsmap.walk import Walk  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
root = args[0] if args else os.path.expanduser("~/gs_project/alchemy-port")
quick = "--quick" in sys.argv
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


p, s, n = Project(root), Scenes(root), Names(root)
de, ee = DoorEditor(p, s, n), EventEditor(p, s, n)
by_name = {x["name"]: x for x in s.scenes}

# ---- the scene table and the overlays' sources
check("325 scenes, kinds by name", len(s.scenes) == 325 and by_name["Daila"]["variant"] == 2
      and by_name["WorldMap"]["variant"] == 1, len(s.scenes))
check("Test0 is scene 313 on TestScenes", by_name["Test0"]["id"] == 313)
sources = overlay_sources(p.tbs)
check("every overlay names its C", len(sources) >= 110 and all(sources.values()),
      [k for k, v in sources.items() if not v])
check("Daila Rooms' overlay is daila_rooms.c and what it includes",
      sources["DailaRooms"][0].endswith("scene/daila_rooms.c")
      and any(x.endswith("shared/scene_entrances_default.c") for x in sources["DailaRooms"]))
# Names as this checkout spells them: SGL's since alchemy d9f01a96fb.
SGL = layout.sgl(root)


def nm(old, new):
    return new if SGL else old


check("the getters' order: Scene_PrepareMap at 0x34", s.overlay(by_name["Daila"]["overlay"]).getter_name("prepareMap")
      == nm("Scene_PrepareMap", "scPrepareMap"))
madra = s.overlay(by_name["Madra"]["overlay"])
check("a getter on story flags gives every stage (Madra's triggers)",
      tables_for_scene(p.tbs, madra, "events", "Madra")
      == (["gMadra_TriggersBeforeRaid", "gMadra_TriggersAfterRaid", "gMadra_TriggersOnReturn"] if not SGL
          else ["MadraCuesBeforeRaid", "MadraCuesAfterRaid", "MadraCuesOnReturn"]))
trial = s.overlay(by_name["TrialRoadStages"]["overlay"])
check("a getter returning one of a list of tables gives the list's tables",
      len(tables_for_scene(p.tbs, trial, "events", "TrialRoadStages") or []) == 8)

# ---- every place loads
problems = []
for sc in s.scenes:
    try:
        o = s.overlay(sc["overlay"])
        changes = room_changes(p.tbs, o, sc["name"])
        arrivals = de.entrances(sc["id"])
        info = de.scene_map(sc["id"])
        if info and sc["id"] != 2:  # the world map is the world module's
            d = ee.describe(info, sc["id"])
            ee.regions(sc["id"])
            if not quick:
                Walk(p, info, d["events"], arrivals, (), (), changes)
    except Exception as e:  # noqa: BLE001  any of them failing is the finding
        problems.append(f"{sc['name']}: {type(e).__name__}: {e}")
check("every scene's tables, events, arrival points and cell changes load"
      + ("" if quick else ", and its walk"), not problems, "; ".join(problems[:3]))
problems = []
doors = 0
for key, info in p.maps.items():
    try:
        doors += sum(len(v) for v in de.list(info).values())
    except Exception as e:  # noqa: BLE001
        problems.append(f"{key}: {type(e).__name__}: {e}")
check("every place's doors load", not problems and doors > 1000, "; ".join(problems[:3]) or doors)

# ---- against the C
daila = by_name["Daila"]
arr = {e["entrance"]: e for e in de.entrances(daila["id"])}
check("Daila: arrival 0 is its C row, the rest its map's entrances.tsv",
      arr[0].get("map") is None and arr[1] == {"entrance": 1, "x": 120, "z": 338, "map": True}, arr.get(1))
doors = {d["code"]: d for d in de.list(de.scene_map(daila["id"]))[daila["id"]]}
check("Daila: the sanctuary door leads to Daila Rooms Sanctum, arrival 1",
      doors[7]["scene"] == by_name["DailaRoomsSanctum"]["id"] and doors[7]["entrance"] == 1, doors.get(7))
check("Daila: the south road leads to the World Map", doors[8]["scene"] == 2, doors.get(8))
target = {e["entrance"]: e for e in de.entrances(by_name["DailaRoomsSanctum"]["id"])}
check("Daila Rooms Sanctum's arrival 1 is in its map's table", target[1].get("map") is True)
madra_doors = {d["code"]: d for d in de.list(de.scene_map(by_name["Madra"]["id"]))[by_name["Madra"]["id"]]}
check("Madra: a door to the Catacombs' ladders, arrival 1",
      madra_doors[15]["scene"] == by_name["MadraCatacombsLadders"]["id"] and madra_doors[15]["entrance"] == 1)
ev = ee.describe(de.scene_map(by_name["Madra"]["id"]), by_name["Madra"]["id"], nm("gMadra_TriggersBeforeRaid", "MadraCuesBeforeRaid"))
check("Madra: the people of a stage the tables don't name", ev["people_table"] == nm("gMadra_Placements", "MadraPlacements"))
talk = [e for e in ev["events"] if e["kind"] == "talk" and e["text"]]
check("Madra: people's lines resolve", len(talk) > 5 and talk[0]["text"].startswith("The town elder"),
      talk[0]["text"][:40] if talk else None)
lem = ee.describe(de.scene_map(by_name["Lemuria"]["id"]), by_name["Lemuria"]["id"])
check("Lemuria: gSceneEvents is its events table", lem["symbol"] == nm("gSceneEvents", "SceneCues") and lem["people_table"])
madra_cells = room_changes(p.tbs, madra, "Madra")
check("Madra: sealing the Champa's hole is a cell change", (109, 14, 3, 3, 45, 14, False) in madra_cells
      and (51, 10, 3, 3, 45, 10, "picture") in madra_cells, madra_cells[:4])
eastern = s.overlay(by_name["EasternAlhafra"]["overlay"])
sets = [c for c in room_changes(p.tbs, eastern, "EasternAlhafra") if isinstance(c[6], tuple)]
check("Eastern Alhafra: cells set outright, in its layer's cells", (33, 32, 1, 1, 33, 32, ("set", 2, 0)) in sets, sets[:3])
magma = [x for x in s.scenes if x["name"] and x["name"].startswith("MagmaRockInside")]
at_point = []
for sc in magma:
    info = de.scene_map(sc["id"])
    try:
        points = map_entrances.read_points(info) if info else {}
        at_point += [((q["x"], q["z"]), points.get(q["point"])) for q in ee.describe(info, sc["id"])["people"]
                     if "point" in q] if info else []
    except ValueError:
        pass
check("people standing on a scene point stand where points.tsv says",
      len(at_point) > 50 and all(a == b for a, b in at_point), len(at_point))

# ---- a map's arrival points save back to entrances.tsv
info = de.scene_map(daila["id"])
path = map_entrances.entrances_path(info)
check("Daila's arrival points are in its own entrances.tsv", path and path.endswith("map/daila/entrances.tsv"))
borrowed = [m for m in p.maps.values() if (map_entrances.scene_folder(m) or m.folder) != m.folder]
check("a map borrowing another's scene block reads that one's (empty_map's, mostly)", len(borrowed) > 10 and all(
    os.path.exists(map_entrances.entrances_path(m)) for m in borrowed) and sum(
    map_entrances.scene_folder(m).endswith("empty_map") for m in borrowed) > 10, len(borrowed))
before = open(path, "rb").read()
backup = tempfile.mkdtemp()
shutil.copy(path, backup)
try:
    rows = map_entrances.as_table_rows(map_entrances.read_entrances(info), de.c_entrance_numbers(daila["id"]))
    check("the Scene panel's rows leave out what the C lists, and end", rows[-1]["entrance"] == -1
          and 0 not in [r["entrance"] for r in rows])
    check("saving them unchanged changes nothing", not map_entrances.save_entrances(info, rows)
          and open(path, "rb").read() == before)
    rows[0]["x"] += 16
    check("moving one saves it", map_entrances.save_entrances(info, rows))
    after = open(path, "rb").read().decode().split("\n")
    old = before.decode().split("\n")
    check("only that row's x changed", [i for i, (a, b) in enumerate(zip(old, after)) if a != b] == [1]
          and after[1].split("\t")[1] == str(int(old[1].split("\t")[1]) + 16), after[1])
    check("the arrival point is where it moved to", {e["entrance"]: e for e in de.entrances(daila["id"])}[1]["x"]
          == 120 + 16)
    rows[0]["x"] -= 16
    map_entrances.save_entrances(info, rows)
    check("moving it back gives the file back byte for byte", open(path, "rb").read() == before)
finally:
    shutil.copy(os.path.join(backup, "entrances.tsv"), path)
    shutil.rmtree(backup)

sys.exit(1 if failed else 0)
