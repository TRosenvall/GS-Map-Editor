"""The Lost Age's treasure: chests, Mimics, Psynergy Stones and hidden finds.

The Broken Seal marks a chest on the map's grid and says what is inside in the
scene's event table (gsmap/chests.py). The Lost Age keeps every scene's
treasure in one table of the main program, gSceneItems in field/scene_items.s:

    scene_items Daila, -1                        a scene's header and its gate flag
    item CONTAINER_CHEST, 100, 0xf3d, ITEM_HERB  kind, scene point, opened flag, contents

and each row stands on a point of the scene's map, a row `id x z` (pixels) of
the map's points.tsv. Field_PlaceTreasureSpots makes a scene's rows actors,
sixteen at most (TREASURE_SPOT_MAX), so a chest needs no cell code and no
event: one row and one point. Actor placements can stand on points too
(ACTOR_PLACEMENT_AT_SCENE_POINT), so a point one of those names is never moved
or removed; a new one is made instead.

The editor writes both files in place, changing only the lines it must: other
rows, their comments, and the Japanese edition's points_ja.tsv stay as they
are. A spot is shown once per point; when several scenes load the map (story
variants), an added chest goes into each of them, and edits follow it there.
"""

import json
import os
import re
import subprocess

from . import fsio, layout
from .i18n import tr
from .project import read_rows
from .scenes import _macro_rows, enum_values, map_numbers

# enum ContainerKind (field_sequence_internal.h); the rest are examine targets
# (EXAMINE_JAR...), something hidden that Reveal makes sparkle.
CHEST, MIMIC, STONE, GROUND, TABLET, POND = 128, 129, 130, 131, 132, 133
KIND_NAMES = {CHEST: "CONTAINER_CHEST", MIMIC: "CONTAINER_MIMIC", STONE: "CONTAINER_PSYNERGY_STONE",
              GROUND: "CONTAINER_GROUND", TABLET: "CONTAINER_STONE_TABLET", POND: "CONTAINER_POND"}
SPOT_MAX = 16  # TREASURE_SPOT_MAX
COINS = 0x8000  # CONTAINER_COINS
FIRST_TABLET_SUMMON = "SUMMON_ZAGAN"  # enum SummonId: the Djinn's summons come before it
MIMIC_COUNT = 9  # MIMIC_KANDOREAN_TEMPLE .. MIMIC_MARS_LIGHTHOUSE
FIND_ITEM, FIND_COINS, FIND_STONE, FIND_MIMIC = 0x100000, 0x200000, 0x300000, 0x500000  # as chests.py words them
TEMP_FLAGS = range(0x200, 0x400)  # scene and area flags: cleared on entering
AREA_TEMP_FIRST = 0x300
POINT_IDS = list(range(110, 128)) + list(range(100, 110)) + list(range(41, 100))  # a point id is read as s8
END_LINE = re.compile(r"\s*\.2byte\s+0\s*,\s*0\b")
HEADER = re.compile(r"(\s*scene_items\s+)(\w+)(\s*,\s*)(\S+)(\s*(?:@.*)?)$")
ROW = re.compile(r"(\s*item\s+)([^,@]+?)\s*,\s*([^,@]+?)\s*,\s*([^,@]+?)\s*,\s*([^@]+?)(\s*(?:@.*)?)$")


def _base(root):
    from .patch import base_commit
    from .setup import load_settings
    try:
        settings = load_settings()
    except (OSError, ValueError):
        settings = None
    return base_commit(root, settings)


def _git_show(root, rel, base=None):
    base = base or _base(root)
    if not base:
        return None
    p = subprocess.run(["git", "-C", root, "show", f"{base}:{rel}"], capture_output=True)
    return p.stdout.decode("utf-8") if p.returncode == 0 else None


class ItemsFile:
    """field/scene_items.s as lines; edits touch only the lines they must."""

    def __init__(self, text, path=None):
        self.path = path
        self.lines = text.split("\n")
        self._parse()

    def _parse(self):
        self.blocks, self.end = [], None
        start = next((i for i, l in enumerate(self.lines) if l.strip() in ("gSceneItems:", "SceneItems:")), None)
        if start is None:
            raise ValueError(tr("this version of the game source keeps its chests differently; the editor needs updating for it"))
        for i in range(start + 1, len(self.lines)):
            line = self.lines[i]
            h = HEADER.match(line)
            if h:
                self.blocks.append({"scene": h.group(2), "flag": h.group(4), "line": i, "rows": []})
                continue
            r = ROW.match(line)
            if r and self.blocks:
                self.blocks[-1]["rows"].append({"line": i, "kind": r.group(2), "point": r.group(3),
                                                "flag": r.group(4), "contents": r.group(5)})
                continue
            if END_LINE.match(line):
                self.end = i
                break
        if self.end is None:
            raise ValueError(tr("this version of the game source keeps its chests differently; the editor needs updating for it"))

    def text(self):
        return "\n".join(self.lines)

    def save(self):
        fsio.atomic_write(self.path, self.text())

    def blocks_of(self, scene):
        return [b for b in self.blocks if b["scene"] == scene]

    def set_row(self, line, kind, point, flag, contents):
        r = ROW.match(self.lines[line])
        self.lines[line] = f"{r.group(1)}{kind}, {point}, {flag}, {contents}{r.group(6)}"
        self._parse()

    def add_row(self, scene, kind, point, flag, contents):
        """After the scene's last row: in its first block with no gate flag, else
        its first; a scene with none gets a block before the end."""
        line = f"\titem {kind}, {point}, {flag}, {contents}"
        blocks = self.blocks_of(scene)
        if blocks:
            b = next((b for b in blocks if b["flag"] == "-1"), blocks[0])
            at = (b["rows"][-1]["line"] if b["rows"] else b["line"]) + 1
            self.lines[at:at] = [line]
        else:
            self.lines[self.end:self.end] = [f"\tscene_items {scene}, -1", line]
        self._parse()

    def delete_row(self, line):
        """A row goes; so does its scene's header once nothing is left under it
        but the header itself, as before the editor added the first."""
        block = next(b for b in self.blocks if any(r["line"] == line for r in b["rows"]))
        del self.lines[line]
        if len(block["rows"]) == 1 and line == block["line"] + 1 and block["flag"] == "-1":
            nxt = self.lines[block["line"] + 1] if block["line"] + 1 < len(self.lines) else ""
            if HEADER.match(nxt) or END_LINE.match(nxt):
                del self.lines[block["line"]]
        self._parse()


class PointsFile:
    """A map's points.tsv, `id x z`: rows edited in place, the rest kept."""

    def __init__(self, path, text=None):
        self.path = path
        if text is None:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.lines = text.split("\n")
        self.header = self.lines[0].split("\t")

    def points(self):
        out = {}
        for line in self.lines[1:]:
            cells = line.split("\t")
            if len(cells) >= 3 and cells[0].lstrip("-").isdigit():
                out.setdefault(int(cells[0]), (int(cells[1]), int(cells[2])))
        return out

    def _index(self, pid):
        return next(i for i, line in enumerate(self.lines) if i and line.split("\t")[0] == str(pid))

    def set(self, pid, x, z):
        i = self._index(pid)
        cells = self.lines[i].split("\t")
        cells[1:3] = [str(x), str(z)]
        self.lines[i] = "\t".join(cells)

    def add(self, pid, x, z):
        """In id order, before the trailing newline."""
        at = len(self.lines) - (1 if self.lines[-1] == "" else 0)
        for i, line in enumerate(self.lines[1:], 1):
            first = line.split("\t")[0]
            if first.lstrip("-").isdigit() and int(first) > pid:
                at = i
                break
        self.lines[at:at] = ["\t".join([str(pid), str(x), str(z)] + [""] * (len(self.header) - 3))]

    def delete(self, pid):
        del self.lines[self._index(pid)]

    def save(self):
        fsio.atomic_write(self.path, "\n".join(self.lines))


class Symbols:
    """Values of the names scene_items.s writes: kinds, items, flags, Mimics,
    summons; and the item names to write back."""

    def __init__(self, root, items_text):
        def read(rel):
            try:
                with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
                    return f.read()
            except OSError:
                return ""
        self.values = {}
        for rel in layout.TREASURE_ENUMS:
            text = read(rel)
            for name in re.findall(r"enum\s+(\w+)\s*\{", text):
                self.values.update(enum_values(text, name))
            # CONTAINER_COINS is a #define since alchemy 3a55647bcc, an enum member before.
            for name, v in re.findall(r"^#define\s+(CONTAINER_\w+)\s+(0[xX][0-9a-fA-F]+|\d+)\s*(?:$|/)", text, re.M):
                self.values.setdefault(name, int(v, 0))
        items = enum_values(read(layout.ITEM_NAMES), "ItemId")
        self.values.update(items)
        self.item_token = {}
        for name, v in items.items():
            self.item_token.setdefault(v, name)
        from .names import flag_values
        self.values.update(flag_values(read(layout.FLAG_NAMES), made_up=False))
        for name, v in re.findall(r"\.equiv\s+(\w+)\s*,\s*([^\n@]+)", items_text):
            got = self.eval(v.strip())
            if got is not None:
                self.values[name] = got
        self.mimic_token = {v: n for n, v in self.values.items() if n.startswith("MIMIC_")}

    def eval(self, text):
        """`CONTAINER_COINS + 3`, `0xf04`, `-1`, `ITEM_HERB` -> a number, or None."""
        total = 0
        for part in re.split(r"\+", text):
            part = part.strip()
            if re.fullmatch(r"-?(0[xX][0-9a-fA-F]+|\d+)", part):
                total += int(part, 0)
            elif part.startswith("1 << ") and part[5:].strip().isdigit():
                total += 1 << int(part[5:])
            elif part in self.values:
                total += self.values[part]
            else:
                return None
        return total


def _free_chest_flags():
    with open(os.path.join(os.path.dirname(__file__), "data", layout.FREE_CHEST_FLAGS), encoding="utf-8") as f:
        return json.load(f)["free_chest_flags"]


def derive_free_chest_flags(root):
    """The flags the editor may give a new chest: those of 0xe00 to 0xfff (the
    range gSceneItems' opened flags are in) that nothing in the game's source
    names: no row of gSceneItems, no FLAG_ in flags.h (ranges between a _FIRST
    and _LAST included) and no number written anywhere. What made
    data/flags_tla.json; the editor also skips any a row uses since."""
    src = os.path.join(root, layout.GAME_DIR)
    used = set()
    for folder, _, files in os.walk(src):
        for name in files:
            if name.endswith((".c", ".h", ".s", ".inc", ".S", ".tsv")):
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                    text = f.read()
                used |= {int(v, 0) for v in re.findall(r"\b(0[xX][0-9a-fA-F]+)\b", text)}
    with open(os.path.join(root, layout.FLAG_NAMES), encoding="utf-8") as f:
        defines = dict(re.findall(r"^#define\s+(FLAG_\w+)\s+(0[xX][0-9a-fA-F]+|\d+)", f.read(), re.M))
    for name, v in defines.items():
        used.add(int(v, 0))
        if name.endswith("_FIRST") and name[:-6] + "_LAST" in defines:
            used |= set(range(int(v, 0), int(defines[name[:-6] + "_LAST"], 0) + 1))
    return [f for f in range(0xE00, 0x1000) if f not in used]


class TreasureEditor:
    """Chests and the rest of The Lost Age's treasure for the Chest tool, in
    the shape gsmap.chests.ChestEditor answers for The Broken Seal."""

    def __init__(self, project, names, stock=False):
        self.project, self.names, self.stock = project, names, stock
        self.root = project.root
        # The unmodified game's files (stock): the commit the mod starts from and
        # what it holds don't change while one editor (one check) uses them, and
        # asking git again for every place made a check of every map take a minute.
        self._base, self._shown = None, {}
        self._scene_rows = self._symbols = None  # (key, value) kept while their files stay the same

    # ---- reading ------------------------------------------------------------------

    def _text(self, rel):
        if self.stock:
            if self._base is None:
                self._base = _base(self.root) or ""
                if self._base:
                    from .patch import git_show_many
                    # Every file a check of every map asks for, in one go.
                    paths = set()
                    for m in self.project.maps.values():
                        try:
                            paths.add(self.points_path(m))
                        except (OSError, ValueError):
                            pass  # asked for (and answered) one by one below, if at all
                    wanted = [layout.SCENE_ITEMS] + [os.path.relpath(p, self.root) for p in paths if p]
                    self._shown.update(git_show_many(self.root, self._base, wanted) or {})
            if rel not in self._shown:
                self._shown[rel] = _git_show(self.root, rel, self._base) if self._base else None
            shown = self._shown[rel]
            if shown is not None:
                return shown
        with open(os.path.join(self.root, rel), encoding="utf-8") as f:
            return f.read()

    def items(self):
        return ItemsFile(self._text(layout.SCENE_ITEMS), os.path.join(self.root, layout.SCENE_ITEMS))

    def symbols(self, items):
        # The names it reads besides (enums, items, flags) are the game's own headers,
        # which the editor doesn't change: the same items text gives the same symbols.
        text = items.text()
        if self._symbols is None or self._symbols[0] != text:
            self._symbols = (text, Symbols(self.root, text))
        return self._symbols[1]

    def scene_rows(self):
        """[(id, name, overlay, area, map row)] of gScenes, in order."""
        path = os.path.join(self.root, layout.scene_table(self.root))
        key = []
        for p in (path, os.path.join(self.root, layout.map_table(self.root))):  # the scenes, and the maps they name
            try:
                st = os.stat(p)
                key.append((st.st_mtime_ns, st.st_size))
            except OSError:
                key.append(None)
        if self._scene_rows is None or self._scene_rows[0] != key:
            self._scene_rows = (key, self._read_scene_rows(path))
        return list(self._scene_rows[1])

    def _read_scene_rows(self, path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        maps = map_numbers(self.root)
        out = []
        for i, args in enumerate(_macro_rows(text, "scene")):
            args = args + [""] * (5 - len(args))
            out.append((i, args[0], args[1], args[2], maps.get(args[4])))
        return out

    def map_scenes(self, info):
        """The named scenes that load this map: their rows of gSceneItems are its treasure."""
        rows = info.gmaps_rows()
        return [s for s in self.scene_rows() if s[1] and s[4] in rows]

    def points_path(self, info):
        """The points.tsv this map's scene block (contents.tsv) names: its own,
        or another map's it borrows."""
        _, contents = read_rows(os.path.join(info.folder, "contents.tsv"))
        for block, file, *_ in contents:
            if block == "scene" and file:
                packed = os.path.join(self.project.root, layout.MAPS, file) if "/" in file \
                    else os.path.join(info.folder, file)
                folder, name = os.path.split(packed)
                stem = name.split(".")[0]
                return os.path.join(folder, "points" + stem[len("scene"):] + ".tsv")
        return None

    def points(self, info):
        path = self.points_path(info)
        if not path or not os.path.exists(path):
            return None
        rel = os.path.relpath(path, self.root)
        return PointsFile(path, self._text(rel))

    def point_users(self, path):
        """Maps whose scenes read their points from this file."""
        return sorted(n for n, m in self.project.maps.items() if m.tables_layout() and self.points_path(m) == path)

    def editable(self, info):
        path = self.points_path(info)
        if path and os.path.dirname(path) != info.folder:
            return bool(self.map_scenes(info))  # it gets its own copy on the first edit
        return bool(path and os.path.exists(path) and len(self.point_users(path)) == 1 and self.map_scenes(info))

    def _overlay_sources(self, overlay):
        """The C files linked into an overlay (overlay.ld's block for it, as
        gsmap.doors reads it), relative to the checkout."""
        from .doors import overlay_sources
        found = (overlay_sources(os.path.join(self.root, layout.SRC)) or {}).get(overlay, [])
        return sorted({os.path.relpath(p, self.root) for p in found})

    def actor_points(self, info):
        """Point ids actor placements of this map's scenes' overlays stand on."""
        ids = set()
        for overlay in {s[2] for s in self.map_scenes(info)}:
            for rel in self._overlay_sources(overlay):
                try:
                    with open(os.path.join(self.root, rel), encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except OSError:
                    continue
                for row in re.findall(r"\{([^{}]*ACTOR_PLACEMENT_AT_SCENE_POINT[^{}]*)\}", text):
                    cells = [c.strip() for c in row.split(",")]
                    if len(cells) > 3 and re.fullmatch(r"\d+", cells[3]):
                        ids.add(int(cells[3]))
        return ids

    def _cell(self, info, x, z):
        """A point's pixels -> its 128x128 grid cell, as the field counts them."""
        ox, oz = self.project.layer_origin(info, 0)
        return (ox + (x >> 4)) % 128, (oz + (z >> 4)) % 128

    def _pixels(self, info, cx, cz):
        ox, oz = self.project.layer_origin(info, 0)
        return ((cx - ox) % 128) * 16 + 8, ((cz - oz) % 128) * 16 + 8

    def spots(self, info, items=None, pts=None):
        """[{scene, line, kind, point, flag, contents, values..}] for this map's scenes."""
        items = items or self.items()
        sym = self.symbols(items)
        out = []
        for sid, name, *_ in self.map_scenes(info):
            for b in items.blocks_of(name):
                for r in b["rows"]:
                    out.append(dict(r, scene=sid, scene_name=name, gate=b["flag"],
                                    k=sym.eval(r["kind"]), p=sym.eval(r["point"]),
                                    f=sym.eval(r["flag"]), c=sym.eval(r["contents"])))
        return out, sym

    def markers(self, info):
        """[{index, x, z, id}] like the cell markers of The Broken Seal: one per
        point a row of this map's scenes stands on, id being the point."""
        pts = self.points(info)
        if pts is None:
            return []
        where = pts.points()
        spots, _ = self.spots(info)
        out, seen = [], set()
        for s in spots:
            if s["p"] in where and s["p"] not in seen:
                seen.add(s["p"])
                x, z = self._cell(info, *where[s["p"]])
                out.append({"index": len(out), "x": x, "z": z, "id": s["p"]})
        return out

    def _value(self, s):
        """A row's contents as chests.py's FIND_* words them (what the page draws)."""
        k, c = s["k"], s["c"]
        if k == STONE:
            return FIND_STONE
        if k == MIMIC:
            return FIND_MIMIC | (c or 0)
        if k == TABLET or c is None:
            return None
        if c & COINS:
            return FIND_COINS | (c & 0x7FFF)
        return FIND_ITEM | c if c else None

    def summons(self):
        """[{id, name}]: the summons a tablet can teach, each named after its
        token (SUMMON_MOLOCH: Moloch). enum SummonId lists the Djinn's summons
        first; tablets teach those from SUMMON_ZAGAN on."""
        try:
            with open(os.path.join(self.root, layout.SUMMON_NAMES), encoding="utf-8") as f:
                values = enum_values(f.read(), "SummonId")
        except (OSError, TypeError):
            return []
        first = values.get(FIRST_TABLET_SUMMON, 0)
        return sorted(({"id": v, "name": n[len("SUMMON_"):].replace("_", " ").title()}
                       for n, v in values.items() if n.startswith("SUMMON_") and v >= first), key=lambda r: r["id"])

    def _summon_name(self, n):
        return next((r["name"] for r in self.summons() if r["id"] == n), str(n))

    def _words(self, s, sym):
        k, c = s["k"], s["c"]
        if k == TABLET:
            return tr("a summon tablet ({summon})", summon=self._summon_name(c)) if c is not None else tr("a stone tablet")
        value = self._value(s)
        if value is not None:
            return self.names.find_value(value)
        return s["contents"]

    def list(self, info):
        pts = self.points(info)
        if pts is None:
            return []
        where = pts.points()
        spots, sym = self.spots(info)
        out, seen = [], set()
        for s in spots:
            if s["p"] not in where or s["p"] in seen:
                continue
            seen.add(s["p"])
            x, z = self._cell(info, *where[s["p"]])
            value = self._value(s)
            stone = s["k"] == STONE
            out.append({"x": x, "z": z, "code": s["p"], "point": s["p"], "kind": s["kind"],
                        "chest": not stone and value is not None, "stone": stone,
                        "mimic": s["k"] == MIMIC, "flag": s["f"], "value": value,
                        "tablet": s["c"] if s["k"] == TABLET else None,
                        "contents": self._words(s, sym),
                        "scenes": sorted({t["scene"] for t in spots if t["p"] == s["p"]})})
        return out

    # ---- choosing flags and points --------------------------------------------------------

    def _used_flags(self, items, sym):
        return {sym.eval(r["flag"]) for b in items.blocks for r in b["rows"]}

    def _chest_flag(self, items, sym):
        used = self._used_flags(items, sym)
        flag = next((f for f in _free_chest_flags() if f not in used), None)
        if flag is None:
            raise ValueError(tr("The game has no room for more chests."))
        return f"{flag:#x}"

    def _stone_flag(self, items, sym):
        """An area flag no row and no scene names: the stone comes back once the
        party has left the area, as the game's own stones do."""
        used = self._used_flags(items, sym)
        # An area flag's number, as each version spells it: FLAG_AREA_TEMP_05, or
        # since alchemy 3a55647bcc FLAG_AREA_TEMP(0x05) in C and
        # FLAG_AREA_TEMP_FIRST + 0x05 in assembly.
        spelled = re.compile(r"FLAG_AREA_TEMP(?:_([0-9A-F]{2})\b|\((0[xX][0-9a-fA-F]+|\d+)\)|_FIRST\s*\+\s*(0[xX][0-9a-fA-F]+|\d+))")

        def numbers(text):
            return {int(m.group(1), 16) if m.group(1) else int(m.group(2) or m.group(3), 0) for m in spelled.finditer(text)}
        with open(os.path.join(self.root, layout.FLAG_NAMES), encoding="utf-8") as f:
            text = f.read()
        old = re.search(r"^#define\s+FLAG_AREA_TEMP_00\b", text, re.M) is not None
        named = numbers("\n".join(re.findall(r"^#define\s+FLAG_\w+\s+(FLAG_AREA_TEMP\S*)", text, re.M)))
        for folder in layout.SCENE_SOURCES:
            top = os.path.join(self.root, folder)
            for name in os.listdir(top) if os.path.isdir(top) else []:
                if name.endswith(".c"):
                    with open(os.path.join(top, name), encoding="utf-8", errors="replace") as f:
                        named |= numbers(f.read())
        for n in range(0xFF, -1, -1):
            if AREA_TEMP_FIRST + n not in used and n not in named:
                return f"FLAG_AREA_TEMP_{n:02X}" if old else f"FLAG_AREA_TEMP_FIRST + {n:#04x}"
        raise ValueError(tr("The game has no room for more chests."))

    def _new_point(self, info, pts, items, sym):
        taken = set(pts.points()) | self.actor_points(info)
        for s in self.spots(info, items)[0]:
            taken.add(s["p"])
        pid = next((p for p in POINT_IDS if p not in taken), None)
        if pid is None:
            raise ValueError(tr("This place has no room for more chests."))
        return pid

    # ---- actions ------------------------------------------------------------------------

    def own_scene_tables(self, info):
        """Give a map that borrows another's scene tables (the test rooms read
        empty_map's) copies of its own: points, entrances and bounds, which
        the build packs into its own scene.scene.lz once contents.tsv names it.
        Nothing changes for a map that has its own. Returns the points path."""
        path = self.points_path(info)
        if not path or os.path.dirname(path) == info.folder:
            return path
        borrowed = os.path.dirname(path)
        stem = os.path.basename(path)[len("points"):-len(".tsv")]
        for table in ("points", "entrances", "bounds"):
            source = os.path.join(borrowed, f"{table}{stem}.tsv")
            with open(source, "rb") as f:
                fsio.atomic_write(os.path.join(info.folder, f"{table}{stem}.tsv"), f.read())
        contents = os.path.join(info.folder, "contents.tsv")
        with open(contents, encoding="utf-8") as f:
            lines = f.read().split("\n")
        rel = os.path.relpath(os.path.join(borrowed, f"scene{stem}.scene.lz"), os.path.join(self.root, layout.MAPS))
        for i, line in enumerate(lines):
            cells = line.split("\t")
            if len(cells) > 1 and cells[0] == "scene" and cells[1] == rel:
                cells[1] = f"scene{stem}.scene.lz"
                lines[i] = "\t".join(cells)
        fsio.atomic_write(contents, "\n".join(lines))
        return self.points_path(info)

    def _check_editable(self, info):
        if not self.map_scenes(info):
            raise ValueError(tr("no scene uses this map"))
        self.own_scene_tables(info)
        path = self.points_path(info)
        users = self.point_users(path) if path else []
        if not path or not os.path.exists(path) or len(users) != 1:
            raise ValueError(tr("{file} is shared by maps {maps}; not editable yet",
                                file=os.path.basename(path or "points.tsv"), maps=", ".join(users)))

    def _check_cell(self, info, x, z, spots, where, moving=None):
        if not (0 <= x < 128 and 0 <= z < 128):
            raise ValueError(tr("that cell is outside the map"))
        for s in spots:
            if s["p"] in where and s["p"] != moving and self._cell(info, *where[s["p"]]) == (x, z):
                raise ValueError(tr("that cell already holds a chest or stone"))
        here = self.project.load_grid(info, "collision").cells[z][x]
        if here in layout.EVENT_CODES or here in layout.SEARCH_CODES:
            raise ValueError(tr("Something already happens on that square (a door or an event). Pick another."))
        if here == layout.WALL_CODE:
            raise ValueError(tr("This square is a wall, so they'd stand inside it."))

    def _contents(self, contents, sym, kind_was=None, mimic_was=None):
        """{"item"}, {"coins"}, {"stone"} or {"mimic"} -> (kind or None to keep, contents token)."""
        if contents.get("stone") is True:
            return STONE, "0"
        if "summon" in contents:
            # A summon tablet: its contents and its flag are both the summon
            # (Summon_LearnFar teaches it, and the flag hides the tablet after:
            # a second tablet for one summon is gone once either is read).
            n = int(contents["summon"])
            token = next((t for t, v in sym.values.items() if t.startswith("SUMMON_") and v == n), None)
            if token is None or n < sym.values.get(FIRST_TABLET_SUMMON, 0):
                raise ValueError(tr("pick a summon"))
            return TABLET, token
        if "mimic" in contents:
            n = contents["mimic"]
            n = mimic_was if n is True or n is None else int(n)
            n = 0 if n is None else n
            if not 0 <= n < MIMIC_COUNT:
                raise ValueError(tr("say what the chest holds: an item or coins, or make it a Psynergy Stone"))
            return MIMIC, sym.mimic_token.get(n, str(n))
        if "item" in contents:
            item = int(contents["item"])
            if item not in self.names.items or not 1 <= item < COINS:
                raise ValueError(tr("pick an item"))
            return None, sym.item_token.get(item, str(item))
        if "coins" in contents:
            coins = contents["coins"]
            if isinstance(coins, float) and coins != int(coins):
                raise ValueError(tr("coins must be a whole number"))
            n = int(coins)
            if not 1 <= n < COINS:
                raise ValueError(tr("coins must be between 1 and 65535"))
            return None, f"CONTAINER_COINS + {n}"
        raise ValueError(tr("say what the chest holds: an item or coins, or make it a Psynergy Stone"))

    def add(self, info, x, z, contents):
        self._check_editable(info)
        items, pts = self.items(), self.points(info)
        sym = self.symbols(items)
        spots, _ = self.spots(info, items)
        where = pts.points()
        self._check_cell(info, x, z, spots, where)
        kind, token = self._contents(contents, sym)
        kind = kind or CHEST
        scenes = self.map_scenes(info)
        for sid, name, *_ in scenes:
            if sum(len(b["rows"]) for b in items.blocks_of(name)) >= SPOT_MAX:
                raise ValueError(tr("A place can hold at most {n} chests and Psynergy Stones.", n=SPOT_MAX))
        pid = self._new_point(info, pts, items, sym)
        flag = token if kind == TABLET else self._stone_flag(items, sym) if kind == STONE else self._chest_flag(items, sym)
        for sid, name, *_ in scenes:
            items.add_row(name, KIND_NAMES[kind], pid, flag, token)
        pts.add(pid, *self._pixels(info, x, z))
        pts.save()
        items.save()
        s = {"k": kind, "c": sym.eval(token)}
        return {"code": pid, "flag": sym.eval(flag), "contents": self._words(s, sym), "was": None}

    def _at(self, info, x, z, items):
        pts = self.points(info)
        where = pts.points() if pts else {}
        spots, sym = self.spots(info, items)
        mine = [s for s in spots if s["p"] in where and self._cell(info, *where[s["p"]]) == (x, z)]
        if not mine:
            raise ValueError(tr("no chest or stone there"))
        pid = mine[0]["p"]
        return pts, [s for s in spots if s["p"] == pid], sym

    def set_contents(self, info, x, z, contents):
        items = self.items()
        pts, rows, sym = self._at(info, x, z, items)
        first = rows[0]
        mimic_was = first["c"] if first["k"] == MIMIC else None
        kind, token = self._contents(contents, sym, first["k"], mimic_was)
        # Chests, Mimics, stones and summon tablets turn into one another; a
        # jar, barrel, pond or buried find can hold something else but can't
        # become one of those.
        own = (CHEST, MIMIC, STONE, TABLET)
        if first["k"] is None or (kind is not None and first["k"] not in own):
            raise ValueError(tr("This one is controlled by the story, so it can't be changed here."))
        if kind is not None:
            new_kind = kind
        else:
            new_kind = CHEST if first["k"] in (STONE, MIMIC, TABLET) else first["k"]
        flag = None
        if new_kind == TABLET:
            flag = token  # the summon is its flag too
        elif new_kind == STONE and first["k"] != STONE:
            flag = self._stone_flag(items, sym)
        elif new_kind != STONE and first["k"] in (STONE, TABLET):
            flag = self._chest_flag(items, sym)
        for r in rows:  # set_row keeps every line where it is
            # A kind with no name of ours (a jar's) is spelled as the first row spells it.
            name = r["kind"] if new_kind == r["k"] else KIND_NAMES.get(new_kind, first["kind"])
            items.set_row(r["line"], name,
                          r["point"], flag or r["flag"], token)
        items.save()
        return {"code": first["p"], "contents": self._words({"k": new_kind, "c": sym.eval(token)}, sym)}

    def remove(self, info, x, z):
        self._check_editable(info)
        items = self.items()
        pts, rows, sym = self._at(info, x, z, items)
        pid = rows[0]["p"]
        for line in sorted((r["line"] for r in rows), reverse=True):
            items.delete_row(line)
        items.save()
        if pid not in self.actor_points(info):
            pts.delete(pid)
            pts.save()
        return {"code": pid, "restored": None}

    def move(self, info, ops):
        """Marker moves from the page ({index, x, z} of markers()): the point
        moves, or, where an actor stands on it too, the rows take a new one.
        Returns the files written."""
        self._check_editable(info)
        items, pts = self.items(), self.points(info)
        sym = self.symbols(items)
        markers = self.markers(info)
        actors = self.actor_points(info)
        changed_items = False
        for op in ops:
            i = int(op["index"])
            mk = next((m for m in markers if m["index"] == i), None)
            if mk is None:
                raise ValueError(f"no marker #{i}")
            x, z = int(op["x"]), int(op["z"])
            if (x, z) == (mk["x"], mk["z"]):
                continue
            spots, _ = self.spots(info, items)
            self._check_cell(info, x, z, spots, pts.points(), moving=mk["id"])
            px, pz = self._pixels(info, x, z)
            if mk["id"] in actors:
                pid = self._new_point(info, pts, items, sym)
                pts.add(pid, px, pz)
                for s in sorted((s for s in spots if s["p"] == mk["id"]), key=lambda s: -s["line"]):
                    items.set_row(s["line"], s["kind"], pid, s["flag"], s["contents"])
                changed_items = True
            else:
                pts.set(mk["id"], px, pz)
        pts.save()
        saved = [pts.path]
        if changed_items:
            items.save()
            saved.append(items.path)
        return saved

    # ---- checks and reset ---------------------------------------------------------------

    def issues(self, info):
        """[(kind, words, key, cell)] of what goes wrong with this map's treasure."""
        pts = self.points(info)
        where = pts.points() if pts else {}
        spots, sym = self.spots(info)
        out = []
        for sid, name, *_ in self.map_scenes(info):
            n = sum(1 for s in spots if s["scene"] == sid)
            if n > SPOT_MAX:
                out.append(("too-many-chests", sid, n, None))
        for s in spots:
            if s["k"] in (CHEST, MIMIC, GROUND) and s["f"] in TEMP_FLAGS and s["p"] in where:
                out.append(("chest-refills", s, None, self._cell(info, *where[s["p"]])))
        return out

    def opened_flags(self):
        """{flag: {(scene name, point, contents)}} of chests, over the whole table."""
        items = self.items()
        sym = self.symbols(items)
        owners = {}
        for b in items.blocks:
            for r in b["rows"]:
                k, f = sym.eval(r["kind"]), sym.eval(r["flag"])
                if k in (CHEST, MIMIC, GROUND) and f is not None and f >= 0 and f not in TEMP_FLAGS:
                    owners.setdefault(f, set()).add((b["scene"], r["point"], r["contents"]))
        return owners


def restore_scenes(root, original_text, scene_names):
    """Put these scenes' rows of gSceneItems back as `original_text` has them,
    every other scene's left as it is. True if that changed the file."""
    path = os.path.join(root, layout.SCENE_ITEMS)
    with open(path, encoding="utf-8") as f:
        now = ItemsFile(f.read(), path)
    before = ItemsFile(original_text)
    names = set(scene_names)
    old = now.text()
    for b in reversed(now.blocks):  # take this map's blocks out
        if b["scene"] in names:
            last = b["rows"][-1]["line"] if b["rows"] else b["line"]
            del now.lines[b["line"]:last + 1]
    now._parse()
    for b in before.blocks:  # and put the original's back, where the original had them
        if b["scene"] not in names:
            continue
        last = b["rows"][-1]["line"] if b["rows"] else b["line"]
        lines = before.lines[b["line"]:last + 1]
        prev = [p for p in before.blocks if p["line"] < b["line"]]
        anchor = next((q for q in reversed(prev) if now.blocks_of(q["scene"])), None)
        if anchor is None:
            at = next(i for i, l in enumerate(now.lines) if l.strip() == "gSceneItems:") + 1
        else:
            nb = now.blocks_of(anchor["scene"])[-1]
            at = (nb["rows"][-1]["line"] if nb["rows"] else nb["line"]) + 1
        now.lines[at:at] = lines
        now._parse()
    if now.text() == old:
        return False
    now.save()
    return True
