"""The overworld (the world map of either game). Sources and evidence:
docs/research/overworld.md. The game's own sizes and sets are layout.WORLD_*.

The Broken Seal (games/tbs):
  blocks.tsv   320 rows x 512 hex words: 640 chunks of 16x16 cells, laid 32
               chunks wide; chunk c (0-255) sits at world chunk (c%16, c//16),
               layer 1 is chunk c+320, 256-319 are alternates swapped in by code.
  cell word    bits 0-15 block, 16-23 step code, 24-30 terrain kind
               (encounter region; 21 = snowy graphics), 31 behaviour bank.
               Layer 1 uses only the block.
               Since 2026-11-25 the file is decimal, under a row of column
               numbers; before, hex with no such row.
  default/cell_tiles.tsv     4 tile numbers per block (TL TR BL BR);
               cell_pictures.tsv before 2026-11-25, in hex.
  default/collision.tsv      per 8x8 tile, 4x4 walkability nibbles, written as
               sheets of 16 tiles across, a nibble a column under a row of
               column numbers; collision.txt before 2026-11-25, four nibbles a
               word, a blank line between rows of tiles. Upper layer wins, then
               lower, else 7; 5-12 walkable.
  graphics     set A: tiles a+b (ground) c+d (overlay), palette a;
               set B (snowy north, kind 21): tiles f+g, h+i, palette b.

The Lost Age (games/tla):
  blocks.tsv   1024 rows x 512 decimal words: 32x32 chunks, chunk c at
               (c%32, c//32), layer 1 at c+1024, no alternates. A chunk the
               game leaves out is 256 empty fields (ags-graphics' blocks form).
  cell word    bits 0-15 block, 16-23 step code (1-230), 24-29 region, 30
               landing, 31 beach (include/field/field.h, struct WorldMapCell).
  default/cells.tsv          16 tile numbers a row, 4 per block.
  default/attributes.tsv     the walkability bytes, 16 a row (8 per tile,
               lower tiles then upper), as TBS's; sets B-D have their own.
  graphics     four sets (gWorldMap_GraphicsResources, field/facing.c),
               picked by region // 10: 2 tropical B, 3 blizzard D, 4 snow C,
               else A. Tiles 1+2 ground, 3+4 overlay, palette_<set>.
               The game draws the screen in the set where the party stands;
               the editor draws each cell in its own region's set.

Coordinates: a cell is 16 BG px (32 world px).
Entrances and placements are in world px (placements 16.16).
"""

import os
import re

from PIL import Image

from . import layout, palfile
from .sceneedit import actor_numbers
from . import table as tablemod
from .fsio import atomic_write
from .i18n import tr

SNOW_KIND = 21
SET_B_SWAPS = {10: 0x10A, 11: 0x10B, 12: 0x10C, 26: 0x11A, 27: 0x11B, 28: 0x11C}
WALK_MIN, WALK_MAX = 5, 12


def chunks():
    """World chunks per side, for the game selected."""
    return layout.WORLD_CHUNKS


def cells_across():
    return layout.WORLD_CHUNKS * 16


def ground_rows(world):
    """blocks.tsv's rows that hold layer 0 (the cells with codes and regions)."""
    return world.rows[:layout.WORLD_LAYER1 // 32 * 16]


def region_of(word):
    return (word >> 24) & layout.WORLD_REGION_MASK


def parse_collision(text):
    """The walkability sheet as the bytes the game reads: 8 per tile, 2 per row
    of 4 nibbles, the first nibble of each pair in its low half. The sheet has
    16 tiles across and 4 lines per row of tiles: collision.tsv a nibble a
    column under a row of column numbers, collision.txt four nibbles a word with
    a blank line between rows of tiles. The Lost Age's attributes.tsv is the
    bytes themselves, 16 a row under a row of names (attr0...)."""
    lines = text.strip("\n").split("\n")
    if lines[0].startswith("attr0\t"):
        return [int(v) for line in lines[1:] for v in line.split("\t")]
    if "\t" in lines[0]:  # collision.tsv
        values = [[int(v) for v in line.split("\t")] for line in lines[1:]]
        rows = [[[line[i:i + 4] for i in range(0, len(line), 4)] for line in values[r:r + 4]]
                for r in range(0, len(values), 4)]
    else:
        rows = [[[[int(c, 16) for c in word] for word in line.split()] for line in part.split("\n")]
                for part in text.strip("\n").split("\n\n")]
    out = []
    for row in rows:
        for tile in range(len(row[0])):
            for line in row:
                n = line[tile]
                out += [n[0] | n[1] << 4, n[2] | n[3] << 4]
    return out


class BlockRows(list):
    """blocks.tsv's rows of words, and how the file writes them: decimal under a
    row of column numbers (since 2026-11-25) or hex. An empty field (a chunk
    the game leaves out) is None; each row keeps its own length."""
    header = None


def parse_blocks(text):
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    rows = BlockRows()
    if lines and lines[0].startswith("0\t1\t"):
        rows.header = lines.pop(0)
        rows.extend([int(t) if t else None for t in line.split("\t")] for line in lines)
    else:
        rows.extend([int(t, 16) for t in line.split("\t")] for line in lines)
    return rows


def format_blocks(rows):
    if getattr(rows, "header", None) is not None:
        return rows.header + "\n" + "".join("\t".join("" if v is None else str(v) for v in row) + "\n" for row in rows)
    return "".join("\t".join(format(v, "x") for v in row) + "\n" for row in rows)


def _cell_tiles(path):
    """[TL, TR, BL, BR] tile numbers per block, from cell_tiles.tsv (decimal,
    plain header), cells.tsv (16 a row: 4 blocks) or cell_pictures.tsv (a
    typed table)."""
    name = os.path.basename(path)
    # metatile_tiles.tsv and metatiles.tsv: the same two, renamed in alchemy d9f01a96fb.
    if name in ("cell_tiles.tsv", "cells.tsv", "metatile_tiles.tsv", "metatiles.tsv"):
        with open(path, encoding="utf-8") as f:
            lines = f.read().strip("\n").split("\n")[1:]
        if name in ("cell_tiles.tsv", "metatile_tiles.tsv"):
            return [[int(v) for v in line.split("\t")[:4]] for line in lines]
        flat = [int(v) for line in lines for v in line.split("\t")]
        return [flat[i:i + 4] for i in range(0, len(flat) - 3, 4)]
    flat = [v for r in tablemod.load(path).rows for v in r]
    return [flat[i:i + 4] for i in range(0, len(flat) - 3, 4)]


class World:
    def __init__(self, root):
        self.root = root
        self.blocks_path = os.path.join(root, layout.WORLD_BLOCKS)
        self.cells_path = os.path.join(root, layout.first_existing(root, layout.WORLD_CELLS))
        self.attr_path = os.path.join(root, layout.first_existing(root, layout.WORLD_COLLISION))
        self.gfx = os.path.join(root, layout.WORLD_GRAPHICS)
        self.chunks, self.layer1 = layout.WORLD_CHUNKS, layout.WORLD_LAYER1
        self.sets, self.region_sets = layout.WORLD_SETS, layout.WORLD_REGION_SETS
        self.mask = layout.WORLD_REGION_MASK
        self.rows = parse_blocks(open(self.blocks_path, encoding="utf-8").read())
        self.block_tiles = _cell_tiles(self.cells_path)
        self.attr = parse_collision(open(self.attr_path, encoding="utf-8").read())  # 0x000-0x7ff lower tiles, 0x800-0xfff upper
        self._attrs = {"a": self.attr}  # set -> its walkability bytes
        self._tiles = {}
        self._blocks = {}  # (set, layer) -> {block: 16x16 picture}
        self._nibbles = {}  # (upper, set) -> each tile's 16 walkability values
        self._snowy = {}

    # ---- cells -------------------------------------------------------------------

    def chunk_of(self, cx, cy, snowy=False):
        slot = cy * self.chunks + cx
        return SET_B_SWAPS.get(slot, slot) if snowy else slot

    def word(self, chunk, x, y):
        """A cell's word, or None in a chunk the game leaves out."""
        row = self.rows[(chunk // 32) * 16 + y]
        i = (chunk % 32) * 16 + x
        return row[i] if i < len(row) else None

    def set_word(self, chunk, x, y, v):
        self._snowy.clear()
        row = self.rows[(chunk // 32) * 16 + y]
        i = (chunk % 32) * 16 + x
        if i >= len(row) or row[i] is None:
            raise ValueError(tr("That part of the world map is empty in the game, so nothing can be painted there."))
        row[i] = v

    def cell(self, gx, gy):
        """Layer-0 and layer-1 words at world cell (gx, gy), as shown (0 where missing)."""
        c = self.shown_chunk(gx // 16, gy // 16)
        return self.word(c, gx % 16, gy % 16) or 0, self.word(c + self.layer1, gx % 16, gy % 16) or 0

    def decode(self, word):
        if self.region_sets is None:
            return {"block": word & 0xFFFF, "code": (word >> 16) & 0xFF,
                    "kind": (word >> 24) & 0x7F, "bank": word >> 31}
        return {"block": word & 0xFFFF, "code": (word >> 16) & 0xFF, "kind": (word >> 24) & 0x3F,
                "landing": (word >> 30) & 1, "beach": word >> 31}

    def save(self):
        atomic_write(self.blocks_path, format_blocks(self.rows))

    # ---- graphics -------------------------------------------------------------------

    def set_of(self, word):
        """The graphics set a cell's own region picks (The Lost Age), else None."""
        if self.region_sets is None or word is None:
            return None
        return self.region_sets.get(((word >> 24) & self.mask) // 10, "a")

    def _tile_images(self, set_name, layer):
        """256 RGBA 8x8 tiles of one bank; layer 1 keeps colour 0 transparent."""
        key = (set_name, layer)
        if key not in self._tiles:
            ground, overlay, palette, _ = self.sets[set_name]
            colours = palfile.colours(palfile.source(self.gfx, palette))
            flat = [c for rgb in colours for c in rgb]
            tiles = []
            for sheet in (overlay if layer else ground):
                src = Image.open(os.path.join(self.gfx, f"{sheet}.png"))
                idx = src.copy()
                idx.putpalette((flat + [0] * 768)[:768])
                rgba = idx.convert("RGBA")
                if layer == 1:
                    mask = Image.new("L", src.size)
                    mask.putdata([0 if v == 0 else 255 for v in src.getdata()])
                    rgba.putalpha(mask)
                for t in range(128):
                    tiles.append(rgba.crop(((t % 16) * 8, (t // 16) * 8, (t % 16) * 8 + 8, (t // 16) * 8 + 8)))
            self._tiles[key] = tiles
        return self._tiles[key]

    def block_image(self, block, layer, set_name="a"):
        """A block's 16x16 picture, made once per set and layer. Shared: read only.
        Its tiles never overlap and their alpha is all or nothing, so drawing it
        whole is the same, pixel for pixel, as drawing its four tiles."""
        cache = self._blocks.setdefault((set_name, layer), {})
        img = cache.get(block)
        if img is None:
            tiles = self._tile_images(set_name, layer)
            img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
            if block < len(self.block_tiles):
                for k, t in enumerate(self.block_tiles[block]):
                    img.alpha_composite(tiles[t], ((k & 1) * 8, (k >> 1) * 8))
            cache[block] = img
        return img

    def is_snowy(self, cx, cy):
        """A chunk is drawn in set B (snowy) when most of its ground cells are
        kind 21, as the game picks the set from where the party stands. The
        Broken Seal only."""
        if self.region_sets is not None:
            return False
        if (cx, cy) not in self._snowy:
            slot = self.chunk_of(cx, cy)
            self._snowy[cx, cy] = sum(1 for y in range(16) for x in range(16)
                                      if (self.word(slot, x, y) >> 24) & 0x7F == SNOW_KIND) > 128
        return self._snowy[cx, cy]

    def shown_chunk(self, cx, cy):
        """The chunk drawn at (cx, cy): set B's alternate where it's snowy, so
        an edit lands on the cells you see."""
        return self.chunk_of(cx, cy, self.is_snowy(cx, cy))

    def render_chunk(self, cx, cy, layers=(0, 1)):
        """256x256 BG px of world chunk (cx, cy), in the set the game shows there."""
        snowy = self.is_snowy(cx, cy)
        chunk_set = "b" if snowy else "a"
        c = self.chunk_of(cx, cy, snowy)
        img = Image.new("RGBA", (256, 256), (0, 0, 0, 255))
        count = len(self.block_tiles)
        for layer in layers:
            base = c + self.layer1 * layer
            for y in range(16):
                for x in range(16):
                    w = self.word(base, x, y)
                    if w is None:
                        continue
                    b = w & 0xFFFF
                    if b < count:
                        set_name = self.set_of(self.word(c, x, y)) or chunk_set
                        img.alpha_composite(self.block_image(b, layer, set_name), (x * 16, y * 16))
        return img

    def shown_words(self):
        """(gx, gy, layer-0 word) for every world cell as shown, chunk by chunk:
        cell() for all of them, without working out each one's chunk anew.
        Chunks the game leaves out have none."""
        for cy in range(self.chunks):
            for cx in range(self.chunks):
                c = self.shown_chunk(cx, cy)
                r0, c0 = (c // 32) * 16, (c % 32) * 16
                for y in range(16):
                    row = self.rows[r0 + y]
                    gy = cy * 16 + y
                    for x in range(min(16, len(row) - c0)):
                        w = row[c0 + x]
                        if w is not None:
                            yield cx * 16 + x, gy, w

    # ---- walkability and regions -------------------------------------------------------

    def _set_attr(self, set_name):
        if set_name not in self._attrs:
            rel = self.sets[set_name][3]
            with open(os.path.join(self.root, rel), encoding="utf-8") as f:
                self._attrs[set_name] = parse_collision(f.read())
        return self._attrs[set_name]

    def _nibble(self, upper, tile, px, py, set_name="a"):
        """Walkability value of 2x2-px unit (px, py) (0..3) of a tile."""
        byte = self._set_attr(set_name)[(0x800 if upper else 0) + tile * 8 + py * 2 + px // 2]
        return (byte >> 4) if px & 1 else (byte & 0xF)

    def _tile_nibbles(self, upper, set_name="a"):
        """Each tile's 16 walkability values (row by row, as _nibble reads them),
        worked out once per layer and set."""
        key = (upper, set_name)
        if key not in self._nibbles:
            tiles = (len(self._set_attr(set_name)) // 2) // 8
            self._nibbles[key] = [[self._nibble(upper, t, px, py, set_name) for py in range(4) for px in range(4)]
                                  for t in range(tiles)]
        return self._nibbles[key]

    def walk_grid(self, cx, cy):
        """64x64 walkability values (one per 4x4 world px) for chunk (cx, cy), set A
        (The Lost Age: each cell's own set). Overlay wins, then ground, else 7."""
        c = self.chunk_of(cx, cy)
        out = [[7] * 128 for _ in range(128)]
        count = len(self.block_tiles)
        for y in range(16):
            for x in range(16):
                w0, w1 = self.word(c, x, y), self.word(c + self.layer1, x, y)
                if w0 is None:
                    continue
                s = self.set_of(w0) or "a"
                upper, lower = self._tile_nibbles(True, s), self._tile_nibbles(False, s)
                lb, hb = w0 & 0xFFFF, (w1 or 0) & 0xFFFF
                lo = self.block_tiles[lb] if lb < count else [0] * 4
                hi = self.block_tiles[hb] if hb < count else [0] * 4
                for k in range(4):
                    hn, ln = upper[hi[k]], lower[lo[k]]
                    top, left = y * 8 + (k >> 1) * 4, x * 8 + (k & 1) * 4
                    for py in range(4):
                        row = out[top + py]
                        for px in range(4):
                            i = py * 4 + px
                            row[left + px] = hn[i] or ln[i] or 7
        return out

    def render_walk(self, cx, cy):
        """256x256 overlay: blocked ground tinted red, the rest clear."""
        g = self.walk_grid(cx, cy)
        small = Image.new("RGBA", (128, 128))
        small.putdata([(0, 0, 0, 0) if WALK_MIN <= v <= WALK_MAX else (230, 60, 50, 120)
                       for row in g for v in row])
        return small.resize((256, 256), Image.NEAREST)

    def render_kind(self, cx, cy, colours):
        """256x256 overlay: each cell tinted by its terrain kind (encounter region)."""
        c = self.chunk_of(cx, cy)
        small = Image.new("RGBA", (16, 16))
        small.putdata([colours.get(((self.word(c, x, y) or 0) >> 24) & self.mask, (0, 0, 0, 0))
                       for y in range(16) for x in range(16)])
        return small.resize((256, 256), Image.NEAREST)

    def chunk_cells(self, cx, cy):
        """[[ground word, overlay word]] for the 16x16 cells of a world chunk, as
        shown (null in a chunk the game leaves out)."""
        c = self.shown_chunk(cx, cy)
        return [[[self.word(c, x, y), self.word(c + self.layer1, x, y)] for x in range(16)] for y in range(16)]


def region_colours():
    """{region: RGBA} tints for The Lost Age's 64 regions: one hue per
    encounter region (region % 20), lighter for each group of 20 after."""
    import colorsys
    out = {}
    for k in range(1, layout.WORLD_REGION_MASK + 1):
        base, group = k % 20, k // 20
        r, g, b = colorsys.hls_to_rgb((base * 0.381966) % 1.0, 0.5 + 0.12 * group, 0.85)
        out[k] = (int(r * 255), int(g * 255), int(b * 255), 100)
    return out


def model():
    """What the world map page needs to know about this game's world."""
    m = {"chunks": layout.WORLD_CHUNKS, "region_mask": layout.WORLD_REGION_MASK,
         "step_last": layout.WORLD_STEP_LAST, "encounter_regions": layout.WORLD_ENCOUNTER_REGIONS,
         "can_add_icons": True}
    if layout.WORLD_REGION_SETS is not None:
        m["colours"] = {k: "rgb({},{},{})".format(*c[:3]) for k, c in region_colours().items()}
    return m


# ---- the world map scene: town icons, step codes, arrival points -----------------------

WORLD_SCENE = 2
ICON_TRIGGER = 100  # touching actor N raises trigger 100 + N


# The Lost Age's town icons: gWorldMapPlaces (layout.WORLD_PLACES), a `place`
# row each, in the main program rather than the world map's overlay.
PLACE_ROW = re.compile(r"^(\s*place\s+)([^\n@]*?)(\s*(?:@[^\n]*)?)$", re.M)
PLACE_FIELDS = ("number", "marker", "map_marker", "sprite", "x", "z", "facing", "shown_flag",
                "visit", "visit_entrance", "to", "to_entrance")


def _places_path(root):
    return os.path.join(root, layout.places_table(root))


def _places_text(root):
    with open(_places_path(root), encoding="utf-8") as f:
        return f.read()


def _places_tsv(root):
    """Whether the places are world_map_places.tsv's rows (since alchemy a5babf8672)."""
    return layout.places_table(root).endswith(".tsv")


def _place_args(root, text):
    """A row's fields as the file writes them, split."""
    return text.split("\t") if _places_tsv(root) else [p.strip() for p in text.split(",")]


def _place_join(root, args):
    return ("\t" if _places_tsv(root) else ", ").join(args)


def _place_line(root, args):
    """A new row's whole line, as the file writes its rows."""
    return _place_join(root, args) + "\n" if _places_tsv(root) else f"\tplace {_place_join(root, args)}\n"


def read_places(root):
    """gWorldMapPlaces' rows, in order: {field: text} with x and z as numbers,
    and `span`, where the row's fields sit in the file. Rows for another
    edition than the editor's are left out."""
    return parse_places(_places_text(root), _places_tsv(root))


def parse_places(text, tsv):
    """read_places for the table's text: world_map_places.tsv's when tsv,
    else world_map_places.s's."""
    if tsv:
        out, at = [], 0
        for n, line in enumerate(text.splitlines(keepends=True)):
            body = line.rstrip("\r\n")
            start, at = at, at + len(line)
            if n == 0 or not body.strip():
                continue  # the header
            args = body.split("\t")
            if len(args) > len(PLACE_FIELDS) and not layout.in_edition(args[len(PLACE_FIELDS)]):
                continue
            row = dict(zip(PLACE_FIELDS, args[:len(PLACE_FIELDS)]))
            if len(row) != len(PLACE_FIELDS):
                continue
            row["x"], row["z"] = int(row["x"], 0), int(row["z"], 0)
            row["span"] = (start, start + len(body))
            out.append(row)
        return out
    start = text.find("gWorldMapPlaces:")
    if start < 0:  # WorldMapPlaces since alchemy d9f01a96fb
        m = re.search(r"^WorldMapPlaces:", text, re.M)
        start = m.start() if m else -1
    if start < 0:
        raise ValueError(tr("Can't find {name} in the game source.", name="gWorldMapPlaces"))
    out = []
    for m in PLACE_ROW.finditer(text, start):
        if not layout.assembled(text, m.start(), start):
            continue  # another edition's row (`.ifdef TLA_EDITION_JA`)
        args = [a.strip() for a in m.group(2).split(",")]
        if len(args) != len(PLACE_FIELDS):
            continue
        row = dict(zip(PLACE_FIELDS, args))
        row["x"], row["z"] = int(row["x"], 0), int(row["z"], 0)
        row["span"] = m.span(2)
        out.append(row)
    return out


def write_places(root, rows):
    """The places table with `rows` ([{field: text}], every field of
    PLACE_FIELDS, in order): each row the table has gets the fields that
    differ, the rest of its line as it was; rows past its last are added
    after it. The editor's update carries a player's icons over with it."""
    text = _places_text(root)
    have = read_places(root)
    if len(rows) < len(have):
        raise ValueError("write_places can't remove rows")
    for i in reversed(range(len(have))):
        a, b = have[i]["span"]
        args = _place_args(root, text[a:b])
        new = [str(rows[i][f]) for f in PLACE_FIELDS]
        if args[:len(PLACE_FIELDS)] != new:
            text = text[:a] + _place_join(root, new + args[len(PLACE_FIELDS):]) + text[b:]
    if len(rows) > len(have):
        _, end = _place_line_span(text, parse_places(text, _places_tsv(root))[-1])
        lines = "".join(_place_line(root, [str(r[f]) for f in PLACE_FIELDS]) for r in rows[len(have):])
        if end and text[end - 1] != "\n":
            lines = "\n" + lines
        text = text[:end] + lines + text[end:]
    atomic_write(_places_path(root), text)


def _sprite_numbers(root):
    from .scenes import enum_values
    try:
        with open(os.path.join(root, layout.SPRITE_NAMES), encoding="utf-8") as f:
            return enum_values(f.read(), "SpriteId")
    except OSError:
        return {}


SHIP_MARKER = 15  # WORLD_MAP_MARKER_SHIP: the ship's row, the last of the original game's
PLACE_COUNT = 128  # MAP_SCREEN_PLACE_COUNT: gWorldMap_PlacedActors' slots
NEW_PLACE = "120"  # the place number the game's own unvisitable icons share


def _entrance_any(row):
    """Whether a place row is visited on arriving by any entrance (visit_entrance -1)."""
    try:
        return int(row["visit_entrance"], 0) == -1
    except ValueError:
        return False


def _number(text):
    try:
        return int(text, 0)
    except ValueError:
        return None


def _new_place_marking(rows, scenes, sprite_name, target_scene, at=None):
    """(number, marker, map_marker, visit) for a gWorldMapPlaces row at index
    `at` (a new one after the last when None) leading to target_scene, so the
    map screen marks it once it's visited: the commonest marker of the other
    places with that picture that have one (none if none has), visited on
    arriving in the target scene (any entrance).

    On arriving, the game (fdWorldMapMarkPlaceVisited) sets the visited flag
    of the first row naming that scene (and that entrance, or any) and stops.
    So the row shares the number (and flag) of the rows that catch that
    scene before it, and of those after it that it would now catch first;
    when they have different numbers, or the shared unvisitable one (120),
    its flag would never be set, so it's the unvisitable kind, unmarked. A
    scene no other row names gets a number no other row has (the row's own,
    if it has one of those), counting down from below 120. With no number
    free, or a scene without a name, it's unmarked too."""
    from collections import Counter
    at = len(rows) if at is None else at
    others = rows[:at] + rows[at + 1:]
    unmarked = (NEW_PLACE, "0", "0", "never")
    sc = next((s for s in scenes.scenes if s["id"] == target_scene), None)
    name = sc and sc.get("name")
    looks = Counter((r["marker"], r["map_marker"]) for r in others if r["sprite"] == sprite_name
                    and (r["marker"], r["map_marker"]) != ("0", "0") and r["marker"] != str(SHIP_MARKER))
    if looks:
        marker, map_marker = looks.most_common(1)[0][0]
    elif any(r["sprite"] == sprite_name for r in others):
        marker, map_marker = "0", "0"  # none of the game's places with it is marked
    else:
        marker, map_marker = "1", "0"
    if not name or (marker, map_marker) == ("0", "0"):
        return unmarked
    shared, caught = [], False
    for r in rows[:at]:  # the rows that catch the scene before it
        if r["visit"] == name:
            shared.append(_number(r["number"]))
            if _entrance_any(r):
                caught = True
                break
    if not caught:
        for r in rows[at + 1:]:  # the rows it would now catch the scene ahead of
            if r["visit"] == name:
                shared.append(_number(r["number"]))
                if _entrance_any(r):
                    break
    if shared:
        numbers = set(shared)
        if len(numbers) == 1 and None not in numbers and numbers != {int(NEW_PLACE)}:
            return str(shared[0]), marker, map_marker, name
        return unmarked
    used = {_number(r["number"]) for r in others}
    own = _number(rows[at]["number"]) if at < len(rows) else None
    if own is not None and 0 < own < int(NEW_PLACE) and own not in used:
        return rows[at]["number"], marker, map_marker, name
    free = next((n for n in range(int(NEW_PLACE) - 1, 0, -1) if n not in used), None)
    if free is None:
        return unmarked
    return str(free), marker, map_marker, name


def stock_places(rows):
    """How many of gWorldMapPlaces' rows are the original game's: through the
    ship's row, after which the editor adds its own (so none renumbers)."""
    ship = next((i for i, r in enumerate(rows) if int(r["marker"], 0) == SHIP_MARKER), None)
    return len(rows) if ship is None else ship + 1


def place_icons(root):
    """The icons as world_places gives them, without where they lead: row i is
    actor i, touching it raises trigger 100 + i (WorldMap_UpdatePlacedActors).
    Its markers are the pause map's (map_marker, 0 none) and the world map's."""
    sprites = _sprite_numbers(root)
    out = []
    rows = read_places(root)
    stock = stock_places(rows)
    for i, r in enumerate(rows):
        sprite = sprites.get(r["sprite"])
        if sprite is None:
            try:
                sprite = int(r["sprite"], 0)
            except ValueError:
                sprite = -1
        out.append({"actor": i, "row": i, "sprite": sprite, "x": r["x"], "z": r["z"], "added": i >= stock,
                    "marker": int(r["marker"], 0), "map_marker": int(r["map_marker"], 0),
                    "place": int(r["number"], 0), "visit": r["visit"]})
    return out


def set_place_position(root, row, x, z):
    """Move gWorldMapPlaces' row to world px (x, z), the rest of the file as it was."""
    rows = read_places(root)
    text = _places_text(root)
    a, b = rows[row]["span"]
    args = _place_args(root, text[a:b])
    args[4], args[5] = str(int(x)), str(int(z))
    atomic_write(_places_path(root), text[:a] + _place_join(root, args) + text[b:])


def world_places(world, project, scenes, names, stock=False):
    """Icons (placements) and step-code cells with where they lead, and the
    arrival points, from the world map scene's tables as the mod sees them
    (with stock, as the original game has them). In The Lost Age the icons
    are gWorldMapPlaces' rows; where everything leads still comes from the
    world map's overlay, and is left unknown (lead None, `leads` False) while
    the editor can't read that overlay."""
    from .doors import DoorEditor
    lead = None
    try:
        de = DoorEditor(project, scenes, names, stock=stock)
        sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
        o = scenes.overlay(sc["overlay"])
        ov = de._read_overrides()
        events = de._tables([o], ov, "events")
        exits = de._tables([o], ov, "exits")

        def lead(trigger):
            kind, scripted = de._exit_kind(events, trigger)
            if kind is None:
                return None
            ex = de._destination(exits, WORLD_SCENE, kind)
            if ex is None:
                return {"kind": kind, "scene": None, "entrance": None, "label": None, "scripted": scripted}
            return {"kind": kind, "scene": ex["scene"], "entrance": ex["entrance"],
                    "label": names.scene_label(ex["scene"]), "scripted": scripted}
    except Exception:
        if layout.WORLD_PLACES is None:
            raise
        lead = None

    if layout.WORLD_PLACES is not None:
        icons = place_icons(project.root)
        for ic in icons:
            ic["lead"] = lead(ICON_TRIGGER + ic["actor"]) if lead else None
    else:
        icons = []
        rows = de._tables([o], ov, "placements")
        main = next((r for _, name, r in rows if name in layout.WORLD_PLACEMENTS), [])
        stock = stock_icons(scenes)
        for i, (actor, r) in enumerate(zip(actor_numbers(main), main)):
            icons.append({"actor": actor, "row": i, "sprite": r["sprite"], "x": r["x"] >> 16, "z": r["z"] >> 16,
                          "lead": lead(ICON_TRIGGER + actor), "added": i >= stock})
    steps, leads = [], {}
    for gx, gy, w in world.shown_words():
        code = (w >> 16) & 0xFF
        if 1 <= code <= layout.WORLD_STEP_LAST:
            if code not in leads:
                leads[code] = lead(code) if lead else None
            steps.append({"gx": gx, "gy": gy, "code": code, "lead": leads[code]})
    steps.sort(key=lambda st: (st["gy"], st["gx"]))  # the order the cell-by-cell scan gave
    arrivals = []
    if lead:
        for _, _, rs in de._tables([o], ov, "entrances", need=False):
            for r in rs:
                if r["entrance"] >= 0 and all(a["entrance"] != r["entrance"] for a in arrivals):
                    arrivals.append({"entrance": r["entrance"], "x": r["x"], "z": r["z"]})
    return {"icons": icons, "steps": steps, "arrivals": arrivals, "leads": lead is not None}


def region_names(world, places, names):
    """{kind: label}: each terrain kind (encounter region) named after the
    places whose icons stand in it."""
    near = {}
    for ic in places["icons"]:
        if ic["lead"] and ic["lead"]["scene"] is not None and ic["x"]:
            kind = region_of(world.cell(ic["x"] // 32, ic["z"] // 32)[0])
            area = (names.places.get(ic["lead"]["scene"]) or {}).get("area_name") or ic["lead"]["label"]
            near.setdefault(kind, [])
            if area not in near[kind]:
                near[kind].append(area)
    out = {}
    for kind in sorted({region_of(w) for row in ground_rows(world) for w in row if w is not None}):
        if kind == 0:
            out[0] = tr("No encounters")
            continue
        towns = near.get(kind, [])
        base = tr("Snowfield") if kind == SNOW_KIND and layout.WORLD_REGION_SETS is None else tr("Region {n}", n=kind)
        out[kind] = (tr("{region} ({places})", region=base,
                        places=", ".join(towns[:3]) + ("…" if len(towns) > 3 else "")) if towns else base)
    return out


def apply_world_edits(world, edits):
    """edits: [{gx, gy, layer, word? | block?, kind?, code?}] in world cells
    (set A). Returns the words they replaced, for undo."""
    before = []
    for e in edits:
        gx, gy, layer = int(e["gx"]), int(e["gy"]), int(e.get("layer", 0))
        n = cells_across()
        if not (0 <= gx < n and 0 <= gy < n and layer in (0, 1)):
            raise ValueError(tr("cell {x},{y} is outside the world", x=gx, y=gy))
        c = world.shown_chunk(gx // 16, gy // 16) + world.layer1 * layer
        w = world.word(c, gx % 16, gy % 16)
        if w is None:
            raise ValueError(tr("That part of the world map is empty in the game, so nothing can be painted there."))
        before.append({"gx": gx, "gy": gy, "layer": layer, "word": w})
        if "word" in e:
            w = int(e["word"]) & 0xFFFFFFFF
            if (w & 0xFFFF) >= len(world.block_tiles) or (layer == 1 and w >> 16):
                raise ValueError("bad cell word")
        if "block" in e:
            b = int(e["block"])
            if not 0 <= b < len(world.block_tiles):
                raise ValueError(f"block {b} doesn't exist")
            w = (w & ~0xFFFF) | b
        if layer == 0 and "kind" in e:
            k = int(e["kind"])
            mask = layout.WORLD_REGION_MASK
            if not 0 <= k <= mask:
                raise ValueError("bad region")
            w = (w & ~(mask << 24)) | (k << 24)
        if layer == 0 and "code" in e:
            k = int(e["code"])
            if not 0 <= k <= 0xFF:
                raise ValueError("bad step code")
            w = (w & ~(0xFF << 16)) | (k << 16)
        world.set_word(c, gx % 16, gy % 16, w & 0xFFFFFFFF)
    world.save()
    return before


def block_atlas(world, layer, cols=64):
    """All blocks of one layer (set A), `cols` per row."""
    n = len(world.block_tiles)
    img = Image.new("RGBA", (cols * 16, ((n + cols - 1) // cols) * 16), (0, 0, 0, 0))
    for b in range(n):
        img.alpha_composite(world.block_image(b, layer), ((b % cols) * 16, (b // cols) * 16))
    return img


def move_icon(project, scenes, names, actor, x, z, move_arrivals=True):
    """Move a town icon to world px (x, z), in every story stage's placement
    table that has it at the same spot. With move_arrivals, the arrival
    points the town's exits use (where the party appears on leaving it) move
    by the same amount, so leaving still puts you beside the icon."""
    from .doors import DoorEditor
    from .modgen import Overrides, generate
    if not (0 <= x < cells_across() * 32 and 0 <= z < cells_across() * 32):
        raise ValueError(tr("that spot is outside the world"))
    if layout.WORLD_PLACES is not None:
        return _move_place(project, scenes, names, actor, x, z, move_arrivals)
    de = DoorEditor(project, scenes, names)
    sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
    o = scenes.overlay(sc["overlay"])
    ov = Overrides(project.root)
    placements = de._tables([o], ov, "placements")
    main = next(r for _, name, r in placements if name in layout.WORLD_PLACEMENTS)
    numbers = actor_numbers(main)
    if actor not in numbers:
        raise ValueError(f"no icon {actor}")
    row = numbers.index(actor)
    old = main[row]
    ox, oz, sprite = old["x"] >> 16, old["z"] >> 16, old["sprite"]
    dx, dz = x - ox, z - oz
    changed = []
    for t in placements:
        _, name, rows = t
        for i, r in enumerate(rows):
            if r["sprite"] == sprite and (r["x"] >> 16, r["z"] >> 16) == (ox, oz) and (name not in layout.WORLD_PLACEMENTS or i == row):
                r["x"], r["z"] = x << 16, z << 16
                if t not in changed:
                    changed.append(t)
    moved = _move_arrivals(project, scenes, names, de, o, ov, actor, dx, dz, changed) if move_arrivals else []
    for oo, name, rows in changed:
        if rows == oo.rows(name):
            ov.remove(oo.id, name)
        else:
            ov.set(oo.id, name, oo.tables[name]["kind"], rows)
    ov.save()
    generate(project.root, scenes, ov)
    return {"actor": actor, "x": x, "z": z, "arrivals_moved": sorted(moved)}


def _move_place(project, scenes, names, actor, x, z, move_arrivals):
    """move_icon for The Lost Age: the icon's gWorldMapPlaces row (which the
    pause map's marker reads too), then the arrival points as move_icon moves
    them, when the editor can read the world map's overlay."""
    from .doors import DoorEditor
    from .modgen import Overrides, generate
    rows = read_places(project.root)
    if not 0 <= actor < len(rows):
        raise ValueError(f"no icon {actor}")
    dx, dz = x - rows[actor]["x"], z - rows[actor]["z"]
    set_place_position(project.root, actor, x, z)
    moved = []
    if move_arrivals and (dx or dz):
        try:
            de = DoorEditor(project, scenes, names)
            sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
            o = scenes.overlay(sc["overlay"])
        except Exception:
            o = None  # the overlay can't be read yet: the icon alone moves
        if o is not None:
            ov = Overrides(project.root)
            changed = []
            moved = _move_arrivals(project, scenes, names, de, o, ov, actor, dx, dz, changed)
            for oo, name, rs in changed:
                if rs == oo.rows(name):
                    ov.remove(oo.id, name)
                else:
                    ov.set(oo.id, name, oo.tables[name]["kind"], rs)
            ov.save()
            generate(project.root, scenes, ov)
    return {"actor": actor, "x": x, "z": z, "arrivals_moved": sorted(moved)}


def _move_arrivals(project, scenes, names, de, o, ov, actor, dx, dz, changed):
    """Move by (dx, dz) the world map's arrival points that the exits of the
    place icon `actor` leads to use (and its area's other parts), adding the
    tables changed to `changed`. The entrances moved."""
    from .connections import Connections
    moved = []
    if dx or dz:
        lead = None
        events = de._tables([o], ov, "events")
        kind, _ = de._exit_kind(events, ICON_TRIGGER + actor)
        ex = de._destination(de._tables([o], ov, "exits"), WORLD_SCENE, kind) if kind is not None else None
        if ex:
            lead = ex["scene"]
        if lead is not None:
            # arrival points that exits from the town (and its other parts) use
            idx = Connections(project, scenes, names).index()
            area = (names.places.get(lead) or {}).get("area_name")
            towns = {s["id"] for s in scenes.scenes
                     if s["id"] == lead or (area and (names.places.get(s["id"]) or {}).get("area_name") == area)}
            nums = {e["entrance"] for t in towns for e in idx.get(t, []) if e["scene"] == WORLD_SCENE}
            for t in de._tables([o], ov, "entrances"):
                for r in t[2]:
                    if r["entrance"] in nums:
                        r["x"], r["z"] = r["x"] + dx, r["z"] + dz
                        if r["entrance"] not in moved:
                            moved.append(r["entrance"])
                        if t not in changed:
                            changed.append(t)
    return moved


# ---- step spots: world cells whose code leads somewhere ---------------------------------

def _step_tables(project, scenes, names):
    from .doors import DoorEditor
    from .modgen import Overrides
    de = DoorEditor(project, scenes, names)
    sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
    o = scenes.overlay(sc["overlay"])
    ov = Overrides(project.root)
    return de, o, ov


def _cells_with_code(world, code):
    return sorted(((gx, gy) for gx, gy, w in world.shown_words() if (w >> 16) & 0xFF == code), key=lambda c: (c[1], c[0]))


def _used_kinds(de, o, events, exits):
    """Exit kinds the world map already uses: in its exits, its exit events, and
    the ones its scene scripts ask for (Import_EventSetExitRequest)."""
    from .doors import EVENT_EXIT
    used = {e["kind"] for _, _, segs in exits for s in segs for e in s.get("exits", [])}
    used |= {r["value"] for _, _, rs in events for r in rs if r["control"] & 0xF == EVENT_EXIT}
    return used | {k for kinds in de._script_kinds(o).values() for k in kinds}


def _drop_exit(de, o, events, exits, kind):
    """Remove the world map's exit of this kind, unless an exit event or a
    scene script still takes it."""
    from .doors import EVENT_EXIT
    if kind is None or any(r["control"] & 0xF == EVENT_EXIT and r["value"] == kind for _, _, rs in events for r in rs):
        return
    if any(kind in kinds for kinds in de._script_kinds(o).values()):
        return
    for _, _, segs in exits:
        for seg in segs:
            if seg.get("scene") == WORLD_SCENE:
                seg["exits"] = [e for e in seg["exits"] if e["kind"] != kind]


def add_step(world, project, scenes, names, gx, gy, target_scene, target_entrance):
    """Make world cell (gx, gy) a step spot leading to the target: a free code
    in the cell, an exit event for it and the exit itself, as a door on a
    place's map is made (doors.py)."""
    from .doors import EVENT_EXIT
    from .sceneedit import EVENTS_END
    de, o, ov = _step_tables(project, scenes, names)
    de._check_target(target_scene, target_entrance)
    if not (0 <= gx < cells_across() and 0 <= gy < cells_across()):
        raise ValueError(tr("cell {x},{y} is outside the world", x=gx, y=gy))
    if (world.cell(gx, gy)[0] >> 16) & 0xFF:
        raise ValueError(tr("Something already happens on that square. Pick another, or change that spot."))
    events = de._tables([o], ov, "events")
    exits = de._tables([o], ov, "exits")
    # Codes from 100 up are the town icons' triggers (100 + actor), so a new
    # spot takes a low code no event and no cell uses yet.
    taken = {r["trigger"] for _, _, rs in events for r in rs}
    taken |= {(w >> 16) & 0xFF for row in ground_rows(world) for w in row if w is not None}
    code = next((c for c in range(1, ICON_TRIGGER) if c not in taken), None)
    used = _used_kinds(de, o, events, exits)
    kind = next((k for k in range(0xFE, 0, -1) if k not in used), None)
    if code is None or kind is None:
        raise ValueError(tr("The world map has no room for more step spots."))
    for _, _, rows in events:
        end = next(i for i, r in enumerate(rows) if r["control"] == EVENTS_END)
        rows.insert(end, {"control": EVENT_EXIT, "trigger": code, "condition": -1, "value": kind})
    de._set_exit(exits, WORLD_SCENE, kind, target_scene, target_entrance)
    apply_world_edits(world, [{"gx": gx, "gy": gy, "layer": 0, "code": code}])
    de._save(ov, events + exits)
    return {"code": code, "kind": kind, "label": names.scene_label(target_scene)}


def remove_step(world, project, scenes, names, gx, gy):
    """Clear the step spot at (gx, gy): every cell with its code, its exit
    event and its exit. Spots a scene script opens can't go."""
    from .doors import EVENT_EXIT
    from .events import EventEditor
    from .sceneedit import EVENTS_END
    de, o, ov = _step_tables(project, scenes, names)
    if not (0 <= gx < cells_across() and 0 <= gy < cells_across()):
        raise ValueError(tr("cell {x},{y} is outside the world", x=gx, y=gy))
    code = (world.cell(gx, gy)[0] >> 16) & 0xFF
    if not code:
        raise ValueError(tr("That square isn't a step spot."))
    events = de._tables([o], ov, "events")
    kind, scripted = de._exit_kind(events, code)
    # A square that also starts a story scene, a message or a search (the
    # game's own world map has several) would lose it with its code.
    other = any(r["control"] != EVENTS_END and r["trigger"] == code and r["control"] & 0xF != EVENT_EXIT
                and not EventEditor._on_actor(r) for _, _, rs in events for r in rs)
    if scripted or other:
        raise ValueError(tr("This spot is part of a story scene: you can change where it leads, but not remove it."))
    if kind is not None:
        exits = de._tables([o], ov, "exits")
        for _, _, rows in events:
            rows[:] = [r for r in rows if not (r["trigger"] == code and r["control"] & 0xF == EVENT_EXIT)]
        _drop_exit(de, o, events, exits, kind)
        de._save(ov, events + exits)
    cells = _cells_with_code(world, code)
    apply_world_edits(world, [{"gx": x, "gy": y, "layer": 0, "code": 0} for x, y in cells])
    return {"code": code, "cells": len(cells)}


# ---- new town icons ------------------------------------------------------------------------

def world_placements(overlay):
    """The world map overlay's main placements table, as this checkout names it."""
    return next((n for n in layout.WORLD_PLACEMENTS if n in overlay.tables), layout.WORLD_PLACEMENTS[0])


FIRST_MARKER_ACTOR = 11  # the pause map's area markers' row i is actor 11 + i (layout.AREA_MARKERS)


def _marker_values(text, at, asm):
    """[(start, end, value)] of the table's values from `at`, each up to and
    including its comma (in .s, its line's end ends one too), until the C
    table's `}` or an .s line that isn't a value. Comments (// and /* */, @
    in .s), blank lines and preprocessor lines (#if, #define...) are skipped,
    and a comma inside a macro's parentheses doesn't end a value."""
    out, i, n = [], at, len(text)
    start, buf, depth = None, [], 0

    def flush(end):
        nonlocal start, buf
        if start is not None:
            value = "".join(buf).strip()
            if asm and value.startswith(".4byte"):
                value = value[len(".4byte"):].strip()
            if value:
                out.append((start, end, value))
        start, buf = None, []

    while i < n:
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        c = text[i]
        if text.startswith("//", i) or (asm and c == "@"):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "#" and start is None and not text[text.rfind("\n", 0, i) + 1:i].strip():
            while True:  # a preprocessor line, with its continuations
                j = text.find("\n", i)
                if j < 0:
                    i = n
                    break
                cont = text[i:j].rstrip().endswith("\\")
                i = j
                if not cont:
                    break
                i += 1
            continue
        if c == "\n" and asm:
            if depth == 0:
                flush(i)
            line_end = text.find("\n", i + 1)
            nxt = text[i + 1:n if line_end < 0 else line_end].split("@")[0].strip()
            # The next label or another directive than .4byte: the table's end.
            if re.match(r"[\w.]+:", nxt) or (nxt.startswith(".") and not nxt.startswith(".4byte")):
                break
            i += 1
            continue
        if depth == 0 and not asm and c == "}":
            break
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "," and depth == 0:
            if start is None:
                start = i
            flush(i + 1)
            i += 1
            continue
        if start is None and not c.isspace():
            start = i
        if start is not None:
            buf.append(c)
        i += 1
    return out


MARKER_MACRO = re.compile(r"[A-Z_]*MARKER\s*\(")  # AREA_MARKER(group, scene): a whole row


def _line_span(text, a, b):
    """(a, b) widened to its whole line(s), newline included, when nothing but
    blanks shares them; else as it is."""
    s = text.rfind("\n", 0, a) + 1
    e = text.find("\n", b)
    e = len(text) if e < 0 else e + 1
    if text[s:a].strip() or text[b:e].strip():
        return a, b
    return s, e


def parse_marker_rows(text, at, asm=False):
    """The pause map's marker rows after `at` (just past the table's `{`, or
    its label in .s): ([{span, values}], where the -1 end starts (its line's
    start when it has the line to itself), or (rows, None) with no -1 end).
    A row is a marker macro (AREA_MARKER(...)) or two values (`0, 0`); its
    span is its whole line when it has the line to itself."""
    values = _marker_values(text, at, asm)
    rows, k = [], 0
    while k < len(values):
        a, b, v = values[k]
        if v == "-1":
            s = text.rfind("\n", 0, a) + 1
            return rows, s if not text[s:a].strip() else a
        if MARKER_MACRO.match(v):
            take = [values[k]]
        else:
            take = values[k:k + 2]
        k += len(take)
        rows.append({"span": _line_span(text, take[0][0], take[-1][1]), "values": [t[2] for t in take]})
    return rows, None


def _marker_start(text, rel):
    """Where the table's rows start in its file's text (past `... Markers[] = {`,
    or the .s label), or None."""
    labels = "|".join(layout.AREA_MARKERS_LABELS)
    if rel.endswith(".c"):
        m = re.search(rf"\b(?:{labels})\s*\[\s*\]\s*=\s*\{{", text)
    else:
        m = re.search(rf"^\s*(?:{labels}):", text, re.M)
    return m.end() if m else None


def _is_empty_marker(row):
    try:
        return len(row["values"]) == 2 and all(int(v, 0) == 0 for v in row["values"])
    except ValueError:
        return False


def marker_rows(root):
    """How many actors the pause-screen map has a marker row for, from actor 11
    up: the rows of gMapScreen_AreaMarkers (gWorldPicture_AreaMarkers before
    2026-11-25) before its -1 end. Rows are `AREA_MARKER(...)` or `0, 0` in C, or
    `.4byte a, b` in field/scripts.s before 2026-11-17."""
    rel = layout.first_existing(root, layout.AREA_MARKERS)
    with open(os.path.join(root, rel), encoding="utf-8") as f:
        text = f.read()
    at = _marker_start(text, rel)
    if at is None:
        raise ValueError(tr("Can't find the pause-screen map's markers ({path}).", path=rel))
    return len(parse_marker_rows(text, at, not rel.endswith(".c"))[0])


def _marker_table(root):
    """(path, text, rows as parse_marker_rows gives them, where the -1 end
    starts) of the pause map's area markers, for the C table
    (map_screen_markers.c) only; None for an older layout, whose markers the
    editor leaves alone."""
    rel = layout.first_existing(root, layout.AREA_MARKERS)
    if not rel or not rel.endswith(".c"):
        return None
    path = os.path.join(root, rel)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    at = _marker_start(text, rel)
    if at is None:
        return None
    rows, end = parse_marker_rows(text, at)
    if end is None:
        return None
    return path, text, rows, end


def _scene_macro(root, scene_name):
    """The C name of a scene (SCENE_VALE for the scene table's Vale), or None."""
    try:
        with open(os.path.join(root, layout.INCLUDE, "scene_ids.h"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    # ((Sint32)&SceneIdVale), and ((s32)&SceneId_Vale) before alchemy d9f01a96fb.
    m = re.search(rf"#define\s+(SCENE_\w+)\s+\(\((?:Sint32|s32)\)\s*&\s*SceneId_?{re.escape(scene_name or '')}\)", text)
    return m.group(1) if m else None


def _marker_for(project, scenes, target_scene):
    """The marker row (`AREA_MARKER(group, SCENE_X)`) for an icon leading to
    target_scene: shown once that scene's area is visited (the game marks a
    scene's area visited on entering it), named after it. None when the scene
    has no C name or area group to mark it by."""
    sc = next((s for s in scenes.scenes if s["id"] == target_scene), None)
    macro = sc and _scene_macro(project.root, sc.get("name"))
    if sc is None or macro is None or sc.get("group") is None:
        return None
    return f"AREA_MARKER({sc['group'] & 0x7F}, {macro})"


def _add_marker(project, scenes, actor, target_scene):
    """Give a new icon (actor) its pause-map marker: shown once its place's
    area is visited, named after the place. Rows for added icons without one
    are left empty. Returns whether it has one."""
    table = _marker_table(project.root)
    marker = _marker_for(project, scenes, target_scene)
    if table is None or marker is None:
        return False
    path, text, rows, end = table
    row = actor - FIRST_MARKER_ACTOR
    if row < len(rows):
        return False  # a row of the game's own: never taken
    lines = ["    0, 0,\n"] * (row - len(rows)) + [f"    {marker},\n"]
    atomic_write(path, text[:end] + "".join(lines) + text[end:])
    return True


def _splice_markers(text, rows, row, replace, stock_rows):
    """text with marker row `row` replaced by `replace` (a row's text, None to
    take it out), and the empty rows the added icons' rows then end with taken
    out too, down to the game's own (stock_rows). Only those rows' spans
    change: comments and blank lines in the table stay as they were."""
    cut = {}  # row index: its new text ("" to take it out)
    if replace is None:
        cut[row] = ""
        left = [i for i in range(len(rows)) if i != row]
    else:
        a, b = rows[row]["span"]
        whole = text[a:b]
        lead = whole[:len(whole) - len(whole.lstrip())] if whole.endswith("\n") else ""
        cut[row] = f"{lead}{replace},\n" if whole.endswith("\n") else f"{replace},"
        left = list(range(len(rows)))
    blank = {row} if replace is not None and re.fullmatch(r"0\s*,\s*0", replace) else set()
    while left and left[-1] >= stock_rows and (left[-1] in blank or (left[-1] != row and _is_empty_marker(rows[left[-1]]))):
        cut[left.pop()] = ""
    for i in sorted(cut, reverse=True):
        a, b = rows[i]["span"]
        text = text[:a] + cut[i] + text[b:]
    return text


def _drop_marker(project, actor, stock_rows):
    """Take an added icon's marker row away (the added icons after it move up
    a row, as their actors do), and empty rows left at the end."""
    table = _marker_table(project.root)
    if table is None:
        return
    path, text, rows, _ = table
    row = actor - FIRST_MARKER_ACTOR
    if row < stock_rows or row >= len(rows):
        return
    atomic_write(path, _splice_markers(text, rows, row, None, stock_rows))


def relink_marker(project, scenes, names, actor, target_scene):
    """An icon the mod added now leads to target_scene: its pause-map marker
    follows (The Broken Seal: its AREA_MARKER row names the new place's area,
    or is emptied when that can't be marked; The Lost Age: its place row is
    visited, numbered and marked as a new one leading there would be).
    Returns whether it's marked now, or None for one of the game's own icons:
    their markers are drawn for where the game put them, so changing where one
    leads leaves its marker (and the place it's named after) as it was."""
    if layout.WORLD_PLACES is not None:
        return _relink_place(project, scenes, int(actor), target_scene)
    de, o, ov = _step_tables(project, scenes, names)
    placements = de._tables([o], ov, "placements")
    main = next((r for _, name, r in placements if name in layout.WORLD_PLACEMENTS), None)
    if main is None:
        return None
    numbers = actor_numbers(main)
    stock = stock_icons(scenes)
    if int(actor) not in numbers[stock:]:
        return None
    table = _marker_table(project.root)
    if table is None:
        return None
    path, text, rows, _ = table
    stock_rows = _stock_marker_rows(project, scenes, numbers, stock)
    row = int(actor) - FIRST_MARKER_ACTOR
    marker = _marker_for(project, scenes, target_scene)
    if row < stock_rows:
        return None
    if row >= len(rows):
        return _add_marker(project, scenes, int(actor), target_scene)
    new = _splice_markers(text, rows, row, marker or "0, 0", stock_rows)
    if new != text:
        atomic_write(path, new)
    return marker is not None


def icon_sprites(project, scenes, names):
    """The sprites the game's own town icons use, with their names, commonest first."""
    from collections import Counter
    from .doors import DoorEditor
    if layout.WORLD_PLACES is not None:
        # The world map's own pictures of places (SPRITE_WORLD_MAP_*), not the
        # hidden markers and the ship.
        numbers = _sprite_numbers(project.root)
        counts = Counter(r["sprite"] for r in read_places(project.root)
                         if r["sprite"].startswith("SPRITE_WORLD_MAP_") and r["sprite"] in numbers)
        return [{"sprite": numbers[sp], "name": names.sprite_name(numbers[sp]) or tr("Sprite {n}", n=numbers[sp])}
                for sp, _ in counts.most_common()]
    de = DoorEditor(project, scenes, names)
    sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
    o = scenes.overlay(sc["overlay"])
    main = o.rows(world_placements(o))
    counts = Counter(r["sprite"] for r in main if r["sprite"] > 7 and (r["x"] or r["z"]))
    return [{"sprite": sp, "name": names.sprite_name(sp) or tr("Sprite {n}", n=sp)} for sp, _ in counts.most_common()]


def add_icon(world, project, scenes, names, x, z, sprite, target_scene, target_entrance):
    """A new town icon at world px (x, z), leading to the target. Added after
    every other icon, so none renumbers; its trigger is 100 + its actor."""
    from .doors import EVENT_EXIT
    from .sceneedit import EVENTS_END, FIRST_ACTOR, MAX_ACTOR
    if layout.WORLD_PLACES is not None:
        return _add_place(world, project, scenes, names, x, z, sprite, target_scene, target_entrance)
    de, o, ov = _step_tables(project, scenes, names)
    de._check_target(target_scene, target_entrance)
    if not (0 <= x < 8192 and 0 <= z < 8192):
        raise ValueError(tr("that spot is outside the world"))
    if int(sprite) not in {s["sprite"] for s in icon_sprites(project, scenes, names)}:
        raise ValueError(tr("Pick one of the pictures the game's own towns use."))
    placements = de._tables([o], ov, "placements")
    main = next(r for _, name, r in placements if name in layout.WORLD_PLACEMENTS)
    end = next(i for i, r in enumerate(main) if r["sprite"] < 0)
    actor = FIRST_ACTOR + sum(1 for a in actor_numbers(main) if a >= FIRST_ACTOR)
    if actor > MAX_ACTOR:
        raise ValueError(tr("The world map already has as many icons as the game allows."))
    if actor < FIRST_MARKER_ACTOR + marker_rows(project.root):
        raise ValueError(tr("A new icon here would take another place's pause-screen marker."))
    trigger = ICON_TRIGGER + actor
    events = de._tables([o], ov, "events")
    exits = de._tables([o], ov, "exits")
    if any(r["trigger"] == trigger for _, _, rs in events for r in rs if r["control"] != EVENTS_END) or \
            any((w >> 16) & 0xFF == trigger for row in ground_rows(world) for w in row if w is not None):
        raise ValueError(tr("The world map has no room for another icon."))
    used = _used_kinds(de, o, events, exits)
    kind = next((k for k in range(0xFE, 0, -1) if k not in used), None)
    if kind is None:
        raise ValueError(tr("The world map has no room for another icon."))
    like = next(r for r in main[:end] if r["sprite"] == int(sprite) and (r["x"] or r["z"]))
    main.insert(end, dict(like, sprite=int(sprite), condition=-1, x=int(x) << 16, z=int(z) << 16))
    for _, _, rows in events:
        e_end = next(i for i, r in enumerate(rows) if r["control"] == EVENTS_END)
        rows.insert(e_end, {"control": EVENT_EXIT, "trigger": trigger, "condition": -1, "value": kind})
    de._set_exit(exits, WORLD_SCENE, kind, target_scene, target_entrance)
    main_table = next(t for t in placements if t[1] in layout.WORLD_PLACEMENTS)
    de._save(ov, [main_table] + events + exits)
    marker = _add_marker(project, scenes, actor, target_scene)
    return {"actor": actor, "trigger": trigger, "kind": kind, "label": names.scene_label(target_scene), "marker": marker}


def stock_icons(scenes):
    if layout.WORLD_PLACES is not None:
        return len(read_places(scenes.root))
    sc = next(s for s in scenes.scenes if s["id"] == WORLD_SCENE)
    stock = scenes.overlay(sc["overlay"]).rows(world_placements(scenes.overlay(sc["overlay"])))
    return next((i for i, r in enumerate(stock) if r["sprite"] < 0), len(stock))


def remove_icon(world, project, scenes, names, actor):
    """Take away an icon the mod added, with its exit event and exit. Added
    icons after it move up a number, and their triggers follow them."""
    from .doors import EVENT_EXIT
    from .sceneedit import EVENTS_END
    if layout.WORLD_PLACES is not None:
        return _remove_place(world, project, scenes, names, actor)
    de, o, ov = _step_tables(project, scenes, names)
    placements = de._tables([o], ov, "placements")
    main = next(r for _, name, r in placements if name in layout.WORLD_PLACEMENTS)
    numbers = actor_numbers(main)
    if int(actor) not in numbers:
        raise ValueError(f"no icon {actor}")
    row = numbers.index(int(actor))
    stock = stock_icons(scenes)
    stock_markers = _stock_marker_rows(project, scenes, numbers, stock)
    if row < stock:
        raise ValueError(tr("This is one of the game's own places, so it can't be removed. You can move it, "
                            "or change where it leads."))
    events = de._tables([o], ov, "events")
    exits = de._tables([o], ov, "exits")
    trigger = ICON_TRIGGER + int(actor)
    kind, _ = de._exit_kind(events, trigger)
    del main[row]
    added = {ICON_TRIGGER + a for a in numbers[stock:]}  # only the mod's own icons renumber
    for _, _, rows in events:
        kept = []
        for r in rows:
            if r["control"] != EVENTS_END and r["control"] & 0xF == EVENT_EXIT and r["trigger"] in added \
                    and r["trigger"] >= trigger:
                if r["trigger"] == trigger:
                    continue
                r = dict(r, trigger=r["trigger"] - 1)
            kept.append(r)
        rows[:] = kept
    _drop_exit(de, o, events, exits, kind)
    main_table = next(t for t in placements if t[1] in layout.WORLD_PLACEMENTS)
    de._save(ov, [main_table] + events + exits)
    _drop_marker(project, int(actor), stock_markers)
    return {"actor": int(actor)}


def _stock_marker_rows(project, scenes, numbers, stock):
    """How many marker rows are the game's own: the rows the table has in the
    commit the mod started from (patch.base_commit), when git can show it;
    else through the last one with a marker among the game's own icons' rows
    (the game has icons past its table's end; rows past that belong to icons
    the mod added)."""
    import subprocess
    from . import patch
    table = _marker_table(project.root)
    if table is None:
        return 0
    _, text, rows, _ = table
    rel = layout.first_existing(project.root, layout.AREA_MARKERS)
    from .setup import load_settings
    try:
        settings = load_settings()
    except (OSError, ValueError):
        settings = None
    base = patch.base_commit(project.root, settings)
    if base:
        shown = subprocess.run(["git", "-C", project.root, "show", f"{base}:{rel}"], capture_output=True)
        if shown.returncode == 0:
            try:
                original = shown.stdout.decode("utf-8")
                at = _marker_start(original, rel)
                if at is not None:
                    have, end = parse_marker_rows(original, at)
                    if end is not None:
                        return min(len(rows), len(have))
            except UnicodeDecodeError:
                pass
    own = [a for a in numbers[:stock] if a >= FIRST_MARKER_ACTOR]
    last = min(len(rows), (max(own) - FIRST_MARKER_ACTOR + 1) if own else 0)
    while last and _is_empty_marker(rows[last - 1]):
        last -= 1
    return last


def extend_step(world, project, scenes, names, gx, gy, code):
    """Make world cell (gx, gy) part of the step spot with this code, so the
    spot covers more than one square (as a wide entrance does)."""
    from .doors import EVENT_EXIT
    de, o, ov = _step_tables(project, scenes, names)
    if not (0 <= gx < cells_across() and 0 <= gy < cells_across()):
        raise ValueError(tr("cell {x},{y} is outside the world", x=gx, y=gy))
    if (world.cell(gx, gy)[0] >> 16) & 0xFF:
        raise ValueError(tr("Something already happens on that square. Pick another, or change that spot."))
    code = int(code)
    if not 1 <= code < ICON_TRIGGER or not any(
            r["trigger"] == code and r["control"] & 0xF == EVENT_EXIT for _, _, rs in de._tables([o], ov, "events") for r in rs):
        raise ValueError(tr("That square isn't a step spot."))
    apply_world_edits(world, [{"gx": gx, "gy": gy, "layer": 0, "code": code}])
    return {"code": code, "cells": len(_cells_with_code(world, code))}


# ---- The Lost Age's new town icons: gWorldMapPlaces rows after the ship's ----------------

def _place_line_span(text, row):
    """Where row's whole line sits in the file, its newline included."""
    a, b = row["span"]
    start = text.rfind("\n", 0, a) + 1
    end = text.find("\n", b)
    return start, len(text) if end < 0 else end + 1


def _add_place(world, project, scenes, names, x, z, sprite, target_scene, target_entrance):
    """add_icon for The Lost Age: a gWorldMapPlaces row after the last (the
    original's end with the ship's, so none renumbers), which shows its
    sprite always and is on neither map's list of places, and an exit event
    for its trigger (100 + its row) with the exit, in the world map's overlay."""
    from .doors import EVENT_EXIT
    from .sceneedit import EVENTS_END
    de, o, ov = _step_tables(project, scenes, names)
    de._check_target(target_scene, target_entrance)
    if not (0 <= x < cells_across() * 32 and 0 <= z < cells_across() * 32):
        raise ValueError(tr("that spot is outside the world"))
    by_number = {v: k for k, v in _sprite_numbers(project.root).items()}
    if int(sprite) not in {s["sprite"] for s in icon_sprites(project, scenes, names)} or int(sprite) not in by_number:
        raise ValueError(tr("Pick one of the pictures the game's own towns use."))
    rows = read_places(project.root)
    actor = len(rows)
    if actor >= PLACE_COUNT:
        raise ValueError(tr("The world map already has as many icons as the game allows."))
    trigger = ICON_TRIGGER + actor
    events = de._tables([o], ov, "events")
    exits = de._tables([o], ov, "exits")
    if trigger > 0xFF or any(r["trigger"] == trigger for _, _, rs in events for r in rs if r["control"] != EVENTS_END) or \
            any((w >> 16) & 0xFF == trigger for row in ground_rows(world) for w in row if w is not None):
        raise ValueError(tr("The world map has no room for another icon."))
    used = _used_kinds(de, o, events, exits)
    kind = next((k for k in range(0xFE, 0, -1) if k not in used), None)
    if kind is None:
        raise ValueError(tr("The world map has no room for another icon."))
    text = _places_text(project.root)
    _, end = _place_line_span(text, rows[-1])
    number, marker, map_marker, visit = _new_place_marking(rows, scenes, by_number[int(sprite)], target_scene)
    line = _place_line(project.root, [number, marker, map_marker, by_number[int(sprite)], str(int(x)), str(int(z)),
                                      "FACING_SOUTH", "-1", visit, "-1" if visit != "never" else "-2", "none", "-1"])
    for _, _, rs in events:
        e_end = next(i for i, r in enumerate(rs) if r["control"] == EVENTS_END)
        rs.insert(e_end, {"control": EVENT_EXIT, "trigger": trigger, "condition": -1, "value": kind})
    de._set_exit(exits, WORLD_SCENE, kind, target_scene, target_entrance)
    if end and text[end - 1] != "\n":  # a last row without its newline
        line = "\n" + line
    atomic_write(_places_path(project.root), text[:end] + line + text[end:])
    de._save(ov, events + exits)
    return {"actor": actor, "trigger": trigger, "kind": kind, "label": names.scene_label(target_scene),
            "marker": marker != "0" or map_marker != "0"}


def _remove_place(world, project, scenes, names, actor):
    """remove_icon for The Lost Age: an added gWorldMapPlaces row, its exit
    event and exit; added rows after it move up one, their triggers too."""
    from .doors import EVENT_EXIT
    from .sceneedit import EVENTS_END
    rows = read_places(project.root)
    actor = int(actor)
    if not 0 <= actor < len(rows):
        raise ValueError(f"no icon {actor}")
    stock = stock_places(rows)
    if actor < stock:
        raise ValueError(tr("This is one of the game's own places, so it can't be removed. You can move it, "
                            "or change where it leads."))
    de, o, ov = _step_tables(project, scenes, names)
    events = de._tables([o], ov, "events")
    exits = de._tables([o], ov, "exits")
    trigger = ICON_TRIGGER + actor
    kind, _ = de._exit_kind(events, trigger)
    added = {ICON_TRIGGER + a for a in range(stock, len(rows))}
    for _, _, rs in events:
        kept = []
        for r in rs:
            if r["control"] != EVENTS_END and r["control"] & 0xF == EVENT_EXIT and r["trigger"] in added \
                    and r["trigger"] >= trigger:
                if r["trigger"] == trigger:
                    continue
                r = dict(r, trigger=r["trigger"] - 1)
            kept.append(r)
        rs[:] = kept
    if kind is not None:
        _drop_exit(de, o, events, exits, kind)
    text = _places_text(project.root)
    a, b = _place_line_span(text, rows[actor])
    atomic_write(_places_path(project.root), text[:a] + text[b:])
    de._save(ov, events + exits)
    return {"actor": actor}


def _relink_place(project, scenes, actor, target_scene):
    """relink_marker for The Lost Age: an added gWorldMapPlaces row's number,
    markers and visit follow its new place, as _add_place would give them;
    the rest of its line as it was."""
    rows = read_places(project.root)
    if not 0 <= actor < len(rows) or actor < stock_places(rows):
        return None
    number, marker, map_marker, visit = _new_place_marking(rows, scenes, rows[actor]["sprite"], target_scene, actor)
    text = _places_text(project.root)
    a, b = rows[actor]["span"]
    args = _place_args(project.root, text[a:b])
    for field, value in (("number", number), ("marker", marker), ("map_marker", map_marker), ("visit", visit),
                         ("visit_entrance", "-1" if visit != "never" else "-2")):
        args[PLACE_FIELDS.index(field)] = value
    line = _place_join(project.root, args)
    if line != text[a:b]:
        atomic_write(_places_path(project.root), text[:a] + line + text[b:])
    return marker != "0" or map_marker != "0"
