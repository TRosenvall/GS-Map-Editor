"""Player-facing names and previews (see docs/research/naming.md).

Names (items, places, characters, sprites, flags) and images (item icons, sprite
previews) are read at runtime from the player's own alchemy checkout, so the app
ships neither the game's art nor its text. gsmap/data holds only the editor's
own findings: which picture frame previews each sprite, which flags are free for
new chests, and what each walkability code does, in our words.
"""

import io
import json
import os
import re

from PIL import Image

from . import layout
from . import scenes as scenemod
from .i18n import tr, translate
from .messages import Messages

DATA = os.path.join(os.path.dirname(__file__), "data")

EVENT_TALK, EVENT_EXIT, EVENT_TOUCH, EVENT_SEARCH = 0, 1, 2, 3
SEARCH_CHEST_CONTROL = 19  # SEARCH(1): control & 0x1ff


def _load(name):
    """A data file: the open game's own (data/tla/...) where it has one."""
    path = os.path.join(DATA, layout.GAME, name)
    if layout.GAME == "tbs" or not os.path.exists(path):
        path = os.path.join(DATA, name)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _source(root, rel):
    """A checkout file's text, "" if it's missing (setup hasn't finished, or
    preflight will say what moved): things then show their numbers."""
    try:
        with open(os.path.join(root, rel), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _messages(root):
    try:
        return Messages(root)
    except (OSError, ValueError):  # missing, or not text: preflight says which
        return None


def _message_block(msgs, symbol, count, through=False):
    """Text of up to `count` messages from a linker symbol, game commands
    removed. The next symbol is another block (item rows outrun the item names,
    and the enemies' follow them), unless `through`: The Lost Age's character
    names run on past a label of their own (MsgFieldJenna)."""
    if not msgs:
        return []
    base = next((n for n, e in msgs.entries.items() if e["ctx"] == symbol), None)
    if base is None:
        return []
    out = []
    for n in range(base, base + count):
        e = msgs.entries.get(n)
        if not e or (n > base and not through and e["ctx"] not in (None, "message")):
            break
        out.append(re.sub(r"\{[^}]*\}", "", e["text"]).strip())
    return out


def _read_items(root, msgs):
    """{id: item}: rows of gItem_DefinitionTable in order, named from the text.
    A row whose name is only question marks is a blank the game never hands out."""
    text = _source(root, layout.ITEM_TABLE)
    at = text.find("gItem_DefinitionTable")
    text = text[at if at >= 0 else max(text.find("ItemDefinitionTable"), 0):]  # no g_ since d9f01a96fb
    parts = re.split(r"^\s*\[(ITEM_\w+(?:\s*\.\.\.\s*ITEM_\w+)?)\]\s*=", text, flags=re.M)[1:]  # rows hold nested braces
    # Since 2026-11-17 the table leaves out blank rows and writes the spares as
    # one range, so each row's number comes from its name in enum ItemId;
    # before, every row was written in order.
    numbers = _enum_values(_source(root, layout.ITEM_NAMES), "ItemId")
    by_number = {}
    for i, (name, row) in enumerate(zip(parts[::2], parts[1::2])):
        first, _, last = (n.strip() for n in name.partition("..."))
        start = numbers.get(first, i)
        for n in range(start, numbers.get(last, start) + 1):
            by_number[n] = row
    rows = [by_number.get(i, "") for i in range(max(by_number) + 1)] if by_number else []
    names = _message_block(msgs, "MsgItemName", len(rows))
    items = {}
    for i, row in enumerate(rows):
        kind = re.search(r"\.type\s*=\s*ITEM_TYPE_(\w+)", row)
        icon = re.search(r"\.icon\s*=\s*(\d+)", row)
        name = names[i] if i < len(names) and names[i] else f"item {i}"
        items[i] = {"id": i, "name": name, "type": kind.group(1).lower() if kind else "none",
                    "icon": int(icon.group(1)) if icon else 0, "unused": i >= len(names) or set(name) <= {"?"}}
    return items


def _enum_values(text, enum):
    """{NAME: value} for `enum <enum> { ... }`, counting on from each `= n`."""
    m = re.search(rf"enum {scenemod.enum_pattern(enum)}\s*\{{(.*?)\}}", text, re.S)
    body = re.sub(r"/\*.*?\*/|//[^\n]*", "", m.group(1), flags=re.S) if m else ""
    out, n = {}, 0
    for part in body.split(","):
        e = re.fullmatch(r"\s*(\w+)\s*(?:=\s*(\w+)\s*)?", part)
        if not e:
            continue
        if e.group(2):
            try:
                n = int(e.group(2), 0)
            except ValueError:
                if e.group(2) not in out:
                    continue
                n = out[e.group(2)]
        out[e.group(1)] = n
        n += 1
    return out


def _read_places(root, msgs):
    """{scene id: place}: its name in the scene list, and the area name the
    game's rules give it when no particular entrance is asked about."""
    try:
        scenes = [(s["name"] or "", s["group"]) for s in scenemod.read_scene_table(root)]
    except (OSError, KeyError, ValueError):  # preflight says what moved
        scenes = []
    ids = {name: i for i, (name, _) in enumerate(scenes) if name}
    text = _source(root, layout.first_existing(root, layout.AREA_RULES))
    areas_by_name = scenemod.enum_values(_source(root, layout.AREA_IDS), "AreaId")
    rules = re.findall(r"^\s*(area|scene)_name\s+(\w+)\s*,\s*(-?\w+)\s*,\s*(\d+)", text, re.M)
    by_scene, by_area = {}, {}
    for kind, who, entrance, index in rules:
        if entrance != "-1":
            continue
        if kind == "area":
            if who.lstrip("-").isdigit():
                by_area.setdefault(int(who), int(index))
            elif who in areas_by_name:
                by_area.setdefault(areas_by_name[who], int(index))
        else:
            by_scene.setdefault(ids.get(who, int(who) if who.isdigit() else -1), int(index))
    highest = max([*by_scene.values(), *by_area.values()], default=0)
    areas = _message_block(msgs, "MsgDebugAreaName", highest + 1)
    places = {}
    for sid, (name, area) in enumerate(scenes):
        index = by_scene.get(sid, by_area.get(area, 0))
        area_name = areas[index] if index < len(areas) else None
        places[sid] = {
            "id": sid, "symbol": name or None,
            # An unnamed scene's label is "Scene 12", in the editor's language (Names._label).
            "label": re.sub(r"(?<=[a-z0-9])(?=[A-Z])(?<!Mc)", " ", name) if name else None,
            # Bracketed names are the game's notes on empty slots, not places.
            "area_name": None if not area_name or area_name.startswith("(") else area_name,
        }
    return places


def _read_sprites(root):
    """{id: sprite}: the frames we preview, named from enum SpriteId. A row the
    game's source hasn't named yet keeps its number."""
    enum = re.search(r"enum " + scenemod.enum_pattern("SpriteId") + r"\s*\{(.*?)\}", _source(root, layout.SPRITE_NAMES), re.S)
    body = re.sub(r"/\*.*?\*/|//[^\n]*", "", enum.group(1), flags=re.S) if enum else ""
    names, n = {}, 0
    for part in body.split(","):
        m = re.fullmatch(r"\s*SPRITE_(\w+)\s*(?:=\s*(\w+)\s*)?", part)
        if not m:
            continue
        if m.group(2):
            try:
                n = int(m.group(2), 0)
            except ValueError:  # an alias of another name: it takes no new number
                continue
        if not m.group(1).isdigit():
            names[n] = re.sub(r"\bMc([a-z])", lambda c: "Mc" + c.group(1).upper(), m.group(1).replace("_", " ").title())
        n += 1
    pictures = _sprite_pictures(root)
    sprites = {}
    for s in _load("sprites.json"):
        sid = s["id"]
        png = pictures.get(sid) if pictures is not None else layout.SPRITE_PICTURE.format(id=sid)
        sprites[sid] = {**s, "name": names.get(sid),  # None: sprite_name() says "Sprite 12"
                        "png": png if s.get("has_image") else None}
    # Sprites the mod made (the Sprites page, mod/names.json): their first picture.
    from . import sprites as spritesmod
    try:
        sheets = spritesmod.Sprites(root)
        for sid, label in sheets.labels().items():
            row = sheets.get(sid)
            strip = sheets.strip(row)
            if strip and row["width"] and os.path.exists(spritesmod.strip_path(root, strip)):
                sprites[sid] = {"id": sid, "has_image": True, "mirrored": False, "name": label,
                                "frame": {"x": 0, "y": 0, "w": row["width"], "h": row["height"]},
                                "png": os.path.relpath(spritesmod.strip_path(root, strip), root)}
    except (OSError, ValueError):
        pass  # the game's own sprites still list
    return sprites


def _sprite_pictures(root):
    """{id: picture path} from sprites.tsv, whose rows are the sprite ids in
    order and whose pictures column names graphics/sprite/<name>.png (two ids
    can share one: BALD_MAN_IN_RED_KALAY draws BALD_MAN_IN_RED's). None when
    the checkout has no sprites.tsv: then sprite n is spr_<n>.png."""
    try:
        with open(os.path.join(root, layout.SPRITE_TABLE), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    head = lines[0].split("\t")
    col = head.index("pictures") if "pictures" in head else None
    out = {}
    for sid, line in enumerate(lines[1:]):
        cells = line.split("\t")
        name = cells[col].split(":")[0].strip() if col is not None and col < len(cells) else ""
        if name and name != "-":
            out[sid] = f"{layout.SPRITE_PICTURE_DIR}/{name.lower()}.png"
    return out


_FLAGS = {}  # flags.h path -> (mtime, names)


def flag_values(source, made_up=True):
    """{name: number} of flags.h's FLAG_ defines: a number, another flag, or
    since alchemy 3a55647bcc a range macro's member (FLAG_AREA_TEMP(0x00) is
    FLAG_AREA_TEMP_FIRST + 0). The scene's and area's own flags have no
    defines of their own there any more: each unnamed one takes the name
    older checkouts gave it (FLAG_SCENE_TEMP_55), unless made_up is False:
    those names are for showing, and the game's source can't use them."""
    values, ranges = {}, {}
    for name, arg, value in re.findall(r"^#define\s+(FLAG_\w+)(\(\w+\))?\s+([^/\n]*?)\s*(?:$|//)", source, re.M):
        if arg:
            m = re.fullmatch(r"\((FLAG_\w+)\s*\+\s*\(\w+\)\)", value)
            if m:
                ranges[name] = m.group(1)
            continue
        m = re.fullmatch(r"(FLAG_\w+)\((0[xX][0-9a-fA-F]+|\d+)\)", value)
        try:
            if re.fullmatch(r"0[xX][0-9a-fA-F]+|\d+", value):
                values[name] = int(value, 0)
            elif value in values:
                values[name] = values[value]
            elif m and ranges.get(m.group(1)) in values:
                values[name] = values[ranges[m.group(1)]] + int(m.group(2), 0)
        except ValueError:
            pass
    for macro in ("FLAG_SCENE_TEMP", "FLAG_AREA_TEMP") if made_up else ():
        first, last = values.get(macro + "_FIRST"), values.get(macro + "_LAST")
        if macro in ranges and first is not None and last is not None:
            named = {v for k, v in values.items() if not re.search(r"_(FIRST|LAST)$", k)}
            for n in range(first, last + 1):
                if n not in named:
                    values.setdefault(f"{macro}_{n - first:02X}", n)
    return values


def read_flag_names(root):
    """{flag number: its name in flags.h}; the first name of a shared number."""
    path = os.path.join(root, layout.FLAG_NAMES)
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return {}
    cached = _FLAGS.get(path)
    if not cached or cached[0] != stamp:
        names = {}
        values = flag_values(_source(root, layout.FLAG_NAMES))
        # A range's bounds (FLAG_AREA_TEMP_FIRST) only where nothing else names the flag.
        for name, value in sorted(values.items(), key=lambda kv: re.search(r"_(FIRST|LAST)$", kv[0]) is not None):
            names.setdefault(value, name)
        cached = _FLAGS[path] = (stamp, names)
    return cached[1]


class Names:
    def __init__(self, root):
        self.root = root
        msgs = _messages(root)
        self.collision = _load("collision.json")["ranges"]
        self.items = _read_items(root, msgs)
        self.sprites = _read_sprites(root)
        self.places = _read_places(root, msgs)
        self.characters = _message_block(msgs, "MsgCharacterName", layout.CHARACTERS, through=True)
        self.free_chest_flags = _load(layout.FREE_CHEST_FLAGS)["free_chest_flags"]
        # Names the mod gives its own scenes (games/tbs/src/mod/names.json).
        mod_names = os.path.join(root, layout.MOD, "names.json")
        if os.path.exists(mod_names):
            try:
                with open(mod_names, encoding="utf-8") as f:
                    for sid, label in json.load(f).get("scenes", {}).items():
                        p = self.places.setdefault(int(sid), {"id": int(sid)})
                        p["label"], p["area_name"] = label, None
            except (OSError, ValueError, AttributeError, TypeError):
                pass  # only names: the places still work, under their own
        self._png_cache = {}
        self._icon_paths = None  # icon number -> picture, see _item_icon_path

    # ---- lookups ------------------------------------------------------------

    def item_name(self, item_id):
        it = self.items.get(item_id)
        return it["name"] if it else tr("item {n}", n=item_id)

    def sprite_name(self, sprite_id):
        """A sprite's name from enum SpriteId, "Sprite 12" if it has none, or
        None if there's no such sprite."""
        s = self.sprites.get(sprite_id)
        if s is None:
            return None
        return s.get("name") or tr("Sprite {n}", n=sprite_id)

    @staticmethod
    def _label(scene_id, p):
        """A place's label; a scene the scene list leaves unnamed is "Scene 12"."""
        return p.get("label") or (tr("Scene {n}", n=scene_id) if "symbol" in p else None)

    def place(self, scene_id):
        p = self.places.get(scene_id)
        if not p:
            return tr("scene {n}", n=scene_id)
        return p.get("area_name") or self._label(scene_id, p) or tr("scene {n}", n=scene_id)

    def scene_label(self, scene_id):
        """Area name plus the scene's own label, e.g. "Vale · Vale Home"."""
        p = self.places.get(scene_id)
        if not p:
            return tr("scene {n}", n=scene_id)
        area, label = p.get("area_name"), self._label(scene_id, p)
        if area and label and area != label:
            return f"{area} · {label}"
        return area or label or tr("scene {n}", n=scene_id)

    def find_value(self, value):
        """A chest/search value (FIND_*) in words."""
        kind, arg = value & 0x00F00000, value & 0xFFFF
        if kind == 0x00100000:
            return self.item_name(arg)
        if kind == 0x00200000:
            return tr("{n} coins", n=arg)
        if kind == 0x00300000:
            return tr("Psynergy Stone")
        if kind == 0x00400000:
            return tr("message {n}", n=arg)
        if kind == 0x00500000:
            return tr("Mimic")
        return f"{value:#x}"

    def client_tables(self):
        """Everything the UI needs to name things, in one payload."""
        return {
            # Walkability brushes: data/collision.json keeps them in English;
            # tools/extract_strings.py collects their names and meanings.
            "collision": [dict(r, name=translate(r["name"]), meaning=translate(r["meaning"])) for r in self.collision],
            "items": [
                {"id": i, "name": it["name"], "type": it.get("type"), "unused": it.get("unused", False)}
                for i, it in sorted(self.items.items())
            ],
            "sprites": [
                {"id": i, "name": self.sprite_name(i), "has_image": s.get("has_image", False)}
                for i, s in sorted(self.sprites.items())
            ],
            "scenes": [
                {"id": i, "label": self.scene_label(i), "area": p.get("area_name")}
                for i, p in sorted(self.places.items())
            ],
            "characters": self.characters,
            "free_chest_flags": self.free_chest_flags,
            "terrain": self._terrain_tables(),
        }

    def _terrain_tables(self):
        """The two tables some square shapes read (walk.height_at), for the
        Height panel's picture: {"lerp": the rounded square's weights,
        "index": which sample each pixel of a slanted edge takes}. None when
        the checkout's tables can't be read; the picture then shows those
        shapes flat."""
        from .walk import _tables
        try:
            lerp, index = _tables(self.root)
        except (OSError, ValueError):
            return None
        return {"lerp": lerp, "index": index}

    # ---- images from the player's checkout -----------------------------------

    def _png(self, rel):
        """The picture at rel, kept while the file's time stays the same (the
        Sprites page can change a strip). Shared between the server's
        threads, so it's read whole and its file closed before it's kept, and
        a newer one takes the older's place: treat it as read-only."""
        path = os.path.join(self.root, rel)
        stamp = os.stat(path).st_mtime_ns
        hit = self._png_cache.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        with Image.open(path) as f:
            f.load()
            img = f.copy()
        self._png_cache[path] = (stamp, img)
        return img

    @staticmethod
    def _rgba(img):
        """Indexed PNG -> RGBA with palette index 0 transparent."""
        if img.mode == "P":
            out = img.convert("RGBA")
            mask = Image.new("L", img.size)  # from raw indices, not palette colours
            mask.putdata([0 if v == 0 else 255 for v in img.getdata()])
            out.putalpha(mask)
            return out
        return img.convert("RGBA")

    def _item_icon_path(self, icon):
        """Icon n is gItemIcons' n-th label, whose .incbin names its picture
        (item_long_sword.icon4, built from item_long_sword.png); a checkout
        without that table numbers its pictures item_001.png."""
        if self._icon_paths is None:
            # Built whole, then kept: the server asks for several icons at once,
            # and a thread must never see the table half made.
            paths = {}
            listed = os.path.join(self.root, layout.ITEM_ICON_LIST)
            if os.path.exists(listed):  # list.tsv: the table, then the picture's name
                folder = os.path.dirname(layout.ITEM_ICON_LIST)
                with open(listed, encoding="utf-8") as f:
                    names = [r[1] for r in (line.rstrip("\n").split("\t") for line in f)
                             if len(r) > 1 and r[0] in ("gItemIcons", "ItemIcons")]
                paths = {n: f"{folder}/{name}.png" for n, name in enumerate(names)}
            else:
                paths = self._icon_paths_from_table()
            self._icon_paths = paths
        return self._icon_paths.get(icon) or layout.ITEM_ICON.format(icon=icon)

    def _icon_paths_from_table(self):
        """{icon: picture} from gItemIcons in menu_icons.s (before list.tsv)."""
        paths = {}
        try:
            from .project import EDITION, _preprocess
            with open(os.path.join(self.root, layout.ITEM_ICONS), encoding="utf-8") as f:
                text = _preprocess(f.read(), {EDITION})  # some pictures differ by edition
        except OSError:
            text = ""
        table = re.search(r"^g?ItemIcons:\s*\n((?:\s*\.4byte\s+\w+\s*\n)+)", text, re.M)
        files = dict(re.findall(r"^(\w+):\s*\n\s*\.incbin\s+\"([^\"]+)\"", text, re.M))
        for n, label in enumerate(re.findall(r"\.4byte\s+(\w+)", table.group(1) if table else "")):
            if label in files:
                paths[n] = os.path.splitext(files[label])[0] + ".png"
        return paths

    def item_icon_png(self, item_id):
        it = self.items.get(item_id)
        icon = it["icon"] if it else 0
        img = self._png(self._item_icon_path(icon))
        buf = io.BytesIO()
        self._rgba(img).save(buf, "PNG")
        return buf.getvalue()

    def sprite_png(self, sprite_id):
        s = self.sprites.get(sprite_id)
        if not s or not s.get("has_image") or not s.get("png"):
            return None
        f = s["frame"]
        pic = self._png(s["png"]).crop((f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]))
        from .sprites import game_palette
        pal = game_palette(self.root) if pic.mode == "P" else None
        if pal:  # the game's own sprite colours: a strip's palette is a copy the build ignores
            flat = [v for c in pal for v in c]
            pic.putpalette(flat + (pic.getpalette() or [])[len(flat):])
        img = self._rgba(pic)
        if s.get("mirrored"):
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    # ---- per-map legend --------------------------------------------------------

    def map_legend(self, scene_list, scenes):
        """{collision code: [descriptions]} for codes the scene tables give a
        meaning to. scene_list: scenes using the map (Scenes rows)."""
        legend = {}

        def add(code, text):
            lst = legend.setdefault(code, [])
            if text not in lst:
                lst.append(text)

        from .modgen import Overrides
        ov = Overrides(self.root)

        def rows(o, name):  # a table as the mod build sees it
            over = ov.get(o.id, name)
            return over["rows"] if over else o.rows(name)

        from .doors import STEP_CUE, script_exit_kinds
        from .sceneedit import scene_tables
        tbs = os.path.join(self.root, layout.SRC)
        script_kinds = {}
        for sc in scene_list:
            o = scenes.overlay(sc["overlay"])
            exit_tables = [rows(o, n) for n, t in o.tables.items() if t["kind"] == "exits" and t["editable"]]
            only = scene_tables(tbs, o, "events", sc["name"])  # this room's, not its overlay's others
            for name, t in o.tables.items():
                if t["kind"] != "events" or not t["editable"] or (only is not None and name not in only):
                    continue
                for r in rows(o, name):
                    control = r["control"]
                    if control == 0xFFFFFFFF:
                        break
                    kind, code = control & 0xF, r["trigger"] & 0xFF
                    if kind == EVENT_EXIT:
                        dest = self._exit_destination(sc["id"], r["value"], exit_tables)
                        add(code, tr("Exit → {place}", place=dest) if dest else tr("Exit (kind {n})", n=r["value"]))
                    elif kind == EVENT_SEARCH and (control & 0x1FF) == SEARCH_CHEST_CONTROL:
                        add(code, tr("Chest: {what}", what=self.find_value(r["value"])))
                    elif kind == EVENT_SEARCH:
                        v = r["value"]
                        add(code, tr("Search: {what}", what=self.find_value(v)) if v & 0x00F00000 else tr("Search: scripted"))
                    elif kind == EVENT_TOUCH and r["value"] < 0x10000:
                        add(code, tr("Touch: shows a message"))
                    elif kind == EVENT_TOUCH:
                        # A door script asks for one exit kind (read from the scene's C, as the Doors tool does),
                        # in this scene: Mikasalla's ladder takes another exit in each scene it is in.
                        kinds = script_kinds.setdefault((o.id, sc["name"]), script_exit_kinds(
                            os.path.join(self.root, layout.SRC), o, sc["name"])).get(r["value"] & ~1, [])
                        kind = code if kinds == [STEP_CUE] else kinds[0] if len(kinds) == 1 else None  # see doors.STEP_CUE
                        dest = self._exit_destination(sc["id"], kind, exit_tables) if kind is not None else None
                        add(code, tr("Door to {place}", place=dest) if dest else tr("Scripted event"))
        return legend

    def _exit_destination(self, scene_id, exit_kind, exit_tables):
        """As Scene_TakeExit: the kind's exit, else the scene's first exit's scene."""
        first = None
        for rows in exit_tables:
            for seg in rows:
                if seg.get("scene") != scene_id:
                    continue
                for ex in seg.get("exits", []):
                    if ex["kind"] in (exit_kind, 0xFF):
                        return self.scene_label(ex["scene"])
                if first is None and seg.get("exits"):
                    first = seg["exits"][0]["scene"]
        return tr("{place} (by default)", place=self.scene_label(first)) if first is not None else None
