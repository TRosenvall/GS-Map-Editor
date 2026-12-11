"""The Broken Seal's field maps as alchemy stores them.

Facts this relies on, each checked against alchemy's engine source or by
rendering (see README.md):

- A map is a folder games/tbs/src/map/<dir>: header.tsv, layers.tsv and
  contents.tsv (which tables it uses, possibly another map's), its grid
  (grid_picture.tsv and the others, gsmap/grid.py), cell_tiles.tsv,
  shapes.tsv and spots.tsv (its chests); map/maps.tsv lists the folders.
  Before 2026-11-25 it was map.inc (map.s before 2026-11-17) holding the
  header and the chests as `treasure_spot` lines, with map.txt and
  cell_pictures.tsv. The header gives the map bounds and the layer origins in 8 px tile units, three BG priorities
  (0 = layer off) and three BG char bases (16 KiB blocks).
- Each layer's cells start at (x/2, y/2) in the 128x128 cell grid.
- A cell's low 12 bits pick a block (a cell picture). 0xfff marks the map's next
  unique block: at load the k-th 0xfff cell, row-major over the whole
  128x128 grid, becomes block k with its top nibble kept
  (field/map_grid_convert.s). The placeholder count always
  equals the number of rows in cell_tiles.tsv (cell_pictures.tsv before).
- A cell picture is 2x2 GBA text-BG entries: tile 10 bits, hflip 0x400,
  vflip 0x800, palette in the top 4 bits.
- Absolute tile = char_base*512 + (entry & 0x3ff); char block 1..3 hold the
  three tile sheets the map's gMaps row names; block 0 is window tiles.
- map/resources.s (gMaps) names each map's resources: header, palette,
  char blocks 1-3, and sheet D (tile animation source). Before 2026-11-25,
  map/resources.c (map/maps.c before 2026-11-17) gave them as positions in
  the expanded resource directory counted from Field_EmptyMap (Field_Map001
  before 2026-11-17).
- Layer windows wrap at 128 cells.
"""

import collections
import contextlib
import copy
import glob
import os
import re

from PIL import Image

from . import fsio, layout, palfile
from .fsio import atomic_write
from .i18n import tr
from . import grid as gridmod
from . import table as tablemod

EDITION = "TBS_EDITION_EN"
TABLE_EDITION = "en"  # a table row for one edition names it in its "edition" column
EMPTY = 0xFFF
# A cell's shape is one byte, and the game reads the table as four bytes a row
# into Ram_MapGridShapes, with the tileset animation 0x1000 bytes on (field_map_grid.c).
SHAPE_MAX = 256
SHEETS_KEPT = 96  # tile sheets kept in colour (Project._sheet_rgba): three sheets of a map's every palette row, twice
# Every value a cell holding a placeholder can have (cells are 16 bits): a
# quick test of whether a grid row holds any.
_PLACEHOLDERS = frozenset((top << 12) | EMPTY for top in range(16))
# Shape kinds whose height function reads all three samples (field/field_terrain.c);
# the others read one or two.
_THREE_SAMPLES = frozenset((5, 6, 10, 11, 12, 13))


def shape_row(raw):
    """A height row the editor made, [kind, s0, s1, s2] with signed or unsigned
    samples, as the table's four bytes; ValueError for anything the game can't read."""
    if (not isinstance(raw, (list, tuple)) or len(raw) != 4
            or not all(isinstance(n, int) and not isinstance(n, bool) and -128 <= n <= 255 for n in raw)
            or not 0 <= raw[0] <= 15):
        raise ValueError(f"shape {raw!r} isn't one the game can read")
    return [n & 0xFF for n in raw]


INTERNATIONAL = 1  # EDITION_INTERNATIONAL for the English edition


def resolve_asset(games_root, path):
    """Absolute path of an .incbin or grid-index path, in any of alchemy's
    conventions: repository-relative ("games/<game>/src/map/..."), the older
    shared folder ("common/map/..."), or relative to the game's src."""
    if path.startswith("games/"):
        return os.path.join(os.path.dirname(games_root), path)
    if path.startswith("common/"):
        return os.path.join(games_root, "common/src", path[len("common/"):])
    return os.path.join(games_root, layout.GAME, "src", path)


def _kept_lines(text, defined):
    """(line number, line) of the lines of an assembly file `defined` selects.

    Understands .ifdef/.ifndef on edition symbols and .ifeq/.ifne on
    EDITION_INTERNATIONAL; any other .if (e.g. inside a macro body) keeps
    both branches, which is harmless because macro bodies are not parsed.
    """
    if ".if" not in text:  # most files: every line is kept
        return list(enumerate(text.split("\n")))
    out, stack = [], []
    for number, line in enumerate(text.split("\n")):
        s = line.strip()
        m = re.match(r"\.(ifdef|ifndef)\s+(\w+)", s)
        if m:
            cond = (m.group(2) in defined) == (m.group(1) == "ifdef")
            stack.append([cond, cond, True])
            continue
        m = re.match(r"\.(ifeq|ifne)\s+EDITION_INTERNATIONAL\b", s)
        if m:
            cond = (INTERNATIONAL == 0) == (m.group(1) == "ifeq")
            stack.append([cond, cond, True])
            continue
        if re.match(r"\.if\w*\b", s):
            stack.append([True, True, False])
            continue
        if s == ".else":
            top = stack[-1]
            if top[2]:
                top[0] = not top[1]
            continue
        if s == ".endif":
            stack.pop()
            continue
        if all(t[0] for t in stack):
            out.append((number, line))
    return out


ASSEMBLY = (".s", ".S", ".inc")  # map.inc since 2026-11-17


def _assembly_files(top):
    """The assembly files under top, hidden folders and files skipped: one
    walk of the tree, in the order three recursive globs listed them."""
    found = {ext: [] for ext in ASSEMBLY}
    for folder, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            ext = os.path.splitext(name)[1]
            if ext in found and not name.startswith("."):
                found[ext].append(os.path.join(folder, name))
    return [path for ext in ASSEMBLY for path in found[ext]]


_KEPT = {}  # map.inc path -> ((mtime, size), its English edition's lines); a map is opened often


def _kept_file_lines(path):
    """_kept_lines of a file for the English edition, read again only when the
    file changes. Shared: treat the list as read-only."""
    st = os.stat(path)
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _KEPT.get(path)
    if hit is None or hit[0] != stamp:
        with open(path, encoding="utf-8") as f:
            hit = _KEPT[path] = (stamp, _kept_lines(f.read(), {EDITION}))
    return hit[1]


def _field_label(name):
    """A map's label from its name in the resource directory: numbered maps are
    Field_Map009, named ones Field_Altin (alchemy named most maps on 2026-11-13)."""
    return f"Field_Map{name}" if name.isdigit() else f"Field_{name}"


def _label_key(label, family):
    """What a label names after its family: Field_Vale and FieldVale (since
    alchemy d9f01a96fb labels drop the underscore) are both Vale."""
    if label and label.startswith(family + "_"):
        return label[len(family) + 1:]
    if label and label.startswith(family) and label[len(family):][:1].isupper():
        return label[len(family):]
    return None


def _preprocess(text, defined):
    return "\n".join(line for _, line in _kept_lines(text, defined))


def _stamp(path, needed=True):
    """(mtime, size) of a file, to tell when it changes; None when it's missing
    and not `needed` (a missing needed file raises FileNotFoundError)."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        if needed:
            raise
        return None
    return st.st_mtime_ns, st.st_size


def _load_shared_grid(path):
    return gridmod.load(path, shared=True)


class DirectoryError(Exception):
    """The resource directory isn't laid out as expected (see gsmap/preflight.py)."""


class Markers:
    """A map's chests and Psynergy stones before 2026-11-25: the
    `treasure_spot` lines of its map.inc (map.s before 2026-11-17), in the
    English edition's branch. Rows are [x, z, code], the last being the 0xff
    end row, so they read like a table; save() rewrites only those lines,
    leaving other editions' branches alone."""

    END = [0xFF, 0xFF, 0xFF]

    def __init__(self, path):
        self.path = path
        lines = self._lines()
        self.rows = [[int(v, 0) for v in line.split(None, 1)[1].split(",")]
                     for _, line in lines if line.strip().startswith("treasure_spot ")]
        self.rows.append(list(self.END))

    def _lines(self):
        """The list's lines, label excluded, end line included."""
        kept = _kept_file_lines(self.path)
        start = next(i for i, (_, line) in enumerate(kept) if re.match(r"\.LField_\w*_MARKERS:", line.strip()))
        out = []
        for number, line in kept[start + 1:]:
            out.append((number, line))
            if line.strip() == "treasure_spots_end":
                return out
        raise ValueError(f"{self.path}: no treasure_spots_end after the markers label")

    def set(self, row, col, value):
        self.rows[row][col] = value

    def insert(self, index, values):
        self.rows.insert(index, list(values))

    def delete(self, index):
        del self.rows[index]

    def save(self):
        text = open(self.path, encoding="utf-8").read().split("\n")
        numbers = [number for number, _ in self._lines()]
        new = [f"\ttreasure_spot {x}, {z}, {code}" for x, z, code in self.rows if [x, z, code] != self.END]
        new.append("\ttreasure_spots_end")
        text[numbers[0]:numbers[-1] + 1] = new
        atomic_write(self.path, "\n".join(text))


def read_rows(path):
    """A table's header and the rows the English edition reads, each padded
    to the header's width."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    header = lines[0].split("\t")
    ed = header.index("edition") if "edition" in header else None
    rows = []
    for line in lines[1:]:
        if not line:
            continue
        cells = line.split("\t")
        cells += [""] * (len(header) - len(cells))
        if ed is None or cells[ed] in ("", TABLE_EDITION):
            rows.append(cells)
    return header, rows


def camel(folder):
    """vale_plaza -> ValePlaza: how alchemy names a folder's labels."""
    return "".join(w[:1].upper() + w[1:] for w in folder.split("_"))


def _norm(label):
    """A label as compared with a folder's name: McCoyPalace and mccoy_palace agree."""
    return label.replace("_", "").lower()


# contents.tsv names the packed file a block is built from; its source table
# sits beside it: map_es.grid.lz -> grid_picture_es.tsv, shapes.table.lz ->
# shapes.tsv, cell_tiles.delta1.lz -> cell_tiles.tsv.
# The cell pictures' block is metatile_tiles since alchemy d9f01a96fb (cell_tiles before).
CONTENT_KINDS = {"metatile_tiles": "CELL_PICTURES", "cell_tiles": "CELL_PICTURES", "shapes": "SHAPES", "grid": "GRID",
                 "animation": "ANIMATION", "blend": "BLEND", "shape_grid": "SHAPE_GRID"}


def _content_source(path, kind):
    folder, name = os.path.split(path)
    stem = name.split(".")[0]
    if kind == "GRID":
        return os.path.join(folder, "grid_picture" + stem[len("map"):] + ".tsv")
    return os.path.join(folder, stem + ".tsv")


class Spots:
    """A map's chests and Psynergy stones in the table layout: spots.tsv,
    `column row subject edition`, read as Markers reads treasure_spot lines.
    The rows the English edition reads are edited, each keeping its edition
    mark; rows for another edition stay as they are, where they are. A map
    with none has no file, and saving none removes it."""

    END = [0xFF, 0xFF, 0xFF]
    HEADER = "column\trow\tsubject\tedition"

    def __init__(self, path):
        self.path = path
        self.rows, self._tags, self._other = [], [], []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                lines = [line for line in f.read().split("\n")[1:] if line]
            for line in lines:
                cells = line.split("\t")
                if len(cells) > 3 and cells[3] not in ("", TABLE_EDITION):
                    self._other.append((len(self.rows), line))  # before the English row it preceded
                else:
                    self.rows.append([int(v) for v in cells[:3]])
                    self._tags.append(cells[3:])  # [], [""] or ["en"], written back as read
        self.rows.append(list(self.END))

    def set(self, row, col, value):
        self.rows[row][col] = value

    def insert(self, index, values):
        self.rows.insert(index, list(values))
        # Where other editions have rows of their own, a new chest is English
        # only, as the old map files' English branch was.
        self._tags.insert(index, [TABLE_EDITION] if self._other else [])
        self._other = [(at + (at > index), line) for at, line in self._other]

    def delete(self, index):
        del self.rows[index]
        if index < len(self._tags):
            del self._tags[index]
        self._other = [(at - (at > index), line) for at, line in self._other]

    def save(self):
        mine = [r for r in self.rows if r != self.END]
        tags = self._tags + [[]] * (len(mine) - len(self._tags))
        lines = []
        for i, ((x, z, code), tag) in enumerate(zip(mine, tags)):
            lines += [line for at, line in self._other if at == i]
            lines.append("\t".join([str(x), str(z), str(code)] + tag))
        lines += [line for at, line in self._other if at >= len(mine)]
        if not lines:
            if os.path.exists(self.path):
                fsio.remove(self.path)  # through the transaction, so Undo brings it back
            return
        atomic_write(self.path, "\n".join([self.HEADER] + lines) + "\n")


class MapInfo:
    @classmethod
    def from_tables(cls, number, folder, maps_dir, games_root):
        """A map in the table layout (since 2026-11-25), from its folder."""
        info = cls.__new__(cls)
        info.number, info.folder, info.games_root = number, folder, games_root
        info.path = os.path.join(folder, layout.MAP_HEADER)
        info._frame_stamp = None
        info.read_frame()
        info.sources, info.spots = {}, None
        _, contents = read_rows(os.path.join(folder, "contents.tsv"))
        for block, file, *_ in contents:
            if block == "markers":
                info.spots = os.path.join(folder, "spots.tsv")
            elif block in CONTENT_KINDS and file:
                # FOLDER/FILE is another map's table
                packed = os.path.join(maps_dir, file) if "/" in file else os.path.join(folder, file)
                info.sources[CONTENT_KINDS[block]] = _content_source(packed, CONTENT_KINDS[block])
        grid, shape_grid = info.sources.get("GRID"), info.sources.get("SHAPE_GRID")
        if grid and shape_grid and os.path.dirname(shape_grid) != os.path.dirname(grid):
            gridmod.SHAPE_GRIDS[grid] = shape_grid  # borrowed apart from the grid (The Lost Age)
        info.tileset = info.palette = info.resources = None
        info.alternates = []
        return info

    def __init__(self, number, folder, map_s, games_root):
        self.number = number  # "009"
        self.folder = folder  # absolute path of map dir
        self.games_root = games_root
        self.spots = None  # the chests are in map_s
        text = _preprocess(map_s, {EDITION})
        # A table may come from another map's folder:
        # `.LField_Map172_GRID:` then `.incbin "games/tbs/src/map/empty_map/map.grid.lz"`.
        self.sources = {}
        for kind, path in re.findall(
            r"^\.LField_\w*?_(CELL_PICTURES|SHAPES|GRID|ANIMATION|BLEND):\s*\n\s*\.incbin\s+\"([^\"]+)\"", text, re.M
        ):
            full = resolve_asset(games_root, path)
            stem = os.path.basename(full).split(".")[0]
            self.sources[kind] = os.path.join(os.path.dirname(full), stem + (".txt" if kind == "GRID" else ".tsv"))
        h = re.search(r"map_header ([^\n]+)", text)
        vals = [int(v, 0) for v in h.group(1).split(",")]
        self.bounds = vals[0:4]  # left, top, right, bottom (tile units)
        self.priority = vals[4:7]
        self.char_base = vals[7:10]
        self.layers = [
            [int(v, 0) for v in m.split(",")]
            for m in re.findall(r"map_layer ([^\n]+)", text)
        ][:3]
        self.tileset = None  # display name of the char block 1 tile set
        self.palette = None  # display name when a recolour palette is used
        self.resources = None  # from gMaps, see Project._read_directory
        self.alternates = []  # further gMaps rows naming this map

    def read_frame(self):
        """The header's bounds, priorities and char bases and the layers'
        offsets (table layout), again when header.tsv or layers.tsv changed:
        a place resized, or the resize undone. True if they were read."""
        if not self.tables_layout():
            return False
        layers_path = os.path.join(self.folder, "layers.tsv")
        stamp = tuple(_stamp(p) for p in (self.path, layers_path))
        if stamp == getattr(self, "_frame_stamp", None):
            return False
        _, header = read_rows(self.path)
        vals = [int(v) for v in header[0][:12]]
        self.bounds, self.priority, self.char_base = vals[0:4], vals[4:7], vals[7:10]
        _, layers = read_rows(layers_path)
        self.layers = [[int(v) for v in r[:8]] for r in layers][:3]
        self._frame_stamp = stamp
        return True

    @property
    def size(self):
        """Visible size in metatiles (16 px)."""
        left, top, right, bottom = self.bounds
        return (right - left) // 2, (bottom - top) // 2

    def gmaps_rows(self):
        """The rows of gMaps that name this map."""
        return {r["row"] for r in [self.resources] + self.alternates if r}

    def source(self, kind, default_name):
        """Source file of a table (CELL_PICTURES, SHAPES, GRID, ...)."""
        return self.sources.get(kind, os.path.join(self.folder, default_name))

    def tables_layout(self):
        """Whether this map is in the table layout (since 2026-11-25)."""
        return getattr(self, "path", "").endswith(layout.MAP_HEADER)

    def cells_path(self):
        """The cell pictures table (cell_tiles.tsv, or cell_pictures.tsv before
        2026-11-25), possibly in another map's folder."""
        if not self.tables_layout():
            return self.source("CELL_PICTURES", "cell_pictures.tsv")
        named = "metatile_tiles.tsv"  # since d9f01a96fb
        if not os.path.exists(os.path.join(self.folder, named)):
            named = "cell_tiles.tsv"
        return self.source("CELL_PICTURES", named)

    def grid_paths(self):
        """Every file of the grid: the four tables, or map.txt."""
        path = self.grid_path()
        return list(gridmod.table_paths(path).values()) if gridmod.is_table_grid(path) else [path]

    def grid_path(self):
        """The grid file (grid_picture.tsv, or map.txt before 2026-11-25),
        possibly in another map's folder."""
        return self.source("GRID", "grid_picture.tsv" if self.tables_layout() else "map.txt")


class Project:
    def __init__(self, root):
        self.root = root
        if not any(os.path.exists(os.path.join(root, rel)) for rel in layout.MAP_TABLES):
            raise SystemExit(f"{root} isn't a version of alchemy this editor can read (no {layout.MAP_TABLES[0]}).")
        self.tbs = os.path.join(root, layout.SRC)
        self.maps = {}
        self.symbols = {}  # Tileset_* label -> source PNG path
        self._scan_maps()
        self._scan_symbols()
        self._read_directory()
        self._sheet_cache = collections.OrderedDict()
        self._parse_cache = {}

    def reload(self):
        """Read the maps again: files changed in a way cached headers don't see."""
        self.maps = {}
        self.symbols = {}
        self._scan_maps()
        self._scan_symbols()
        self._read_directory()
        self._sheet_cache.clear()
        self._parse_cache.clear()

    # ---- discovery -------------------------------------------------------

    def _scan_maps(self):
        maps_dir = os.path.join(self.root, layout.MAPS)
        listing = os.path.join(self.root, layout.MAP_LIST)
        if os.path.exists(listing):
            # maps.tsv: each folder, and its label where it isn't Field_ and the folder's name
            _, rows = read_rows(listing)
            for folder, label, *_ in rows:
                path = os.path.join(maps_dir, folder)
                if not os.path.exists(os.path.join(path, layout.MAP_HEADER)):
                    continue
                key = _label_key(label, "Field") or camel(folder)
                self.maps[key] = MapInfo.from_tables(key, path, maps_dir, os.path.join(self.root, "games"))
            return
        paths = (p for name in layout.MAP_FILES for p in glob.glob(os.path.join(self.root, layout.MAPS, "*", name)))
        for path in sorted(paths):
            text = open(path, encoding="utf-8").read()
            # Field_Altin, or a numbered map Field_Map001 (most were numbered before 2026-11-13).
            m = re.search(r"^Field_?(?:Map(\d+)|(\w+)):", text, re.M)
            if m and "map_header" in text:
                key = m.group(1) or m.group(2)
                self.maps[key] = MapInfo(
                    key, os.path.dirname(path), text, os.path.join(self.root, "games")
                )
                self.maps[key].path = path

    def _scan_symbols(self):
        """Map every Tileset_* label to the PNG its .incbin is built from.

        Names do not always match folders: a set's label can be built from
        another set's sheet. Since 2026-11-25 the labels are made by the build
        from graphics/tileset/<set>/packed.tsv (Tileset_ and the set's and the
        part's names: vale, tiles_a -> Tileset_ValeTilesA) and, for the test
        maps' own copies, map/<map>/placed.tsv (each row's label and file).
        """
        sets = os.path.join(self.root, layout.TILESETS)
        packed = sorted(glob.glob(os.path.join(sets, "*", "packed.tsv")))
        if packed:  # older checkouts have the folders too, without packed.tsv
            for path in packed:
                folder = os.path.dirname(path)
                for part, file, *_ in read_rows(path)[1]:
                    png = _source_file(folder, file.split(".")[0])
                    name = camel(os.path.basename(folder)) + camel(part)
                    # Tileset_ValeTilesA, TilesetValeTilesA since alchemy d9f01a96fb: both are looked up exactly.
                    self.symbols["Tileset_" + name] = self.symbols["Tileset" + name] = png
            maps_dir = os.path.join(self.root, layout.MAPS)
            for placed in sorted(glob.glob(os.path.join(maps_dir, "*", "placed.tsv"))):
                for label, file, *_ in read_rows(placed)[1]:
                    full = os.path.normpath(os.path.join(maps_dir, file))
                    self.symbols[label] = _source_file(os.path.dirname(full), os.path.basename(full).split(".")[0])
            # A label's capitals don't always follow the folder (McCoy): match them loosely.
            self._loose_symbols = {_norm(k): v for k, v in self.symbols.items()}
            return
        games = os.path.join(self.root, "games")
        for path in _assembly_files(self.tbs):
            text = open(path, encoding="utf-8", errors="replace").read()
            if "Tileset_" not in text:
                continue
            text = _preprocess(text, {EDITION})
            for label, inc in re.findall(
                r"^(Tileset_\w+):\s*\n\s*\.incbin\s+\"([^\"]+)\"", text, re.M
            ):
                full = resolve_asset(games, inc)
                stem = os.path.basename(full).split(".")[0]
                self.symbols[label] = _source_file(os.path.dirname(full), stem)

    def directory_entries(self):
        """The resource directory as an ordered list of labels, macros expanded."""
        path = os.path.join(self.root, layout.directory(self.root))
        text = _preprocess(open(path, encoding="utf-8").read(), {EDITION})
        text = re.split(rf"^{re.escape(layout.directory_label(text))}", text, maxsplit=1, flags=re.M)[1]
        out = []
        for line in text.split("\n"):
            s = line.split("@")[0].strip()
            if not s or s.startswith("."):
                continue
            m = re.match(r"resource\s+(\w*)\s*,\s*(\S+)", s)
            if m:
                out.append(m.group(2))
                continue
            m = re.match(r"group\s+(\w+)\s*,\s*(.+)", s)
            if m:
                out += [f"{m.group(1)}_{n}" for n in re.findall(r"\w+", m.group(2))]
                continue
            m = re.match(r"tileset\s+(\w+)\s*,\s*([A-D-]+)\s*,\s*(.+)", s)
            if m:
                out += [_field_label(n) for n in re.findall(r"\w+", m.group(3))]
                out.append(f"Tileset_{m.group(1)}Palette")
                if m.group(2) != "-":
                    out += [f"Tileset_{m.group(1)}Tiles{c}" for c in m.group(2)]
                continue
            m = re.match(r"recolor\s+(\w+)\s*,\s*(.+)", s)
            if m:
                out += [_field_label(n) for n in re.findall(r"\w+", m.group(2))]
                out.append(f"Tileset_Palette{m.group(1)}")
                continue
            m = re.match(r"overlays\s+(.+)", s)
            if m:
                out += [f"Resource_Overlay{n}" for n in re.findall(r"\w+", m.group(1))]
                continue
            m = re.match(r"unused\s+(\w+)", s)
            if m:
                out += [None] * int(m.group(1), 0)
                continue
            if re.fullmatch(r"\w+:", s):  # the next label: the table is over
                break
            # Skipping a line would move every entry after it, and maps would
            # silently draw the wrong tiles.
            raise DirectoryError(tr("The resource directory has a line the editor doesn't understand: {line}. "
                                    "It would misplace every map's art after that point.", line=repr(s)))
        return out

    def row_to_map(self):
        """{gMaps row: the first map it names}."""
        out = {}
        for n, info in self.maps.items():
            for r in [info.resources] + info.alternates:
                if r:
                    out.setdefault(r["row"], n)
        return out

    def maps_path(self):
        return os.path.join(self.root, layout.map_table(self.root))

    def map_rows(self):
        """gMaps, as lists of six directory positions."""
        with open(self.maps_path(), encoding="utf-8") as f:
            return self.parse_map_rows(f.read())

    @staticmethod
    def parse_map_rows(text):
        """Rows as resources.tsv's (since alchemy a5babf8672), or as
        `map Name, Field_X, Tileset_P, A, B, C, D` (map/resources.s:
        the six labels), or as positions in the directory: `{0, 1, {2, 3, 4}, 5},`
        (map/resources.c before 2026-11-25) or `{{0, 1, 2, 3, 4, 5}},`
        (map/maps.c before 2026-11-17), each followed by at most a comment."""
        from .scenes import tsv_table
        table = tsv_table(text)
        if table is not None:  # resources.tsv: name, then the six labels
            return [[v.strip() for v in r[1:7]] for r in table[1]]
        rows = []
        for line in text.splitlines():
            m = re.match(r"\s*map\s+\w+\s*,(.*)", line.split("@")[0])
            if m:
                rows.append([v.strip() for v in m.group(1).split(",")])
                continue
            line = line.split("//")[0].strip()
            if re.fullmatch(r"\{[\d\s,{}]*\},?", line):
                rows.append([int(v) for v in re.findall(r"\d+", line)])
        return rows

    def _read_directory(self):
        """Give each map its palette, char blocks 1-3 and sheet D from
        gMaps (positions in the directory from its first map's entry)."""
        rows = self.map_rows()
        if rows and isinstance(rows[0][0], int):  # positions in the directory, before 2026-11-25
            entries = self.directory_entries()
            base = entries.index(layout.first_map_entry(entries))
            rows = [[entries[base + v] for v in values] for values in rows]
        for row, labels in enumerate(rows):
            m = re.fullmatch(r"Field_?(?:Map(\d+)|(\w+))", labels[0] or "")
            key = m and (m.group(1) or m.group(2))
            info = self.maps.get(key)
            if info is None:
                continue
            res = {
                "row": row,
                "palette": labels[1],
                "blocks": labels[2:5],
                "sheet_d": labels[5],
            }
            if info.resources is None:
                info.resources = res
            else:
                info.alternates.append(res)
        for info in self.maps.values():
            r = info.resources
            if r is None:
                continue
            setm = re.match(r"Tileset_?(\w+?)Tiles[A-D]$", r["blocks"][0] or "")
            info.tileset = setm.group(1) if setm else r["blocks"][0]
            palm = re.match(r"Tileset_?Palette(\w+)$", r["palette"] or "")
            info.palette = palm.group(1) if palm else None

    # ---- assets ----------------------------------------------------------

    def label_path(self, label):
        """Source PNG of a Tileset_* directory label, or None."""
        p = self.symbols.get(label or "") or getattr(self, "_loose_symbols", {}).get(_norm(label or ""))
        return p if p and os.path.exists(p) else None

    @staticmethod
    def variant(info, row):
        """The place as drawn with another of its gMaps rows (that row's
        palette and tile sheets), for the places the game switches to other
        colours at times. A shallow copy: everything else is the place's own.
        Row None, or the place's own row, is the place itself; KeyError for a
        row that doesn't name the place."""
        if row is None or (info.resources and info.resources["row"] == row):
            return info
        for res in info.alternates:
            if res and res["row"] == row:
                view = copy.copy(info)
                view.resources = res
                return view
        raise KeyError(row)

    def colour_sets(self, info):
        """The place's palettes as [(gMaps row, palette label)]: its own
        first, then each other one its further gMaps rows switch to, once
        each (rows with the same palette file as one already listed are left
        out)."""
        if not info.resources:
            return []
        seen = {self.label_path(info.resources["palette"])}
        out = [(info.resources["row"], info.resources["palette"])]
        for res in info.alternates:
            p = res and res.get("palette") and self.label_path(res["palette"])
            if p and p not in seen:
                seen.add(p)
                out.append((res["row"], res["palette"]))
        return out

    def palette_path(self, info):
        p = self.label_path(info.resources and info.resources["palette"])
        if p is None:
            raise FileNotFoundError(f"no palette for map {info.number}")
        return p

    def palette_users(self, path):
        """The places that draw with the palette file at `path` in any of
        their gMaps rows (their own or one they switch to), in map order."""
        return [m for m in self.maps.values()
                if any(row and row.get("palette") and self.label_path(row["palette"]) == path
                       for row in [m.resources] + list(m.alternates))]

    def palette_rows(self, info):
        return palfile.rows(self.palette_path(info))

    def _parsed(self, path, parse, key=None):
        """A parsed file, kept until it changes. Shared: treat it as read-only.
        `key` tells apart several things worked out from one file; they're
        dropped with it (_parse_cache.pop(path) after a save)."""
        # a grid in the table layout is four files: any of them changing counts
        files = gridmod.table_paths(path).values() if gridmod.is_table_grid(path) else [path]
        stamp = tuple(_stamp(f, f == path) for f in files)
        hit = self._parse_cache.get(path)
        if hit is None or hit[0] != stamp:
            hit = self._parse_cache[path] = (stamp, {})
        made = hit[1]
        if key not in made:
            made[key] = parse(path)
        return made[key]

    def load_grid(self, info, plane):
        # Rows holding the same values may be one list: read-only, as _parsed says.
        return self._parsed(info.grid_path(), _load_shared_grid).plane(plane)

    def load_metatiles(self, info):
        return self._parsed(info.cells_path(), tablemod.load)

    # ---- rendering -------------------------------------------------------

    def _sheet_rgba(self, path, pal_row, palette):
        key = (path, pal_row, tuple(map(tuple, palette)))
        img = self._sheet_cache.get(key)
        if img is not None:
            with contextlib.suppress(KeyError):  # another request's drawing may just have let it go
                self._sheet_cache.move_to_end(key)
        else:
            p = Image.open(path).copy()
            # 4bpp PNGs may index 0..15; map every index into the 16 colours,
            # colour 0 of every 16 being transparent.
            flat = []
            for c in range(16):
                rgb = list(palette[pal_row][c]) if pal_row < len(palette) else [0, 0, 0]
                flat += rgb + [0 if c == 0 else 255]
            p.putpalette(flat * 16, "RGBA")
            img = p.convert("RGBA")
            self._sheet_cache[key] = img
            # Only the newest: each is a sheet in colour (128 KiB), one per
            # palette row a map uses, and drawing every map would keep a GiB.
            with contextlib.suppress(KeyError):
                while len(self._sheet_cache) > SHEETS_KEPT:
                    self._sheet_cache.popitem(last=False)
        return img

    def animated_tiles(self, info):
        """{absolute tile: (sheet path, tile)} for the tiles the place's tile
        animations draw over as it loads, as their first frame leaves them.

        field/field_tile_animation.c: each running animation's commands run in
        the first frame up to the first that waits, that one included. A
        picture command copies `count` tiles to char block 1's tile
        `destination` (absolute 512 + destination) from sheet D (a source from
        1536 on: sheet D's tile source - 1536) or from char block 1 itself.
        An animation tileset_anims.paused.tsv names waits for an event and
        draws nothing yet. (Wide tiles are the world map's, not a place's.)"""
        path = info.sources.get("ANIMATION")
        if not path or not path.endswith(".tsv") or not os.path.exists(path) or not info.resources:
            return {}
        return self._parsed(path, lambda p: self._first_frame(info, p), key=("first frame", info.number))

    def _first_frame(self, info, path):
        header, rows = read_rows(path)
        if header[:5] != ["animation", "command", "value", "count", "destination"]:
            return {}
        paused_path = path[:-len(".tsv")] + ".paused.tsv"
        paused = {r[0] for r in read_rows(paused_path)[1] if r} if os.path.exists(paused_path) else set()
        scripts = {}
        for r in rows:
            scripts.setdefault(r[0], []).append(r)
        sheet_d = self.label_path(info.resources["sheet_d"])
        own = [self.label_path(b) for b in info.resources["blocks"]]
        out = {}

        def now(a):  # what char block tile a holds at this point
            b = a // 512
            return out.get(a) or ((own[b - 1], a % 512) if 1 <= b <= 3 else None)
        for name in sorted(scripts, key=lambda s: int(s) if s.isdigit() else 99):
            if name in paused:
                continue
            script, i, steps = scripts[name], 0, 0
            while 0 <= i < len(script) and steps < 256:
                steps += 1
                r = script[i]
                if r[1] == "jump" and r[2].isdigit():
                    i = int(r[2])
                    continue
                if r[1] != "picture" or not all(v.isdigit() for v in r[2:6]):
                    break  # stop
                src, n, dest, wait = (int(v) for v in r[2:6])
                got = [(sheet_d, src - 1536 + k) if src >= 1536 else now(512 + src + k) for k in range(n)]
                for k, g in enumerate(got):
                    if g and g[0]:
                        out[512 + dest + k] = g
                if wait:
                    break
                i += 1
        return out

    def metatile_atlas(self, info, char_base):
        """All metatiles as 16x16 RGBA tiles, 32 per row, for one char base."""
        mt = self.load_metatiles(info)
        palette = self.palette_rows(info)
        blocks = info.resources["blocks"] if info.resources else [None] * 3
        animated = self.animated_tiles(info)
        count = len(mt.rows)
        atlas = Image.new("RGBA", (32 * 16, ((count + 31) // 32) * 16), (0, 0, 0, 0))
        tiles = {}  # most blocks reuse the same few tile entries
        paths = {}  # char block -> its sheet, looked up once
        for i, entries in enumerate(mt.rows):
            ox, oy = (i % 32) * 16, (i // 32) * 16
            for k, e in enumerate(entries):
                if e in tiles:
                    if tiles[e] is not None:
                        atlas.paste(tiles[e], (ox + (k % 2) * 8, oy + (k // 2) * 8))
                    continue
                tiles[e] = None
                a = char_base * 512 + (e & 0x3FF)
                block = a // 512
                if not 1 <= block <= 3:
                    continue  # block 0 is window tiles; 4+ is not BG VRAM
                if block not in paths:
                    paths[block] = self.label_path(blocks[block - 1])
                path, t = animated.get(a) or (paths[block], a % 512)
                if path is None or (e >> 12) >= len(palette):
                    continue  # palette rows 14/15 belong to the UI
                sheet = self._sheet_rgba(path, e >> 12, palette)
                tile = sheet.crop(((t % 32) * 8, (t // 32) * 8, (t % 32) * 8 + 8, (t // 32) * 8 + 8))
                if e & 0x400:
                    tile = tile.transpose(Image.FLIP_LEFT_RIGHT)
                if e & 0x800:
                    tile = tile.transpose(Image.FLIP_TOP_BOTTOM)
                tiles[e] = tile
                atlas.paste(tile, (ox + (k % 2) * 8, oy + (k // 2) * 8))
        return atlas

    def refresh(self, info):
        """Read the place's frame again if its files changed (MapInfo.read_frame)."""
        return info.read_frame()

    def layer_origin(self, info, li):
        """Top-left cell of layer `li` in the 128x128 grid."""
        return info.layers[li][0] // 2, info.layers[li][1] // 2

    @staticmethod
    def resolve_placeholders(cells, copy=True):
        """Copy of the block plane with each 0xfff numbered as the game does:
        the k-th one, row-major, becomes block k with its top nibble kept.
        copy=False keeps rows with no placeholder as they are (shared rows)."""
        out, k = [], 0
        for row in cells:
            if _PLACEHOLDERS.isdisjoint(row):
                out.append(list(row) if copy else row)
                continue
            r = list(row)
            for i, v in enumerate(r):
                if (v & 0xFFF) == EMPTY:
                    r[i] = (v & 0xF000) | k
                    k += 1
            out.append(r)
        return out

    @staticmethod
    def encode_placeholders(blocks):
        """Inverse of resolve_placeholders: walking row-major with a counter
        k, a cell holding block k is written 0xfff (top nibble kept) and k
        advances; any other cell keeps its explicit number. Exact inverse on
        all 182 TBS maps. Returns (cells, placeholder_count)."""
        out, k = [], 0
        for row in blocks:
            r = []
            for v in row:
                if (v & 0xFFF) == k:
                    r.append((v & 0xF000) | EMPTY)
                    k += 1
                else:
                    r.append(v)
            out.append(r)
        return out, k

    def render_inputs(self, info):
        """The files render() reads for this map: its header and tables, its
        palette and its tile sheets. A picture made from them stays right
        until one of them changes."""
        paths = {info.path, info.grid_path(), *info.sources.values()}
        if info.resources:
            paths.add(self.label_path(info.resources["palette"]))
            paths.update(self.label_path(b) for b in info.resources["blocks"])
            paths.add(self.label_path(info.resources["sheet_d"]))
            anim = info.sources.get("ANIMATION")
            if anim and os.path.exists(anim[:-len(".tsv")] + ".paused.tsv"):
                paths.add(anim[:-len(".tsv")] + ".paused.tsv")
        return sorted(p for p in paths if p)

    def marker_path(self, info):
        """The file holding this map's chests and stones: its spots.tsv
        (which may not exist yet), or its own map.inc before 2026-11-25."""
        return info.spots or info.path

    def marker_users(self, path):
        """Maps whose markers are in `path`: only its own, since they're inline."""
        return sorted(n for n, m in self.maps.items() if self.marker_path(m) == path)

    def load_markers(self, info):
        """(path, Spots or Markers), which save themselves back to path."""
        if not self.has_markers(info):
            raise ValueError(tr("this place keeps its chests in the game's chest table, not beside the map"))
        path = self.marker_path(info)
        return path, (Spots(path) if info.spots else Markers(path))

    def has_markers(self, info):
        """Whether chests are cell markers beside the map: not in The Lost Age,
        whose chests are rows of field/scene_items.s at points.tsv's points."""
        return not (info.tables_layout() and info.spots is None and layout.GAME == "tla")

    def markers(self, info):
        """(x, z, id) rows, end marker excluded."""
        if not self.has_markers(info):
            return []
        _, t = self.load_markers(info)
        return [tuple(r[:3]) for r in t.rows if tuple(r[:3]) != (0xFF, 0xFF, 0xFF)]

    def apply_edits(self, info, edits, marker_ops=None, new_shapes=None, shapes_base=None):
        """Apply cell edits and save the grid TSVs.

        edits: [{"plane": "block"|"collision"|"shape", "x": gx, "y": gy,
        "value": int}] in 128x128 grid coordinates; block values are
        resolved block numbers with flags in the top nibble.
        new_shapes: heights made in the editor and not yet in shapes.tsv, as
        [kind, h0, h1, h2] (signed levels); a shape edit's value past the end of
        the table names one of them, in order. Only those painted are added,
        each reusing an identical row if the table has one. shapes_base is
        how many rows the editor had when it numbered them; another save (a
        place sharing the table, another window) may have added rows since.
        Returns {"saved": [paths], "warnings": [...], "shapes": rows,
        "remap": {editor value: saved value}}. Raises ValueError, with nothing
        written, when an invariant would break.
        """
        shape_path = info.source("SHAPES", "shapes.tsv")
        shape_table, remap = None, {}
        if new_shapes and any(e.get("plane") == "shape" for e in edits):
            shape_table = tablemod.load(shape_path)
            had = len(shape_table.rows)
            base = had if shapes_base is None else shapes_base
            if not isinstance(base, int) or not 0 <= base <= had:
                raise ValueError(tr("This place's heights changed since it was opened. Open it again, then "
                                    "repaint the new heights."))
            if not isinstance(new_shapes, list):
                raise ValueError(f"new heights should be a list of rows, not {new_shapes!r}")
            for e in edits:
                try:
                    v = int(e["value"]) if e.get("plane") == "shape" else -1
                except (KeyError, TypeError):
                    raise ValueError(f"edit {e!r} has no value") from None
                if v < base or v in remap:
                    continue
                if v - base >= len(new_shapes):
                    raise ValueError(tr("This place has no such height. Pick one from the Height panel."))
                row = shape_row(new_shapes[v - base])
                if row in shape_table.rows:
                    remap[v] = shape_table.rows.index(row)
                else:
                    if len(shape_table.rows) >= SHAPE_MAX:
                        raise ValueError(tr("This place already has {n} heights, the most the game can hold. "
                                            "Reuse one of them.", n=SHAPE_MAX))
                    shape_table.append(row)
                    remap[v] = len(shape_table.rows) - 1
            edits = [dict(e, value=remap[int(e["value"])]) if e.get("plane") == "shape" and int(e["value"]) in remap
                     else e for e in edits]
            if len(shape_table.rows) == had:
                shape_table = None  # every new height matched one already there
        grid = gridmod.load(info.grid_path())
        planes = {p: grid.plane(p) for p in gridmod.PLANES}
        blocks = self.resolve_placeholders(planes["metatile"].cells)
        block_count = len(self.load_metatiles(info).rows)
        touched = set()
        for e in edits:
            x, y, v = int(e["x"]), int(e["y"]), int(e["value"])
            if not 0 <= v <= 0xFFFF:
                raise ValueError(f"{v} isn't a value a cell can hold")
            if not (0 <= x < 128 and 0 <= y < 128):
                raise ValueError(tr("cell {x},{y} is outside the 128x128 grid", x=x, y=y))
            if e["plane"] == "block":
                if (v & 0xFFF) >= block_count:
                    raise ValueError(f"block {v & 0xFFF:#x} does not exist (map has {block_count})")
                blocks[y][x] = v
                touched.add("metatile")
            elif e["plane"] in ("collision", "shape"):
                g = planes[e["plane"]]
                if not 0 <= v <= g.max_value:
                    raise ValueError(f"{e['plane']} value {v:#x} out of range")
                if e["plane"] == "shape" and v >= (len(shape_table.rows) if shape_table else len(self.shape_rows(info))):
                    raise ValueError(tr("This place has no such height. Pick one from the Height panel."))
                g.cells[y][x] = v
                touched.add(e["plane"])
            else:
                raise ValueError(f"unknown plane {e['plane']!r}")
        # Marker moves: rewrite the row, write the id into the new cell's
        # collision code and restore the old cell, all in one save.
        marker_path, marker_table = self.load_markers(info) if self.has_markers(info) else (None, None)
        marker_rows = marker_table.rows if marker_table else []
        treasure_saved = []
        if marker_ops and not self.has_markers(info) and layout.GAME == "tla":
            # The Lost Age's chests stand on scene points, not cell codes.
            from .treasure import TreasureEditor
            treasure_saved = TreasureEditor(self, None).move(info, marker_ops)
            marker_ops = []
        for op in marker_ops or []:
            if len(self.marker_users(marker_path)) > 1:
                raise ValueError(tr("{file} is shared by maps {maps}; not editable yet",
                                    file=os.path.basename(marker_path), maps=", ".join(self.marker_users(marker_path))))
            i = int(op["index"])
            if not (0 <= i < len(marker_rows)) or tuple(marker_rows[i][:3]) == (0xFF, 0xFF, 0xFF):
                raise ValueError(f"no marker #{i}")
            x, z = int(op["x"]), int(op["z"])
            if not (0 <= x < 128 and 0 <= z < 128):
                raise ValueError(tr("cell {x},{z} is outside the grid", x=x, z=z))
            ox, oz, mid = marker_rows[i][:3]
            if (x, z) == (ox, oz):
                continue
            if any(j != i and tuple(r[:2]) == (x, z) for j, r in enumerate(marker_rows)):
                raise ValueError(tr("cell {x},{z} already holds a marker", x=x, z=z))
            if 1 <= planes["collision"].cells[z][x] <= 239:
                raise ValueError(tr("That square already does something, like a door or a sign. "
                                    "Pick another square for the chest."))
            restore = int(op.get("restore", 0))
            if restore == mid or not 0 <= restore <= 0xFF:
                raise ValueError(f"old cell needs a collision code other than the marker's {mid:#x}")
            col = planes["collision"].cells
            col[oz][ox] = restore
            col[z][x] = mid
            marker_table.set(i, 0, x)
            marker_table.set(i, 1, z)
            touched.add("collision")
            touched.add("markers")
        # Chests and Psynergy stones: the marker id must equal the collision code.
        col = planes["collision"].cells
        for mx, mz, mid in [tuple(r[:3]) for r in marker_rows if tuple(r[:3]) != (0xFF, 0xFF, 0xFF)]:
            if col[mz][mx] != mid:
                raise ValueError(tr(
                    "The square at {x},{z} holds a chest or Psynergy Stone, so its walkability can't "
                    "be painted. Move or remove the chest first.", x=mx, z=mz))
        warnings = []
        if "metatile" in touched:
            # Fewer placeholders than blocks is fine: a painted cell is written
            # as its block's number, and the game draws those as they are.
            grid.planes["metatile"], _ = self.encode_placeholders(blocks)
        saved = list(treasure_saved)
        if touched - {"markers"}:
            saved += gridmod.save(grid, info.grid_path())
            self._parse_cache.pop(info.grid_path(), None)
        if "markers" in touched:
            marker_table.save()
            saved.append(marker_path)
        if shape_table is not None:
            atomic_write(shape_path, shape_table.to_text())
            self._parse_cache.pop(shape_path, None)
            saved.append(shape_path)
        out = {"saved": saved, "warnings": warnings}
        if new_shapes:
            out["shapes"] = self.shape_rows(info)
            out["remap"] = remap
        return out

    def shape_rows(self, info):
        """[kind, h0, h1, h2] per shape id, heights signed, in 8-px units
        (field/field_terrain.c: a sample is in eight-pixel units)."""
        t = self._parsed(info.source("SHAPES", "shapes.tsv"), tablemod.load)
        return [[r[0]] + [v - 256 if v > 127 else v for v in r[1:4]] for r in t.rows]

    def blend(self, info):
        """How the place's blend script shows its layers, as one steady look:
        {"layers": [...], "a": strength, "b": what shows through}, or None.

        field/field_tile_animation.c (BlendScript_Run) runs the script each frame: a control row
        sets BLDCNT, each level row sets BLDALPHA (the layer's own strength in
        its low byte, what's below in the high one, in sixteenths) and waits.
        The levels are averaged over their waits, so a flicker shows at its
        middle strength. Layer k shows on BG 3 - k (field/field_map_grid.c).
        Only alpha blending is read; a brightness fade is left out."""
        path = info.sources.get("BLEND")
        if not path or not os.path.exists(path):
            return None
        control, levels = None, []
        for line in self._read_lines(path):
            f = line.split()
            if len(f) >= 2 and f[0] == "control" and control is None:
                control = int(f[1], 0)
            elif len(f) >= 3 and f[0] == "level":
                levels.append((int(f[1], 0), max(int(f[2], 0), 1)))
        if control is None or (control >> 6) & 3 != 1 or not levels:
            return None
        layers = [3 - bg for bg in (1, 2, 3) if control >> bg & 1]
        if not layers:
            return None
        total = sum(w for _, w in levels)
        mean = lambda part: round(sum(min(part(v), 16) * w for v, w in levels) / total / 16, 3)
        return {"layers": layers, "a": mean(lambda v: v & 31), "b": mean(lambda v: v >> 8 & 31)}

    @staticmethod
    def _read_lines(path):
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()

    @staticmethod
    def cell_height(row):
        """Ground height (px) at a cell's centre: flat kinds use their sample,
        slopes along x or y the middle of theirs, the rest the highest of the
        samples their kind reads (an unread sample is 0, and would lift a
        square below level 0 to 0). As static/editor.js's cellHeightPx."""
        if not row:
            return 0
        k, a, b, c = row[0] & 15, row[1], row[2], row[3]
        if k in (0, 14, 15):
            h = a
        elif k in (1, 2):
            h = (a + b) / 2
        else:
            h = max(a, b, c) if k in _THREE_SAMPLES else max(a, b)
        return h * 8

    def ground_height(self, info, x, z, layer=0):
        """Ground height (px) under map pixel (x, z) on a layer's window."""
        ox, oz = self.layer_origin(info, layer)
        gx = (ox + info.bounds[0] // 2 + (x - info.bounds[0] * 8) // 16) % 128
        gz = (oz + info.bounds[1] // 2 + (z - info.bounds[1] * 8) // 16) % 128
        try:
            v = self.load_grid(info, "shape").cells[gz][gx]
            rows = self.shape_rows(info)
        except FileNotFoundError:
            return 0
        return self.cell_height(rows[v] if v < len(rows) else None)

    def resolved_blocks(self, info):
        """The block plane with placeholders numbered, kept until the grid
        changes. Shared: treat it as read-only."""
        return self._parsed(info.grid_path(), lambda path: self.resolve_placeholders(
            self.load_grid(info, "metatile").cells, copy=False), key="resolved")

    def render_layer(self, info, li, blocks=None, atlas=None):
        """One layer's window (header bounds) as transparent RGBA."""
        w, h = info.size
        blocks = blocks or self.resolved_blocks(info)
        atlas = atlas or self.metatile_atlas(info, info.char_base[li])
        count = (atlas.width // 16) * (atlas.height // 16)
        tiles = {}  # cut from the atlas as they're first used
        lx, ly = self.layer_origin(info, li)
        left, top = info.bounds[0] // 2, info.bounds[1] // 2
        # Each cell is drawn once, over nothing: paste the tiles side by side,
        # then composite the whole layer over transparency in one go, which
        # gives every pixel what compositing tile by tile gave it.
        laid = Image.new("RGBA", (w * 16, h * 16), (0, 0, 0, 0))
        for y in range(h):
            row = blocks[(ly + top + y) % 128]
            for x in range(w):
                b = row[(lx + left + x) % 128] & 0xFFF
                if b < count:
                    tile = tiles.get(b)
                    if tile is None:
                        tile = tiles[b] = atlas.crop(((b % 32) * 16, (b // 32) * 16, (b % 32) * 16 + 16, (b // 32) * 16 + 16))
                    laid.paste(tile, (x * 16, y * 16))
        return Image.alpha_composite(Image.new("RGBA", (w * 16, h * 16), (0, 0, 0, 0)), laid)

    def render(self, info, layers=(0, 1, 2)):
        """Composite the visible map, back layer first. Returns RGBA image."""
        w, h = info.size
        blocks = self.resolved_blocks(info)
        out = Image.new("RGBA", (w * 16, h * 16), (0, 0, 0, 255))
        order = sorted(
            (i for i in layers if info.priority[i] != 0), key=lambda i: -info.priority[i]
        )
        atlases = {}  # layers on one char base draw from the same atlas
        for li in order:
            base = info.char_base[li]
            if base not in atlases:
                atlases[base] = self.metatile_atlas(info, base)
            out.alpha_composite(self.render_layer(info, li, blocks, atlases[base]))
        return out


def _source_file(folder, stem):
    """What a built file (stem.4bpp.mtf, stem.gbapal.lz) is made from: the
    picture stem.png, or for a palette since alchemy d35f847ff4 stem.pal."""
    png = os.path.join(folder, stem + ".png")
    return png if os.path.exists(png) else palfile.source(folder, stem)
