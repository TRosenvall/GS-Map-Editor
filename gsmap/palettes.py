"""Palettes: the colours a place, the world map, a picture or every sprite is
drawn with, for the Colours panel. Change a colour, or save the palette as a
picture to recolour in any art program and bring it back.

A palette is one of six things, named by a target string:
- "place:N"   the palette file map N draws its tiles with (graphics/tileset/
              palette/NAME.pal), 14 rows of 16; other places may share it;
- "world:S"   world map graphics set S's palette (graphics/world_map/
              palette_S.pal);
- "sprites"   the 224 colours every field sprite shares (graphics/palettes/
              basic.pal); the strips' own PNG palettes are copies the build
              ignores, left as they are (gsmap.sprites draws with basic.pal),
              so a mod changes one file, not every strip;
- "image:REL" a picture on the Images page (REL under graphics/), whose PNG
              palette the build turns into the game's (NAME.gbapal from
              NAME.png): only its palette chunk changes. An animation's
              pictures NAME_01.png and on share NAME_00.png's colours: their
              palette chunks are kept the same as its;
- "battle:REL" a battle sprite (a monster's picture, or a BATTLE_/WEAPON_
              sprite's strip, REL under graphics/): drawn with the sprites'
              colours (basic.pal), so those are written (gsmap.battlepal);
- "portrait:NAME" a portrait (graphics/ui/icons/NAME.png), packed by the
              icon bank with its own 16 colours: its palette chunk changes.

Older checkouts keep palette files as pictures (NAME.png, a pixel a colour);
gsmap.palfile reads and writes either.

The game shows 32 levels of red, green and blue, so every colour is put to the
nearest one it can show (a multiple of 8, as the game's own files have it)
before it's written. Nothing else changes: the stock game stays the same
unless a colour does.

A palette saved as a picture is a grid of squares, 16 a row, a row of the
palette each; one brought back may be that grid at any size, or a JASC-PAL
file. Each square's middle pixel is its colour.
"""

import collections
import copy
import io
import os
import re

from PIL import Image

from . import battlepal, images, layout, palfile
from .fsio import atomic_write
from .i18n import N_, tr, translate

CELL = 16  # pixels a colour, in a saved palette picture
KINDS = ("place", "world", "sprites", "image", "battle", "portrait")


# What each world map graphics set draws (layout.WORLD_SETS, WORLD_REGION_SETS).
WORLD_SET_NAMES = {
    "tbs": {"a": N_("ordinary land"), "b": N_("snowy land")},
    "tla": {"a": N_("ordinary land"), "b": N_("tropical land"), "c": N_("snowfields"), "d": N_("blizzard land")},
}


def world_sets():
    """The world map's palettes: [{key, name}], in the editor's language."""
    names = WORLD_SET_NAMES.get(layout.GAME, {})
    return [{"key": s, "name": translate(names[s]) if s in names else s} for s in sorted(layout.WORLD_SETS or {})]


def snap(rgb):
    """The nearest colour the game can show: each of red, green and blue a
    multiple of 8, up to 248."""
    return tuple(min(31, (max(0, min(255, int(v))) + 4) // 8) * 8 for v in rgb[:3])


def parse(target):
    """(kind, key) of a target string, or ValueError."""
    kind, _, key = (target or "").partition(":")
    if kind not in KINDS or (kind == "sprites") != (key == ""):
        raise ValueError(tr("There's no palette {name}.", name=target))
    return kind, key


class Palettes:
    """Reading and writing palettes in one checkout (layout already selected).
    `project` is the place editor's Project (for place palettes), `scenes`
    its scene index (for colours a place's code changes), both optional for
    the other kinds."""

    def __init__(self, root, project=None, scenes=None):
        self.root, self.project, self.scenes = root, project, scenes

    # -- where each palette lives --------------------------------------------------

    def _place(self, key):
        """(the place, or the place as drawn with another of its gMaps rows
        for "N@ROW", and the palette file it draws with)."""
        number, _, row = key.partition("@")
        info = self.project and self.project.maps.get(number)
        if info is None:
            raise ValueError(tr("There's no place {name}.", name=number))
        if row:
            try:
                info = self.project.variant(info, int(row))
            except (KeyError, ValueError):
                raise ValueError(tr("There's no palette {name}.", name="place:" + key)) from None
        try:
            return info, self.project.palette_path(info)
        except FileNotFoundError:
            raise ValueError(tr("This place has no colours of its own to change.")) from None

    def place_sets(self, number):
        """The palettes a place switches between, for the panel's choice:
        [{target, name}], its own first. Empty for a place with one."""
        info = self.project and self.project.maps.get(number)
        sets = self.project.colour_sets(info) if info else []
        if len(sets) < 2:
            return []
        out = [{"target": f"place:{number}", "name": tr("Usual colours")}]
        for n, (row, label) in enumerate(sets[1:], 1):
            out.append({"target": f"place:{number}@{row}",
                        "name": tr("Other colours {n}", n=n) + f" ({_label_name(label)})"})
        return out

    def _world(self, key):
        sets = layout.WORLD_SETS or {}
        if key not in sets:
            raise ValueError(tr("There's no palette {name}.", name="world:" + key))
        path = palfile.source(os.path.join(self.root, layout.WORLD_GRAPHICS), sets[key][2])
        if not os.path.exists(path):
            raise ValueError(tr("There's no palette {name}.", name="world:" + key))
        return path

    def _sprites(self):
        path = palfile.source(os.path.join(self.root, layout.SRC, "graphics", "palettes"), "basic")
        if not os.path.exists(path):
            raise ValueError(tr("Couldn't find the sprites' colours."))
        return path

    def file(self, target):
        """The file a target's colours are written to."""
        kind, key = parse(target)
        if kind == "place":
            return self._place(key)[1]
        if kind == "world":
            return self._world(key)
        if kind == "sprites":
            return self._sprites()
        if kind == "battle":
            battlepal.battle_path(self.root, key)  # one the game draws in battle, or ValueError
            return self._sprites()
        if kind == "portrait":
            return battlepal.portrait_path(self.root, key)
        return images.Images(self.root).path(key)

    # -- reading ------------------------------------------------------------------

    def colours(self, target):
        """Every colour of the palette, [(r, g, b)]."""
        kind, key = parse(target)
        path = self.file(target)
        if kind in ("image", "portrait"):
            with Image.open(path) as img:
                pal = img.getpalette() or []
            return [tuple(pal[i:i + 3]) for i in range(0, len(pal) // 3 * 3, 3)]
        return [tuple(c) for c in palfile.colours(path)]

    def describe(self, target):
        """What the Colours panel shows: {target, kind, key, file, colours,
        shared (place numbers drawn with the same palette, for a place), used
        (rows a place's blocks use), ui (rows the game's menus own), written
        ({row: "file:line"} the scene code changes), notes [words],
        transparent (whether each row's colour 0 is see-through), backdrop
        (whether colour 0 is the backdrop instead)}.

        A place's tiles are 16-colour: each row's colour 0 is see-through,
        and row 0's, the backdrop, shows wherever no tile is drawn. The world
        map's are 256-colour (gsmap.world): only colour 0 is special, and it's
        the backdrop."""
        kind, key = parse(target)
        path = self.file(target)
        cols = self.colours(target)
        out = {"target": target, "kind": kind, "key": key, "file": os.path.relpath(path, self.root),
               "colours": [list(c) for c in cols], "shared": [], "used": [], "ui": [], "written": {},
               "notes": [], "transparent": kind != "world", "backdrop": kind in ("place", "world"),
               "sets": []}
        if kind == "place":
            from .tileset import ROWS, scene_colour_writes
            info, mine = self._place(key)
            p = self.project
            out["sets"] = self.place_sets(info.number)
            out["shared"] = sorted({m.number for m in p.palette_users(mine) if m.number != info.number},
                                   key=_number_order)
            try:
                out["used"] = sorted({(e >> 12) & 15 for row in p.load_metatiles(info).rows for e in row} - {14, 15})
            except (OSError, ValueError):
                pass
            out["ui"] = [r for r in range(ROWS, (len(cols) + 15) // 16)]
            written, why = scene_colour_writes(p, self.scenes, info)
            out["written"] = {r: w for r, w in written.items() if r and w != "backdrop"}
            if why:
                out["notes"].append(why)
            if out["written"]:
                out["notes"].append(tr("This place's scene code sets some of its colours while the game runs "
                                       "(rows {rows}): those rows may not show your colours at times.",
                                       rows=", ".join(str(r) for r in sorted(out["written"]))))
            if out["sets"]:
                out["notes"].append(tr("This place switches to other colours at times (for the story): "
                                       "pick which colours to change above."))
            out["notes"].append(tr("Row 0's first colour is the backdrop, shown wherever no tile is drawn."))
            out["notes"].append(tr("Each other row's first colour is see-through."))
        elif kind == "world":
            others = sorted(s for s in (layout.WORLD_SETS or {}) if s != key)
            if others:
                out["notes"].append(tr("The world map draws each kind of land with its own colours; this is one "
                                       "of {n}.", n=len(others) + 1))
        elif kind == "sprites":
            out["notes"].append(tr("Every person, creature and object in the field is drawn with these colours, "
                                   "so a change here shows on all of them."))
            out["notes"].append(tr("Each row's first colour is see-through."))
        elif kind in ("battle", "portrait"):
            self._describe_battle(out, kind, key)
        else:
            runs = battlepal.run_siblings(path)
            if runs:
                out["notes"].append(tr("This is the first of {n} pictures of an animation that share these colours: "
                                       "a change shows on all of them.", n=len(runs) + 1))
            out["notes"].append(tr("Each row's first colour is see-through where the picture is drawn over "
                                   "others."))
        return out

    def _describe_battle(self, out, kind, key):
        """describe() for a battle sprite (uses: the colours it draws with,
        users: {colour: what else is drawn with it}, names: the enemies it
        draws) or a portrait (names: where the game shows it)."""
        if kind == "portrait":
            p = battlepal.portraits(self.root)[key]
            out["names"] = [p["name"]]
            out["notes"].append(tr("This portrait has its own 16 colours: a change here shows only on it."))
            if len(p["slots"]) > 1:
                out["notes"].append(tr("The game shows this portrait in {n} places: a change shows in all of them.",
                                       n=len(p["slots"])))
            out["notes"].append(tr("The first colour is see-through."))
            return
        info = battlepal.battle_pictures(self.root)[key]
        with Image.open(battlepal.battle_path(self.root, key)) as img:
            hist = img.histogram()
        n = len(out["colours"])
        out["uses"] = [c for c in range(1, min(n, len(hist))) if hist[c]]
        users = battlepal.sprite_colour_users(self.root)
        me = battlepal.label_text(info["label"])
        out["users"] = {}
        others = set()
        for c in out["uses"]:
            names = [t for t in (battlepal.label_text(u) for u in users.get(c, [])) if t != me]
            others.update(names)
            out["users"][c] = names[:8] + ([tr("and {n} more", n=len(names) - 8)] if len(names) > 8 else [])
        plain = [e for e, v in info["enemies"] if v == 0]
        varied = [e for e, v in info["enemies"] if v]
        out["names"] = plain + varied
        if info["enemies"]:
            out["notes"].append(tr("This picture draws: {names}.", names=", ".join(out["names"])))
        out["notes"].append(tr("Battle sprites are drawn with the same {n} colours as every sprite in the game, "
                               "in battle and in the field: a colour changed here changes everything drawn with it.",
                               n=n))
        if others:
            out["notes"].append(tr("This one uses {n} of them (marked), which {m} other sprites use too: pick a colour "
                                   "to see which.", n=len(out["uses"]), m=len(others)))
        if varied:
            out["notes"].append(tr("{names} draw this picture with other colours of these, picked by a fixed "
                                   "table: a change here may show on them differently, or not at all.",
                                   names=", ".join(varied)))
        out["notes"].append(tr("The first colour is see-through."))

    # -- writing ------------------------------------------------------------------

    def set_colours(self, target, new):
        """Write the palette as `new` [[r, g, b]] (as many colours as it
        holds), each put to the nearest the game can show. Through the
        editor's transaction, so Undo puts the old file back. Returns
        {changed: number of colours that differ, colours: as written}."""
        kind, key = parse(target)
        old = self.colours(target)
        if not isinstance(new, list) or len(new) != len(old) or not all(
                isinstance(c, (list, tuple)) and len(c) >= 3 and all(isinstance(v, int) for v in c[:3]) for c in new):
            raise ValueError(tr("Those colours don't fit this palette: it has {n}.", n=len(old)))
        # Only the colours that change are put to ones the game can show: the
        # others are written back exactly as they were.
        new = [tuple(a) if tuple(c[:3]) == tuple(a) else snap(c) for a, c in zip(old, new)]
        changed = sum(1 for a, b in zip(old, new) if tuple(a) != b)
        if changed:
            path = self.file(target)
            if kind in ("image", "portrait"):
                _write_png_palette(path, new)
                # An animation's other pictures carry copies of its first's colours (the build reads
                # NAME_00's): kept the same, where they were.
                for other in battlepal.run_siblings(path) if kind == "image" else []:
                    with Image.open(other) as img:
                        theirs = img.getpalette() or []
                    if [tuple(theirs[i:i + 3]) for i in range(0, len(theirs) // 3 * 3, 3)] == [tuple(c) for c in old]:
                        _write_png_palette(other, new)
            else:
                palfile.write_colours(path, new)
        return {"changed": changed, "colours": [list(c) for c in new]}

    # -- as a picture ---------------------------------------------------------------

    def picture(self, target, cell=CELL):
        """The palette as a PNG grid: 16 squares a row, a palette row each."""
        cols = self.colours(target)
        rows = (len(cols) + 15) // 16
        img = Image.new("RGB", (16 * cell, rows * cell), (0, 0, 0))
        for n, rgb in enumerate(cols):
            img.paste(tuple(rgb), ((n % 16) * cell, (n // 16) * cell, (n % 16 + 1) * cell, (n // 16 + 1) * cell))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    # -- which colour each pixel of a preview is ------------------------------------

    def slots(self, target, sprite=None, frame=0):
        """The Colours panel's preview of target (a place as drawn, a
        sprite's picture `frame`, the picture itself) as a PNG of the same
        size whose pixels say which colour of the palette each is: red its
        number, blue 255 where it shows none of them (nothing drawn, or
        see-through). The panel recolours by number then, so two colours
        alike stay apart. ValueError where there's no such preview."""
        kind, key = parse(target)
        n = len(self.colours(target))
        if kind == "place":
            number, mask = _place_slots(self.project, self._place(key)[0])
        elif kind == "image" or (kind == "sprites" and sprite is not None):
            if kind == "image":
                path = self.file(target)
                box = None
            else:
                from . import sprites as spritesmod
                info = spritesmod.Sprites(self.root).info(int(sprite))
                w, h = info["width"], info["height"]
                f = max(0, min(int(frame), info["frames"] - 1))
                path, box = spritesmod.strip_path(self.root, info["strip"]), (0, f * h, w, f * h + h)
            with Image.open(path) as img:
                if img.mode != "P":
                    raise ValueError(tr("There's no palette {name}.", name=target))
                img.load()
                pic = img.crop(box) if box else img
                number = Image.frombytes("L", pic.size, pic.tobytes())  # the colour numbers, not the colours
            # A sprite's colour 0 is see-through; a picture's is shown.
            mask = number.point([0 if kind == "sprites" and v == 0 else 255 for v in range(256)])
        elif kind in ("battle", "portrait"):
            pic = self._battle_picture(kind, key)
            number = Image.frombytes("L", pic.size, pic.tobytes())
            mask = number.point([0] + [255] * 255)  # colour 0 is see-through
        else:
            raise ValueError(tr("There's no palette {name}.", name=target))
        mask = Image.composite(mask, Image.new("L", mask.size, 0), number.point([255 if v < n else 0 for v in range(256)]))
        out = Image.merge("RGB", (number, Image.new("L", number.size, 0), mask.point([255] + [0] * 255)))
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def _battle_picture(self, kind, key):
        """A battle sprite's first pictures side by side, or a portrait, as an
        indexed image (its colour numbers)."""
        if kind == "battle":
            return battlepal.battle_frames(self.root, key)
        with Image.open(battlepal.portrait_path(self.root, key)) as img:
            img.load()
            if img.mode != "P":
                raise ValueError(tr("There's no palette {name}.", name="portrait:" + key))
            return img.copy()

    def preview(self, target):
        """A battle sprite or portrait drawn in its colours now, colour 0
        see-through, as a PNG: the Colours panel's preview (slots() gives its
        colour numbers)."""
        kind, key = parse(target)
        if kind not in ("battle", "portrait"):
            raise ValueError(tr("There's no palette {name}.", name=target))
        pic = self._battle_picture(kind, key)
        flat = [v for c in self.colours(target) for v in c[:3]]
        pic.putpalette(flat + [0] * (768 - len(flat)))
        out = pic.convert("RGBA")
        out.putalpha(Image.frombytes("L", pic.size, pic.tobytes()).point([0] + [255] * 255))
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def export(self, target, folder):
        """The palette's picture saved in folder; its path."""
        kind, key = parse(target)
        name = {"place": "place-" + key.replace("@", "-other-"), "world": f"world-map-{key}", "sprites": "sprites",
                "image": key[:-4].replace("/", "-") if key.endswith(".png") else key.replace("/", "-"),
                "battle": "battle-" + (key[:-4] if key.endswith(".png") else key).replace("/", "-"),
                "portrait": "portrait-" + key}[kind]
        data = self.picture(target)  # first: a palette that can't be read leaves no empty file
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, re.sub(r"[^\w.-]", "_", name) + "-colours.png")
        atomic_write(out, data)
        return out

    def read_picture(self, target, data):
        """The colours of a palette picture or JASC-PAL file brought in, as
        many as the palette holds, each put to the nearest the game can show:
        ([[r, g, b]], {changed, rounded: how many weren't colours the game can
        show})."""
        old = self.colours(target)
        n = len(old)
        text = data[:16].decode("ascii", "replace") if data else ""
        if text.startswith(palfile.JASC):
            lines = data.decode("ascii", "replace").splitlines()
            try:
                count = int(lines[2])
                got = [tuple(int(v) for v in line.split()[:3]) for line in lines[3:3 + count]]
                if any(len(c) < 3 for c in got):
                    raise ValueError
            except (ValueError, IndexError):
                raise ValueError(tr("That palette file can't be read.")) from None
        else:
            try:
                img = Image.open(io.BytesIO(data), formats=["PNG", "GIF", "BMP"])
                if img.width * img.height > 4096 * 4096:
                    raise ValueError(tr("That picture is too big."))
                img.load()
            except (OSError, SyntaxError, Image.DecompressionBombError):
                raise ValueError(tr("That doesn't look like a PNG, GIF or BMP picture, or a palette file.")) from None
            rows = (n + 15) // 16
            cell = img.width // 16 if img.width % 16 == 0 else 0
            if not cell or img.height != rows * cell:
                raise ValueError(tr("The picture must be a grid of 16 squares a row and {rows} rows, as Save "
                                    "colours… makes it (any size of square). This one is {w}×{h} pixels.",
                                    rows=rows, w=img.width, h=img.height))
            rgb = img.convert("RGB")
            got = [rgb.getpixel(((i % 16) * cell + cell // 2, (i // 16) * cell + cell // 2)) for i in range(n)]
        if len(got) < n:
            raise ValueError(tr("That palette has {got} colours; this one needs {n}.", got=len(got), n=n))
        got = got[:n]
        # As set_colours: a colour brought back as it was stays exactly that, even
        # one the game would show rounded; only changed ones are put to the game's.
        new = [tuple(a[:3]) if tuple(c[:3]) == tuple(a[:3]) else snap(c) for a, c in zip(old, got)]
        return [list(c) for c in new], {"changed": sum(1 for a, b in zip(old, new) if tuple(a[:3]) != b),
                                        "rounded": sum(1 for a, b in zip(got, new) if tuple(a[:3]) != b)}


def _number_order(n):
    return (0, int(n)) if str(n).isdigit() else (1, str(n))


def _place_slots(project, info):
    """The place as drawn (Project.render), as (each pixel's colour number,
    255 where one is drawn): drawn the same way with a palette whose colour
    n is (n, 255, 0), so the numbers come out where the colours would. A
    copy of the project for that, its own sheets kept apart: nothing of the
    project's changes."""
    view = copy.copy(project)
    coded = [[(r * 16 + c, 255, 0) for c in range(16)] for r in range(len(project.palette_rows(info)))]
    view.palette_rows = lambda _info: coded
    view._sheet_cache = collections.OrderedDict()
    number, drawn, _b, _a = view.render(info).split()
    return number, drawn.point([255 if v == 255 else 0 for v in range(256)])


def _write_png_palette(path, colours):
    """The PNG at path with its palette chunk's colours replaced; every other
    chunk, the pixels and the number of palette entries kept exactly."""
    with open(path, "rb") as f:
        data = f.read()
    chunks = images._chunks(data)
    plte = dict(chunks).get(b"PLTE")
    if plte is None:
        raise ValueError(tr("That picture has no colours to change."))
    n = len(plte) // 3
    body = bytearray(plte)
    for i, rgb in enumerate(colours[:n]):
        body[3 * i:3 * i + 3] = bytes(int(v) for v in rgb[:3])
    parts = [data[:8]] + [images._chunk(kind, bytes(body) if kind == b"PLTE" else b) for kind, b in chunks]
    atomic_write(path, b"".join(parts))


def _label_name(label):
    """A palette's directory label as a short name: TilesetPaletteGarohRoomsB
    -> GarohRoomsB."""
    m = re.match(r"Tileset_?(?:Palette_?)?(\w+?)(?:_?Palette)?$", label or "")
    return m.group(1) if m else (label or "")
