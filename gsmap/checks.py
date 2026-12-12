"""Plain-language checks over every map: what would go wrong in the game.

Each issue says what the player would see, where, and what to do about it.
The original game has quirks of its own (doors left over from cut story
stages, codes nothing uses), so every issue is also looked for in the
unmodified game: the scenes' own tables, and the map files as they are in
the commit the mod starts from (patch.base_commit). Issues found there too
are marked "original" and hidden by default; the rest are what your edits
introduced.
"""

import os
import subprocess

from . import layout
from .i18n import tr
from .chests import CHEST_CONTROL, ChestEditor, MARKER_MAX, placed_codes
from .doors import DoorEditor
from .messages import Messages
from .modgen import Overrides, reconcile
from .sceneedit import EVENTS_END
from .tileset import retired_blocks
from .treasure import SPOT_MAX

_STOCK = {}  # (game source root, game) -> keys of the issues the unmodified game has
TEMP_FLAGS = range(0x200, 0x400)  # scene and group temporaries: cleared on entering


def changed_maps(project):
    """Maps whose files differ from the commit the mod starts from (new maps
    included), or None when that can't be told (no git)."""
    from .patch import base_commit
    from .setup import load_settings
    try:
        settings = load_settings()
    except (OSError, ValueError):
        settings = None
    base = base_commit(project.root, settings)
    if not base:
        return None
    try:
        out = subprocess.run(["git", "diff", "--name-only", base, "--", layout.MAPS],
                             cwd=project.root, capture_output=True, text=True, timeout=60)
        untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", layout.MAPS],
                                   cwd=project.root, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    paths = {os.path.join(project.root, p) for p in (out.stdout + untracked.stdout).split()}
    folders = {os.path.dirname(p) for p in paths}
    # A map's tables can live in another map's folder (the test maps draw empty_map's).
    return {n for n, m in project.maps.items()
            if m.folder in folders or {*m.grid_paths(), m.cells_path()} & paths}


class Checker:
    def __init__(self, project, scenes, names):
        self.project, self.scenes, self.names = project, scenes, names
        self._bad_cells = {}  # map number -> _bad_blocks, for one run's two passes
        self._anim_found = {}  # map number -> _anim_problems, the same

    def run(self):
        self._bad_cells, self._anim_found = {}, {}
        for k in ("_stock_tables", "_stock_all", "_stock_doors", "_table_codes"):  # the commit the mod starts from may have moved
            self.__dict__.pop(k, None)
        changed = changed_maps(self.project)
        mine = self._issues(stock=False)
        # What the unmodified game has doesn't change while the editor runs. On a
        # map you've edited it's not consulted (see below), so one pass does.
        at = (self.project.root, layout.GAME)  # one checkout can hold both games
        stock = _STOCK.get(at)
        if stock is None:
            stock = _STOCK[at] = {i["key"] for i in self._issues(stock=True)}
        for i in mine:
            # Original: the unmodified game has it too, on a map we didn't change.
            i["original"] = i["key"] in stock and (changed is None or i.get("map") not in changed)
        order = {"error": 0, "warning": 1, "info": 2}
        mine.sort(key=lambda i: (i["original"], order[i["severity"]], i.get("map") or "", i["message"]))
        return mine

    # ---- all checks, against the mod or the stock tables -------------------------

    def _issues(self, stock):
        p = self.project
        self._stock_pass = stock
        doors = DoorEditor(p, self.scenes, self.names, stock=stock)
        chests = ChestEditor(p, self.scenes, self.names, stock=stock)
        out = []

        def add(severity, kind, info, message, fix, key, cell=None, tool="view", scene=None, place=None):
            out.append({"severity": severity, "kind": kind, "map": info.number if info else None,
                        "place": place or self._place(info), "cell": cell, "tool": tool, "scene": scene,
                        "message": message, "fix": fix, "key": f"{kind}:{info.number if info else ''}:{key}"})

        arrivals = {}

        def arrival_numbers(scene_id):
            if scene_id not in arrivals:
                try:
                    arrivals[scene_id] = {e["entrance"] for e in doors.entrances(scene_id)}
                except (StopIteration, FileNotFoundError, ValueError):
                    arrivals[scene_id] = set()
            return arrivals[scene_id]

        for n, info in sorted(p.maps.items()):
            if not info.resources:
                continue
            try:
                self._check_map(p, info, doors, chests, add, arrival_numbers, out)
            except Exception as e:  # noqa: BLE001  one damaged place mustn't hide the rest
                if not stock:
                    add("error", "map-unreadable", info,
                        tr("This place's files can't be read, so it can't be checked and the game may not build "
                           "({detail}).", detail=f"{os.path.relpath(info.folder, p.root)}: {type(e).__name__}"),
                        tr("Open it and use Reset place, or Undo."), "read")

        out += self._flag_issues(chests, add, stock)
        self._people_issues(doors, add)
        try:
            self._world_issues(add, arrival_numbers, stock)
        except Exception as e:  # noqa: BLE001  a world map that can't be read mustn't hide the rest
            if not stock:
                add("error", "world-unreadable", None,
                    tr("The world map's files can't be read, so it can't be checked ({detail}).",
                       detail=type(e).__name__),
                    tr("Open the world map and use Reset world map, or Undo."), "read", place=tr("World map"))
        if not stock:
            out += self._override_issues(add)
            self._cycle_issues(add)
        return out

    def _check_map(self, p, info, doors, chests, add, arrival_numbers, out):
        try:
            col = p.load_grid(info, "collision").cells
        except FileNotFoundError:
            return
        # Doors
        try:
            by_scene = doors.list(info)
        except (ValueError, FileNotFoundError):
            by_scene = {}
        for sid, ds in by_scene.items():
            sname = self.names.scene_label(sid)
            for d in ds:
                cell = d["cells"][0]
                if d["scene"] is None:
                    add("warning", "door-nowhere", info,
                        tr("A door in {place} leads nowhere: stepping on it does nothing.", place=sname),
                        tr("Link it to a place with the Doors tool, or remove it."),
                        f"{sid}:{d['code']}", cell, "doors", sid)
                elif d.get("fallback"):
                    add("info", "door-fallback", info,
                        tr("A door in {place} has no exit of its own, so the game sends it to {target}, "
                           "arrival point 0, the scene's first exit.", place=sname, target=d["label"]),
                        tr("Give it a destination with the Doors tool if that isn't what you want."),
                        f"{sid}:{d['code']}", cell, "doors", sid)
                elif d["entrance"] not in arrival_numbers(d["scene"]) and arrival_numbers(d["scene"]):
                    add("warning", "door-no-arrival", info,
                        tr("A door in {place} leads to {target}, arrival point {n}, which "
                           "doesn't exist there: the party appears at that place's first arrival point instead.",
                           place=sname, target=d["label"], n=d["entrance"]),
                        tr("Pick an arrival point that exists with the Doors tool."),
                        f"{sid}:{d['code']}", cell, "doors", sid)
        if not doors.stock:
            self._lost_event_issues(info, doors, add)
        # Chests and Psynergy stones
        if chests.treasure():
            self._treasure_issues(chests.treasure(), info, add)
            out += self._block_issues(info, add)
            self._anim_issues(info, add)
            return
        markers = p.markers(info)
        # The limit is per scene: on loading, the game places at most MARKER_MAX
        # of the markers that scene's own events make a chest or a Psynergy
        # Stone (field_sequence_treasure_spots.c). A map holding several houses has a scene per
        # house, each counting only its own.
        codes = {code for _, _, code in markers}
        ov = doors._read_overrides()
        for sid in sorted(doors._map_scene_ids(info)):
            try:
                tables = doors._tables(doors._overlays(info, sid), ov, "events", need=False, scene_ids={sid})
            except (ValueError, FileNotFoundError, StopIteration):
                continue
            for _, name, rows in tables:
                # A chest (SEARCH(SEARCH_CHEST)) or a Psynergy Stone (a plain search
                # finding FIND_PSYNERGY_STONE), as field_sequence_treasure_spots.c tells them.
                placed = placed_codes(rows, codes)
                if len(placed) > MARKER_MAX:
                    add("error", "too-many-chests", info,
                        tr("{place} has {n} chests and stones: the game shows only the first {max}.",
                           place=self.names.scene_label(sid), n=len(placed), max=MARKER_MAX),
                        tr("Remove some with the Chest tool."), f"count:{sid}:{name}", None, "chest", sid)
        listed = {(c["x"], c["z"]): c for c in chests.list(info)}
        for x, z, code in markers:
            if not (0 <= z < len(col) and 0 <= x < len(col[0])) or col[z][x] != code:
                add("error", "chest-locked", info,
                    tr("A chest can't be opened: the ground under it doesn't carry its code."),
                    tr("Remove the chest and add it again with the Chest tool."), f"{x},{z}", [x, z], "chest")
            c = listed.get((x, z))
            if c is not None and c["value"] is None and self._scene_count(info):
                add("warning", "chest-empty", info,
                    tr("A chest spot has nothing defined, so no chest appears there."),
                    tr("Remove it, or add a chest there with the Chest tool."), f"{x},{z}", [x, z], "chest")
            elif c and c["chest"] and c["flag"] in TEMP_FLAGS:
                add("warning", "chest-refills", info,
                    tr("The chest with {contents} uses a temporary flag, so it fills up again "
                       "every time you come back.", contents=c["contents"]),
                    tr("Remove it and add it again: the Chest tool picks a permanent flag."),
                    f"{x},{z}", [x, z], "chest")
        # Blocks
        out += self._block_issues(info, add)
        self._anim_issues(info, add)

    def _lost_event_issues(self, info, doors, add):
        """Doors, signs and steps the mod made whose code no square carries any
        more, in any place loading their events table (painting walkability over
        a sign's square, say): they can't happen. The game's own tables have
        many such rows (one table serves several places), so only rows they
        don't have are looked at. Each is named once, at the first place
        loading its table."""
        from .doors import EVENT_EXIT, EVENT_TOUCH
        from .names import EVENT_SEARCH
        ov = doors._read_overrides()

        def tables(editor, m, sid, o):
            try:
                return editor._tables(editor._overlays(m, sid), o, "events", need=False, scene_ids={sid})
            except (ValueError, FileNotFoundError, StopIteration, KeyError):
                return []
        if "_table_codes" not in self.__dict__:
            # (overlay, table) -> [the codes every place loading it carries (None: can't tell), the first such place]
            self._table_codes = {}
            for n, m in sorted(self.project.maps.items()):
                if not m.resources:
                    continue
                try:
                    codes = set(doors._window_cells(m))
                except (OSError, ValueError):
                    codes = None
                for sid in doors._map_scene_ids(m):
                    for o, name, _ in tables(doors, m, sid, ov):
                        got = self._table_codes.setdefault((o.id, name), [set(), n])
                        got[0] = None if codes is None or got[0] is None else got[0] | codes
        if "_stock_doors" not in self.__dict__:
            self._stock_doors = DoorEditor(self.project, self.scenes, self.names, stock=True)
        stock_doors = self._stock_doors
        stock_ov = stock_doors._read_overrides()  # the game's own tables: none of the mod's
        for sid in sorted(doors._map_scene_ids(info)):
            theirs = {(o.id, name): {(r["trigger"], r["control"], r["value"]) for r in rows}
                      for o, name, rows in tables(stock_doors, info, sid, stock_ov)}
            for o, name, rows in tables(doors, info, sid, ov):
                cells, first = self._table_codes.get((o.id, name), (None, None))
                if cells is None or first != info.number:
                    continue
                said = set()
                for r in rows:
                    if r["control"] == EVENTS_END:
                        break
                    code = r["trigger"]
                    if (r["control"] & 0xF not in (EVENT_EXIT, EVENT_TOUCH, EVENT_SEARCH) or code not in layout.EVENT_CODES
                            or code in cells or code in said
                            or (code, r["control"], r["value"]) in theirs.get((o.id, name), ())):
                        continue
                    said.add(code)
                    add("warning", "event-no-square", info,
                        tr("A door, sign or other event you made in {place} starts from squares with code {code}, "
                           "but no square there has that code any more, so it never happens. Painting walkability "
                           "over its square does this.", place=self.names.scene_label(sid), code=f"{code:02x}"),
                        tr("Add it again with its tool, or remove it in the Events panel. To make a sign solid, "
                           "raise its square with the Height tool instead."),
                        f"{o.id}:{name}:{code}", None, "events", sid)

    def _block_issues(self, info, add):
        # The map files are the same in both passes (only the scene tables
        # differ), so their cells are looked at once per run.
        if info.number not in self._bad_cells:
            self._bad_cells[info.number] = self._bad_blocks(info)
        found = self._bad_cells[info.number]
        if found is None:
            return []
        self._shape_issues(info, add)
        missing, ghost = found
        if missing:
            add("error", "block-missing", info,
                tr("{n} cell(s) use a block this map doesn't have; they draw garbage.", n=len(missing)),
                tr("Paint over them with the Paint tool."), "missing", missing[0], "block")
        if ghost:
            add("error", "block-retired", info,
                tr("{n} cell(s) use a block whose tiles were reused for an imported image; "
                   "they draw the image's pieces instead.", n=len(ghost)),
                tr("Paint over them with the Paint tool."), "retired", ghost[0], "block")
        return []

    def _bad_blocks(self, info):
        """([x, z] of cells using a block the map lacks, of cells using a retired
        one), or None when the map's files aren't there."""
        p = self.project
        try:
            count = len(p.load_metatiles(info).rows)
            retired = retired_blocks(p, info)
            # Kept with the grid until it changes, for the window, block count
            # and retired blocks it was worked out for. Shared: read-only.
            key = ("bad-blocks", tuple(info.bounds), tuple(map(tuple, info.layers)), tuple(info.priority),
                   count, frozenset(retired))
            return p._parsed(info.grid_path(), lambda path: self._scan_blocks(info, count, retired), key=key)
        except FileNotFoundError:
            return None

    def _scan_blocks(self, info, count, retired):
        p = self.project
        blocks = p.resolved_blocks(info)
        missing, ghost = [], []
        for li in range(len(info.layers)):
            if not info.priority[li]:
                continue
            ox, oz = p.layer_origin(info, li)
            bx, bz = info.bounds[0] // 2, info.bounds[1] // 2
            w, h = info.size
            cols = [(ox + bx + x) % 128 for x in range(w)]
            for z in range(h):
                row = blocks[(oz + bz + z) % 128]
                values = [row[c] & 0xFFF for c in cols]
                # Most rows are fine: look at their few distinct blocks first.
                if not values or (max(values) < count and not retired.intersection(values)):
                    continue
                for x, b in enumerate(values):
                    if b >= count:
                        missing.append([x, z])
                    elif b in retired:
                        ghost.append([x, z])
        return missing, ghost

    def _anim_issues(self, info, add):
        """Tile animations that copy tiles the place's sheets don't have (they
        draw garbage), or onto tiles none of its blocks show (they do nothing):
        what's left of a copy from another place whose tiles weren't picked
        again. The files are the same in both passes: looked at once per run."""
        if info.number not in self._anim_found:
            self._anim_found[info.number] = self._anim_problems(info)
        grouped = {}  # (kind, animation) -> its frames, numbered from 1 as the panel shows them
        for kind, anim, frame, _, games in self._anim_found[info.number]:
            # The stock pass runs on today's files: a table shared with a place the mod
            # changed is the same file, so only the game's own copies count there.
            # Nor does a copy reading past a sheet: neither game has one, so it's
            # a sheet the mod made smaller (sheets live outside the place's folder).
            if getattr(self, "_stock_pass", False) and (not games or kind == "anim-no-tiles"):
                continue
            frames = grouped.setdefault((kind, anim), [])
            if frame + 1 not in frames:
                frames.append(frame + 1)
        for (kind, anim), frames in grouped.items():
            which = ", ".join(str(f) for f in frames)
            if kind == "anim-no-tiles":
                add("warning", kind, info,
                    tr("Animation {id} copies tiles this place's tile sheets don't have (frames {frames}): "
                       "it draws garbage.", id=anim, frames=which),
                    tr("Pick its tiles again in the Animations panel."), f"{anim}")
            else:
                add("info", kind, info,
                    tr("Animation {id} draws onto tiles none of this place's blocks show (frames {frames}), "
                       "so it changes nothing you can see.", id=anim, frames=which),
                    tr("Pick where it draws again in the Animations panel, if it should show."), f"{anim}")

    def _anim_problems(self, info):
        """[(kind, animation id, frame index, copy index, whether the game's own
        table has that copy)] for _anim_issues."""
        from .tileanim import SHEET_D, TILES, TileAnimations
        A = TileAnimations(self.project)
        if A.path(info) is None:
            return []
        try:
            d = A.read(info)
            if not d["editable"] or not any(a["frames"] for a in d["animations"]):
                return []
            own, _, sheet_d = A._tiles(info)
        except (OSError, ValueError, KeyError):
            return []
        # Tiles past a sheet's end draw garbage: its size says, without its pixels.
        sizes = [A.sheet_tiles(p) if p else 0 for p in own]
        d_size = A.sheet_tiles(sheet_d) if sheet_d else 0

        def missing(v):
            if v >= SHEET_D:
                return v - SHEET_D >= d_size
            b, t = divmod(512 + v, 512)
            return not 1 <= b <= 3 or t >= sizes[b - 1]
        # The games' own tables draw onto tiles some places sharing them never show
        # (about a third of their copies): only copies the mod made are looked at for that.
        stock = self._stock_copies(A.path(info))
        shown = None
        found = []
        for a in d["animations"]:
            for j, f in enumerate(a["frames"] or []):
                for k, (v, n, dest) in enumerate(f["copies"]):
                    games = stock is None or (v, n, dest) in stock
                    if any(missing(v + i) for i in range(n)):
                        found.append(("anim-no-tiles", a["id"], j, k, games))
                    elif not games:
                        shown = A.shown(info) if shown is None else shown
                        if shown and not any(0 <= dest + i < TILES and dest + i in shown for i in range(n)):
                            found.append(("anim-unseen", a["id"], j, k, False))
        return found

    def _stock_copies(self, path):
        """{(value, count, destination)} of the picture rows the animation
        table at `path` had in the commit the mod starts from, or None when that
        can't be told. A table the mod made (a place given its own, which starts
        as a copy of the one it shared) counts every table's rows as the game's.
        Every place's table is asked of git at once, the first time."""
        from .patch import base_commit, git_show_many
        from .setup import load_settings
        from .tileanim import TileAnimations
        if not hasattr(self, "_stock_tables"):
            try:
                settings = load_settings()
            except (OSError, ValueError):
                settings = None
            base = base_commit(self.project.root, settings)
            A = TileAnimations(self.project)
            paths = {A.path(m) for m in self.project.maps.values() if m.resources}
            self._stock_tables = git_show_many(self.project.root, base, [
                os.path.relpath(p, self.project.root) for p in paths if p]) if base else None
        if self._stock_tables is None or not path:
            return None
        text = self._stock_tables.get(os.path.relpath(path, self.project.root))
        if text is None:
            if "_stock_all" not in self.__dict__:
                self._stock_all = set().union(*(self._picture_rows(t) for t in self._stock_tables.values() if t))
            return self._stock_all
        return self._picture_rows(text)

    @staticmethod
    def _picture_rows(text):
        out = set()
        for line in text.splitlines():
            cells = [c.strip() for c in line.split("\t")]
            if len(cells) >= 5 and cells[1] == "picture":
                try:  # decimal, as TileAnimations reads them
                    out.add((int(cells[2]), int(cells[3]), int(cells[4])))
                except ValueError:
                    pass
        return out

    def _people_issues(self, doors, add):
        """People drawn with a sprite the game doesn't have (a new sprite that
        Undo took back, say): the game reads past its sprite table for them."""
        from .sprites import Sprites
        try:
            sp = Sprites(self.project.root)
            rows = len(sp.rows)
            empty = {s["id"] for s in sp.free_slots()}
        except (OSError, ValueError, KeyError):
            return
        ov = doors._read_overrides()
        seen = set()
        for sc in self.scenes.scenes:
            if not self._overlay_exists(sc["overlay"]):
                continue
            o = self.scenes.overlay(sc["overlay"])
            try:
                tables = doors._tables([o], ov, "placements", need=False, scene_ids={sc["id"]})
            except (ValueError, FileNotFoundError, StopIteration, KeyError):
                continue
            for _, name, table in tables:
                for i, r in enumerate(table):
                    sprite = r.get("sprite")
                    if sprite is None or sprite < 0:
                        break
                    if (sprite < rows and sprite not in empty) or (o.id, name, i) in seen:
                        continue
                    seen.add((o.id, name, i))
                    n = self.project.row_to_map().get(sc.get("layered_row"))
                    info = self.project.maps.get(n)
                    x, z = r.get("x", 0) >> 16, r.get("z", 0) >> 16
                    add("error", "person-no-sprite", info,
                        tr("Someone in {place} is drawn with sprite {n}, which the game doesn't have (any more): "
                           "they show as garbage, or the game stops there.",
                           place=self.names.scene_label(sc["id"]), n=sprite),
                        tr("Give them another sprite in the Events panel, or remove them."),
                        f"{o.id}:{name}:{i}", [x // 16, z // 16] if info else None, "events", sc["id"],
                        place=None if info else self.names.scene_label(sc["id"]))

    def _cycle_issues(self, add):
        """Moving colours on a colour row none of the place's blocks use: they
        turn colours nothing shows."""
        from .cycles import KEY, overlaps
        ov = Overrides(self.project.root)
        stored = ov.data.get(KEY)
        if not isinstance(stored, dict):
            return
        rows_now = {n: i.gmaps_rows() for n, i in self.project.maps.items()}
        for a, b, row, c in overlaps(self.scenes, ov, rows_now):
            info = self.project.maps.get(a)
            add("warning", "cycle-overlap", info,
                tr("{place} and {other} are shown by the same scene, and both their moving colours move colour "
                   "{c} of row {row}: it turns twice as fast, or the two fight over it.",
                   place=self._place(info), other=self._place(self.project.maps.get(b)), c=c, row=row),
                tr("Pick other colours for one of them in the Colours panel."), f"{b}:{row}:{c}")
        for number, entry in sorted(stored.items()):
            info = self.project.maps.get(number)
            if info is None:
                add("info", "cycle-no-place", None,
                    tr("Moving colours are kept for {place}, which isn't in the game source any more: they're "
                       "left out of the game.", place=number),
                    tr("Nothing to do: they come back if the place does."), f"{number}", place=number)
                continue
            # A hand-damaged entry is skipped, as cycles._scene_cycles does.
            if not isinstance(entry, dict) or not isinstance(entry.get("cycles"), list):
                continue
            try:
                used = {e >> 12 for entries in self.project.load_metatiles(info).rows for e in entries}
            except (OSError, ValueError):
                continue
            for c in entry["cycles"]:
                if isinstance(c, dict) and c.get("row") not in used:
                    add("info", "cycle-unused-row", info,
                        tr("Moving colours on colour row {row} change nothing you can see: none of this place's "
                           "blocks use that row.", row=c.get("row")),
                        tr("Pick another row in the Colours panel, or remove them."), f"{c.get('row')}")

    def _shape_issues(self, info, add):
        """A cell's height row must exist: past the table the game reads whatever
        comes next in memory as the ground's height."""
        p = self.project
        try:
            rows = len(p.shape_rows(info))
            cells = p.load_grid(info, "shape").cells
        except FileNotFoundError:
            return
        cols = [x % 128 for x in range(info.bounds[0] // 2, info.bounds[2] // 2)]
        bad = 0
        for z in range(info.bounds[1] // 2, info.bounds[3] // 2):
            row = cells[z % 128]
            values = [row[c] for c in cols]
            if values and max(values) >= rows:
                bad += sum(1 for v in values if v >= rows)
        if bad:
            add("error", "height-missing", info,
                tr("{n} square(s) here use a height this place doesn't have, so the game reads nonsense "
                   "for how high the ground is.", n=bad),
                tr("Repaint them with the Height tool."), "shape", None, "shape")

    def _treasure_issues(self, te, info, add):
        """The Lost Age's: more rows than a scene places, and chests that refill."""
        for kind, what, n, cell in te.issues(info):
            if kind == "too-many-chests":
                add("error", kind, info,
                    tr("{place} has {n} chests and stones: the game shows only the first {max}.",
                       place=self.names.scene_label(what), n=n, max=SPOT_MAX),
                    tr("Remove some with the Chest tool."), f"count:{what}", None, "chest", what)
            else:
                add("warning", "chest-refills", info,
                    tr("The chest with {contents} uses a temporary flag, so it fills up again "
                       "every time you come back.", contents=te._words(what, None)),
                    tr("Remove it and add it again: the Chest tool picks a permanent flag."),
                    f"{cell[0]},{cell[1]}", list(cell), "chest")

    def _flag_issues(self, chests, add, stock):
        """Chests sharing an "opened" flag open together."""
        if chests.treasure():
            te = chests.treasure()
            ids = {name: sid for sid, name, *_ in te.scene_rows() if name}
            for flag, who in te.opened_flags().items():
                if len({(point, contents) for _, point, contents in who}) < 2:
                    continue
                places = sorted({self.names.scene_label(ids[s]) if s in ids else s for s, _, _ in who})
                joined = places[0]
                for other in places[1:]:
                    joined = tr("{list} and {last}", list=joined, last=other)
                add("warning", "chest-shared-flag", None,
                    tr("{n} chests share one \"opened\" flag ({places}): opening one "
                       "makes the others appear opened.", n=len(who), places=joined),
                    tr("Remove the newer chest and add it again: the Chest tool picks a fresh flag."),
                    f"{flag:#x}", place=joined)
            return []
        ov = chests._read_overrides()
        owners = {}  # flag -> {(overlay, trigger)}
        for o in {self.scenes.overlay(s["overlay"]) for s in self.scenes.scenes
                  if self._overlay_exists(s["overlay"])}:
            for _, name, rows in chests._tables([o], ov, "events", need=False) if self._all_editable(o, "events") else []:
                for r in rows:
                    if r["control"] == EVENTS_END:
                        break
                    if r["control"] & 0x1FF == CHEST_CONTROL and r["condition"] >= 0:
                        owners.setdefault(r["condition"], set()).add((o.id, r["trigger"], r["value"]))
        for flag, who in owners.items():
            # The same code and contents under one flag is one chest, on a map
            # two scenes load, not two chests sharing.
            if len({(trigger, value) for _, trigger, value in who}) < 2:
                continue
            places = sorted({self._overlay_place(o) for o, _, _ in who})
            joined = places[0]
            for other in places[1:]:
                joined = tr("{list} and {last}", list=joined, last=other)
            add("warning", "chest-shared-flag", None,
                tr("{n} chests share one \"opened\" flag ({places}): opening one "
                   "makes the others appear opened.", n=len(who), places=joined),
                tr("Remove the newer chest and add it again: the Chest tool picks a fresh flag."),
                f"{flag:#x}", place=joined)
        return []

    def _world_issues(self, add, arrival_numbers, stock):
        """Step spots and town icons on the world map that lead nowhere, or to an
        arrival point their place doesn't have."""
        from . import world as worldmod
        w = worldmod.World(self.project.root)
        places = worldmod.world_places(w, self.project, self.scenes, self.names, stock=stock)
        where = tr("World map")
        things = [(tr("A step spot at {x},{y}", x=s["gx"], y=s["gy"]), s["lead"], f"step:{s['code']}") for s in places["steps"]]
        things += [(tr("The icon for {place}", place=ic["lead"]["label"]) if ic["lead"] and ic["lead"]["label"]
                    else tr("A town icon"), ic["lead"], f"icon:{ic['actor']}") for ic in places["icons"] if ic["x"] or ic["z"]]
        seen = set()
        for what, lead, key in things:
            if not lead or lead.get("scripted") or key in seen:
                continue  # a scene script decides where it leads; a wide spot is said once
            seen.add(key)
            if lead["scene"] is None:
                add("warning", "world-nowhere", None,
                    tr("{what} on the world map leads nowhere: touching it does nothing.", what=what),
                    tr("Link it to a place with the Towns or Step spots tool, or remove it."), key, tool="world", place=where)
            elif lead["entrance"] not in arrival_numbers(lead["scene"]) and arrival_numbers(lead["scene"]):
                add("warning", "world-no-arrival", None,
                    tr("{what} on the world map leads to {target}, arrival point {n}, which doesn't exist there: "
                       "the party appears at that place's first arrival point instead.",
                       what=what, target=lead["label"], n=lead["entrance"]),
                    tr("Pick an arrival point that exists with the Towns or Step spots tool."), key, tool="world", place=where)

    def _override_issues(self, add):
        """Edits kept for scene tables that no longer exist or changed shape."""
        ov = Overrides(self.project.root)
        for t in reconcile(ov, self.scenes):
            add("error", "override-stale", None,
                tr("An edit of yours ({table}) was made for an older version of the game source "
                   "and no longer fits, so it's left out of your game for now.", table=t["symbol"]),
                tr("Redo that edit, or remove it with Revert to original in the Story and scene panel."), t["symbol"])
        for n, text, why in Messages(self.project.root).bad_lines():
            shown = " ".join(text.replace("{page_break}", " ").replace("{end_wait}", "").split())
            add("error", "text-unbuildable", None,
                tr("A line you wrote, “{line}”, can't be built. {why}", line=shown, why=why),
                tr("Change its words in the Events panel, or use Undo."), n)
        return []

    # ---- helpers ---------------------------------------------------------------------

    def _overlay_exists(self, ovl):
        try:
            self.scenes.overlay(ovl)
            return True
        except FileNotFoundError:
            return False

    @staticmethod
    def _all_editable(o, kind):
        return all(t["editable"] for t in o.tables.values() if t["kind"] == kind)

    def _overlay_place(self, ovl):
        sc = next((s for s in self.scenes.scenes if s["overlay"] == ovl), None)
        return self.names.scene_label(sc["id"]) if sc else tr("overlay {n}", n=f"{ovl:#x}")

    def _scene_count(self, info):
        return len(self.scenes.for_rows(info.gmaps_rows()))

    def _place(self, info):
        if info is None:
            return None
        scs = self.scenes.for_rows(info.gmaps_rows())
        return self.names.scene_label(scs[0]["id"]) if scs else tr("map {n}", n=info.number)
