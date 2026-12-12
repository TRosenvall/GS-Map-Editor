"""Field sprites for the Sprites page: which ones there are, their pictures,
and replacing or recolouring a sprite's pictures.

A sprite is a row of graphics/sprite/sprites.tsv (its number is its row):
its picture size, and the sprite whose pictures and whose animations it uses
(itself, another, or none). A sprite's pictures are one PNG strip,
graphics/sprite/<name>.png, the pictures one under another at the row's size;
pictures.tsv can draw a sprite with another's strip. Every strip is an 8-bit
indexed PNG on the same 224-colour palette, which the build ignores: it keeps
the colour numbers, and the game supplies the colours. Colour 0 is
transparent.

So a picture brought in is matched, pixel by pixel, to the nearest of those
224 colours, and written with the palette the other strips carry. Nothing else
changes: the sprite's row, its animations and every place using it stay as
they are, and the stock game stays the same unless a strip is changed.
"""

import io
import json
import os
import re
import struct
import zlib

from PIL import Image

from . import layout, picfit
from .fsio import atomic_write
from .fsio import remove as fsio_remove
from .i18n import tr

COLUMNS = ("sprite", "width", "height", "scale", "draw", "adjust_x", "adjust_y", "box_x", "box_y", "codec",
           "pictures", "animations", "animation_count")
MAX_PIXELS = 4096 * 4096  # a picture brought in, before it's decoded
ALPHA_CUT = 128           # less opaque than this is transparent


def _names_path(root):
    return os.path.join(root, layout.MOD, "names.json")


def _table_path(root):
    return os.path.join(root, layout.SPRITE_TABLE)


def _dir(root):
    return os.path.join(root, layout.SPRITE_PICTURE_DIR)


def read_table(root):
    """[{id, name, width, height, codec, pictures, animations, row}] from
    sprites.tsv, one per row; cells as written."""
    with open(_table_path(root), encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines or tuple(lines[0].split("\t")) != COLUMNS:
        raise ValueError(tr("The sprite table ({path}) has columns the editor doesn't know.",
                            path=layout.SPRITE_TABLE))
    out = []
    for i, line in enumerate(lines[1:]):
        cells = (line.split("\t") + [""] * len(COLUMNS))[:len(COLUMNS)]
        row = dict(zip(COLUMNS, cells))

        def num(key):
            try:
                return int(row[key] or 0)
            except ValueError:
                return 0
        out.append({"id": i, "name": row["sprite"], "width": num("width"), "height": num("height"),
                    "codec": num("codec"), "pictures": row["pictures"].strip(), "animations": row["animations"].strip(),
                    "row": cells})
    return out


def _drawn_with(root):
    """{sprite name: sprite whose strip draws it} from pictures.tsv."""
    path = os.path.join(_dir(root), "pictures.tsv")
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f.read().splitlines()[1:]:
                cells = line.split("\t")
                if len(cells) == 2:
                    out[cells[0]] = cells[1]
    return out


def strip_name(root, sprite, drawn=None):
    """The strip a sprite's pictures come from (a sprite name), or None for
    one with no pictures. A row that names another sprite's pictures uses that
    one's strip; pictures.tsv can point a strip at another file."""
    owner = sprite["pictures"]
    if not owner or owner == "-":
        return None
    drawn = _drawn_with(root) if drawn is None else drawn
    return drawn.get(owner, owner)


def strip_path(root, name):
    return os.path.join(_dir(root), name.lower() + ".png")


def _label(name):
    """The build's label for a sprite's things (ags-graphics spriteLabel):
    BATTLE_ISAAC -> SpriteBattleIsaac, a word in capitals written with one."""
    return "Sprite" + "".join(w[:1].upper() + (w[1:].lower() if w.upper() == w else w[1:])
                              for w in name.split("_") if w)


class Sprites:
    """The sprite table and its strips, read once."""

    def __init__(self, root):
        self.root = root
        self.rows = read_table(root)
        self.drawn = _drawn_with(root)
        self._palette = None

    def get(self, sprite_id):
        if not 0 <= sprite_id < len(self.rows):
            raise ValueError(tr("There's no sprite {n}.", n=sprite_id))
        return self.rows[sprite_id]

    def strip(self, sprite):
        return strip_name(self.root, sprite, self.drawn)

    def _recoloured(self, img, fallback=None):
        """A copy of an indexed picture in the sprites' colours as the game has
        them (a strip's own palette is a copy the build ignores, and may be
        older)."""
        out = img.copy()
        try:
            pal = self.palette()
        except ValueError:
            pal = None
        if pal:
            flat = [v for c in pal for v in c[:3]]
            old = out.getpalette() or fallback or []
            out.putpalette(flat + old[len(flat):])
        elif fallback:
            out.putpalette(fallback)
        return out

    def users(self, name):
        """The sprites drawn from strip `name`: changing it changes all of them."""
        return [s for s in self.rows if self.strip(s) == name]

    def palette(self):
        """The shared 224 colours, [(r, g, b)]: the game's own sprite palette
        (graphics/palettes/basic.pal, which the Colours panel changes), or
        where a checkout has none, the strips' copies."""
        if self._palette is None:
            self._palette = game_palette(self.root)
        if self._palette is None:
            for s in self.rows:
                name = self.strip(s)
                if name and os.path.exists(strip_path(self.root, name)):
                    with Image.open(strip_path(self.root, name)) as img:
                        if img.mode == "P":
                            raw = img.palette.getdata()[1]
                            mode = img.palette.mode
                            step = len(mode)
                            self._palette = [tuple(raw[i:i + 3]) for i in range(0, len(raw), step)]
                            break
            if not self._palette:
                raise ValueError(tr("Couldn't find the sprites' colours."))
        return self._palette

    def summary(self):
        """What the Sprites page lists: every sprite with pictures."""
        out, labels = [], self.labels()
        for s in self.rows:
            name = self.strip(s)
            if not name or not s["width"] or not s["height"]:
                continue
            path = strip_path(self.root, name)
            if not os.path.exists(path):
                continue
            with Image.open(path) as img:
                frames = img.height // s["height"] if s["height"] else 0
            out.append({"id": s["id"], "name": s["name"], "strip": name, "width": s["width"], "height": s["height"],
                        "frames": frames, "shared": len(self.users(name)) > 1, "own": name == s["name"],
                        "label": labels.get(s["id"])})
        return out

    def info(self, sprite_id):
        s = self.get(sprite_id)
        name = self.strip(s)
        if not name:
            raise ValueError(tr("Sprite {n} has no pictures.", n=sprite_id))
        with Image.open(strip_path(self.root, name)) as img:
            frames = img.height // s["height"]
        return {"id": sprite_id, "name": s["name"], "strip": name, "width": s["width"], "height": s["height"],
                "frames": frames, "users": [u["name"] for u in self.users(name)],
                "file": os.path.relpath(strip_path(self.root, name), self.root)}

    def sheet_png(self, sprite_id, transparent=True):
        """The sprite's whole strip as a PNG, colour 0 transparent (or kept,
        for a picture to edit elsewhere and bring back)."""
        s = self.get(sprite_id)
        name = self.strip(s)
        if not name:
            return None
        with Image.open(strip_path(self.root, name)) as img:
            img.load()
            img = self._recoloured(img)
            out = _shown(img) if transparent else img
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def frame_png(self, sprite_id, frame=0):
        """One picture of the sprite, colour 0 transparent (the list's thumbnails)."""
        info = self.info(sprite_id)
        w, h = info["width"], info["height"]
        frame = max(0, min(frame, info["frames"] - 1))
        with Image.open(strip_path(self.root, info["strip"])) as img:
            img.load()
            out = _shown(self._recoloured(img.crop((0, frame * h, w, frame * h + h))))
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def export(self, sprite_id, folder):
        """The strip, colour 0 transparent, saved in folder as <name>.png to
        draw on elsewhere and bring back; its path."""
        info = self.info(sprite_id)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, info["strip"].lower() + ".png")
        with open(path, "wb") as f:
            f.write(self.sheet_png(sprite_id))
        return path

    # ---- new sprites ----------------------------------------------------------------

    def free_slots(self):
        """Rows the game leaves empty (SPR_004: no size, no pictures, no
        animations), which a new sprite can take without moving any other.
        The Lost Age's table has none: its new sprites are rows after the last
        (appends)."""
        if not os.path.exists(os.path.join(_dir(self.root), "layout.tsv")):
            return []
        return [s for s in self.rows if not s["width"] and not s["height"] and not s["pictures"]
                and not s["animations"] and re.fullmatch(r"SPR_\d+", s["name"])]

    def appends(self):
        """Whether new sprites are rows after the table's last (The Lost Age):
        its sprite lookup stops at its last sprite id, and the mod's hook
        there (modgen.ensure_sprite_hook) lets it read on into them."""
        from .modgen import sprite_hook
        return bool(sprite_hook(self.root)) and len(self.rows) < layout.SPRITE_ID_LIMIT

    def can_add(self):
        return bool(self.free_slots()) or self.appends()

    def bank_room(self, template):
        """(bytes a copy of the template takes in the sprite bank, bytes the
        last build left free after the bank), from the build's files; None
        where they can't say. The Lost Age's bank ends where the next starts,
        at a fixed address, so a sprite that doesn't fit stops the build."""
        try:
            with open(os.path.join(self.root, "out", layout.EDITION, layout.EDITION + ".map"),
                      encoding="utf-8", errors="replace") as f:
                text = f.read()
            obj = re.escape(f"{layout.SPRITE_PICTURE_DIR}/sprites.o")
            m = re.search(r"^ \.rodata\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+\S*" + obj + r"\n", text, re.M)
            after = re.compile(r"^ \.rodata\s+0x([0-9a-f]+)\s", re.M).search(text, m.end()) if m else None
            if not after:
                return None
            end, start = int(m.group(1), 16) + int(m.group(2), 16), int(after.group(1), 16)
            if start - end < 4:  # banks packed one after another: no fixed end
                return None
            # Its row, and the labelled pictures and animations of the sprites it draws with.
            labels = {_label(owner) + item for owner, item in ((template["pictures"], "Picture"),
                                                               (template["animations"], "Animation"))
                      if owner and owner != "-"}
            need, counting = 20, False
            with open(os.path.join(_dir(self.root), "sprites.sprites"), encoding="utf-8") as f:
                for line in f:
                    if line.endswith(":\n"):
                        counting = re.sub(r"s?\d*:\n$", "", line) in labels
                    elif counting:
                        directive, _, args = line.strip().partition(" ")
                        need += {".byte": 1, ".2byte": 2, ".4byte": 4}.get(directive, 0) * (args.count(",") + 1)
        except (OSError, ValueError):
            return None
        return need, start - end

    def labels(self):
        """{sprite id: the name the mod gives it} (mod/names.json's sprites)."""
        try:
            with open(_names_path(self.root), encoding="utf-8") as f:
                return {int(k): v for k, v in (json.load(f).get("sprites") or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def new_sprite(self, template_id, label):
        """A new sprite in the first free row, or in The Lost Age a row after
        the last (the mod's sprite hook then reads it: modgen.generate): the
        template's size, a copy of its pictures and its animations, all its
        own. Returns its id."""
        label = (label or "").strip()
        if not label:
            raise ValueError(tr("Give the new sprite a name."))
        slots = self.free_slots()
        appended = not slots and self.appends()
        if not slots and not appended:
            raise ValueError(tr("This game has no free sprite slots, so new sprites can't be added. You can still "
                                "change the pictures, colours and animations of the game's own."))
        template = self.get(template_id)
        strip = self.strip(template)
        if not strip:
            raise ValueError(tr("Sprite {n} has no pictures.", n=template_id))
        if appended:
            room = self.bank_room(template)
            if room and room[0] > room[1]:
                raise ValueError(tr("There's no room left in the game for a copy of this sprite: it needs {need} KB "
                                    "and {free} KB are free. Start from a sprite with fewer pictures.",
                                    need=-(-room[0] // 1024), free=room[1] // 1024))
            n = len(self.rows)
            taken = {s["name"].upper() for s in self.rows}
            while f"SPR_{n:03d}" in taken:
                n += 1
            slot = {"id": len(self.rows), "name": f"SPR_{n:03d}"}
        else:
            slot = slots[0]
        name = slot["name"]
        # The row: the template's size and drawing, this row's own pictures and animations.
        cells = [name] + template["row"][1:10] + [name, name if template["animations"] else "", ""]
        text = open(_table_path(self.root), encoding="utf-8").read()
        if appended:  # after the last row, which The Lost Age's code reads with the mod's hook
            text = text.rstrip("\n") + "\n" + "\t".join(cells).rstrip("\t") + "\n"
        else:
            lines = text.split("\n")
            lines[slot["id"] + 1] = "\t".join(cells).rstrip("\t")
            text = "\n".join(lines)
        atomic_write(_table_path(self.root), text)
        with open(strip_path(self.root, strip), "rb") as f:
            atomic_write(strip_path(self.root, name), f.read())
        if template["animations"]:
            owner = template["animations"]
            with open(_animation_path(self.root, owner), encoding="utf-8") as f:
                atomic_write(_animation_path(self.root, name), f.read())
            listed = os.path.join(_dir(self.root), owner.lower() + ".pictures.tsv")
            if os.path.exists(listed) and owner == strip:
                with open(listed, encoding="utf-8") as f:
                    atomic_write(os.path.join(_dir(self.root), name.lower() + ".pictures.tsv"), f.read())
            # Which animation each game number plays, where the owner lists it.
            numbers = os.path.join(_dir(self.root), owner.lower() + ".animations.tsv")
            if os.path.exists(numbers):
                with open(numbers, encoding="utf-8") as f:
                    atomic_write(os.path.join(_dir(self.root), name.lower() + ".animations.tsv"), f.read())
        # The Broken Seal's bank places only the sprites its layout lists: last, in its last section.
        layout_path = os.path.join(_dir(self.root), "layout.tsv")
        if not appended:
            text = open(layout_path, encoding="utf-8").read()
            rows = [l for l in text.split("\n") if l.strip()]
            section = rows[-1].split("\t")[1] if len(rows) > 1 and "\t" in rows[-1] else ""
            atomic_write(layout_path, text.rstrip("\n") + "\n" + (f"{name}\t{section}" if section else name) + "\n")
        names = {}
        if os.path.exists(_names_path(self.root)):
            try:
                with open(_names_path(self.root), encoding="utf-8") as f:
                    names = json.load(f)
            except (OSError, ValueError):
                names = {}
        names.setdefault("sprites", {})[str(slot["id"])] = label
        os.makedirs(os.path.dirname(_names_path(self.root)), exist_ok=True)
        atomic_write(_names_path(self.root), json.dumps(names, ensure_ascii=False, indent=1) + "\n")
        return slot["id"]

    # ---- animations ------------------------------------------------------------------

    def animations(self, sprite_id):
        """The animations the sprite plays: whose they are, who else plays
        them, the steps, and which picture each number shows."""
        s = self.get(sprite_id)
        owner = s["animations"]
        info = self.info(sprite_id)
        if not owner or owner == "-":
            return {"owner": None, "animations": [], "users": [], "frames": info["frames"]}
        path = _animation_path(self.root, owner)
        if not os.path.exists(path):
            return {"owner": owner, "animations": [], "users": [], "frames": info["frames"], "missing": True}
        users = [u["name"] for u in self.rows if u["animations"] == owner]
        listed = _picture_list(self.root, owner)
        return {"owner": owner, "users": users, "animations": read_animations(path), "frames": info["frames"],
                "pictures": listed, "count": s["row"][12].strip() if len(s["row"]) > 12 else "",
                "numbers": _number_list(self.root, owner), "labels": animation_labels(self.root, owner),
                "file": os.path.relpath(path, self.root)}

    def save_animations(self, sprite_id, animations, numbers=None):
        """Write the animations of the sprite's animation owner, and, given
        `numbers`, its list of which animation each game number plays
        (OWNER.animations.tsv: a number, or OTHER:number). Steps are checked
        against what the build accepts first."""
        got = self.animations(sprite_id)
        if not got["owner"] or got.get("missing"):
            raise ValueError(tr("This sprite has no animations of its own to change."))
        if numbers is None:
            numbers = got["numbers"]
        if numbers is not None:
            numbers = [str(n).strip() for n in numbers]
            problem = self._check_numbers(numbers, len(animations))
            if problem:
                raise ValueError(problem)
        listed = got["pictures"]
        problem = check_animations(animations, len(listed) if listed else got["frames"],
                                   len(numbers) if numbers is not None else None)
        if problem:
            raise ValueError(problem)
        count = len(numbers) if numbers is not None else len(animations)
        # Borrowers that use only the first few must still find them all.
        for u in self.rows:
            if u["animations"] == got["owner"] and len(u["row"]) > 12 and u["row"][12].strip().isdigit() \
                    and int(u["row"][12]) > count:
                raise ValueError(tr("{name} plays the first {n} of these animations, so there must be at least "
                                    "that many.", name=u["name"], n=u["row"][12]))
        path = _animation_path(self.root, got["owner"])
        with open(path, encoding="utf-8") as f:
            header = tuple(f.readline().rstrip("\n").split("\t"))  # as the file spells it
        atomic_write(path, _animation_text(animations, header))
        if numbers is not None or got["numbers"] is not None:
            _write_number_list(self.root, got["owner"], numbers)
        self.__dict__.pop("_script_cache", None)
        return {"users": got["users"]}

    def _check_numbers(self, numbers, scripts):
        if not numbers:
            return tr("A sprite needs at least one animation.")
        if len(numbers) > 255:
            return tr("A sprite can have up to {n} animations.", n=255)
        for i, e in enumerate(numbers):
            who, _, n = e.rpartition(":")
            if not n.isdigit():
                return tr("Number {i} doesn't say which animation it plays.", i=i)
            limit = scripts if not who else len(self._scripts(who))
            if int(n) >= limit:
                return tr("Number {i} plays animation {n}, which isn't there.", i=i, n=e)
        return None

    # ---- bringing a picture in --------------------------------------------------

    def fit(self, sprite_id, png_bytes, frame=None, shape="fit", dither=False):
        """The picture matched to the sprite's strip: (indexed image, report).
        Without `frame` it is the whole strip: its pictures one under another,
        as many as the sprite has or more (pictures added at the end), drawn
        that size or a whole number of times bigger. With `frame`, one
        picture, of any size: brought to the sprite's (picfit.fitted, by
        `shape`). Colours are matched to the sprite colours, blended where
        they fall short with `dither`."""
        info = self.info(sprite_id)
        w, fh, frames = info["width"], info["height"], info["frames"]
        if frame is not None and not 0 <= frame < frames:
            raise ValueError(tr("This sprite has no picture {n}.", n=frame))
        img = picfit.open_picture(png_bytes)
        scale = img.width // w if img.width % w == 0 else 0
        resized = False
        if frame is not None:
            count = 1
            if not scale or img.height != fh * scale:
                scale, resized = 0, True
        else:
            count = img.height // (fh * scale) if scale and img.height % (fh * scale) == 0 else 0
            if count < frames:
                raise ValueError(tr("The picture must be {w}×{h} pixels, the size of this sprite's {frames} pictures "
                                    "one under another (or the same shape drawn 2, 3 or more times bigger; more "
                                    "pictures under them are added). This one is {iw}×{ih}.",
                                    w=w, h=fh * frames, frames=frames, iw=img.width, ih=img.height))
            if count > MAX_PICTURE + 1:
                raise ValueError(tr("A sprite can have up to {n} pictures.", n=MAX_PICTURE + 1))
        h = fh * count
        rgba = img.convert("RGBA")
        if resized:
            rgba = picfit.fitted(rgba, (w, h), shape)
        elif scale > 1:
            rgba = _shrink(rgba, (w, h), scale)
        palette = self.palette()
        out = Image.new("P", (w, h), 0)
        out.putpalette([v for c in palette for v in c])
        px = picfit.match(rgba, palette[1:], dither)  # 1 + place among colours 1..: the colour's own number
        err, opaque = 0, 0
        for q, c in zip(rgba.getdata(), px):
            if c:
                p = palette[c]
                err += (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2
                opaque += 1
        out.putdata(px)
        report = {"scale": scale, "colours": len(set(px) - {0}), "opaque": opaque, "resized": resized,
                  "source": [img.width, img.height], "shape": shape if resized else None,
                  "closeness": round((err / opaque) ** 0.5, 1) if opaque else 0,
                  "added": 0 if frame is not None else count - frames}
        return out, report

    def _placed(self, sprite_id, out, frame):
        """The whole strip with `out` in it: out itself, or out pasted over picture `frame`."""
        if frame is None:
            return out
        info = self.info(sprite_id)
        with Image.open(strip_path(self.root, info["strip"])) as img:
            img.load()
            strip = img.copy()
        strip.paste(out, (0, frame * info["height"]))
        return strip

    def preview(self, sprite_id, png_bytes, frame=None, shape="fit", dither=False):
        """The whole strip as the game would show it with the picture in, and the report."""
        out, report = self.fit(sprite_id, png_bytes, frame, shape, dither)
        buf = io.BytesIO()
        _shown(self._recoloured(self._placed(sprite_id, out, frame))).save(buf, "PNG")
        return buf.getvalue(), report

    def replace(self, sprite_id, png_bytes, frame=None, shape="fit", dither=False):
        """Write the picture over the sprite's strip (or over one of its
        pictures); the report says what else the strip draws."""
        out, report = self.fit(sprite_id, png_bytes, frame, shape, dither)
        info = self.info(sprite_id)
        _write_strip(strip_path(self.root, info["strip"]), self._placed(sprite_id, out, frame), len(self.palette()))
        if report["added"]:
            self._list_added(info["strip"], info["frames"], info["frames"] + report["added"])
        report["users"] = info["users"]
        return report

    # ---- drawing on a picture (the pixel editor) ---------------------------------------

    def pixels(self, sprite_id, frame):
        """One picture's colour numbers, for drawing on in the editor: colour 0
        is transparent, the rest are the 224 shared colours."""
        info = self.info(sprite_id)
        w, h = info["width"], info["height"]
        if not 0 <= frame < info["frames"]:
            raise ValueError(tr("This sprite has no picture {n}.", n=frame))
        with Image.open(strip_path(self.root, info["strip"])) as img:
            img.load()
            px = list(img.crop((0, frame * h, w, frame * h + h)).getdata())
        return {"width": w, "height": h, "pixels": px, "palette": [list(c) for c in self.palette()],
                "transparent": [0], "users": info["users"], "frames": info["frames"]}

    def set_pixels(self, sprite_id, frame, pixels):
        """Write one picture's colour numbers, as drawn in the editor."""
        info = self.info(sprite_id)
        w, h = info["width"], info["height"]
        if not 0 <= frame < info["frames"]:
            raise ValueError(tr("This sprite has no picture {n}.", n=frame))
        colours = len(self.palette())
        if not isinstance(pixels, list) or len(pixels) != w * h \
                or not all(isinstance(v, int) and 0 <= v < colours for v in pixels):
            raise ValueError(tr("That drawing doesn't fit this picture."))
        path = strip_path(self.root, info["strip"])
        with Image.open(path) as img:
            img.load()
            strip = img.copy()
        out = Image.new("P", (w, h))
        out.putdata(pixels)
        strip.paste(out, (0, frame * h))
        _write_strip(path, strip, colours)
        return {"users": info["users"]}

    # ---- adding and removing pictures --------------------------------------------------

    def _list_owners(self, strip):
        """The picture lists (NAME.pictures.tsv) that number the strip's
        pictures: animations reach a picture through its place in the list."""
        owners = sorted({u["animations"] for u in self.users(strip) if u["animations"] not in ("", "-")})
        return [o for o in owners if os.path.exists(os.path.join(_dir(self.root), o.lower() + ".pictures.tsv"))]

    def _list_added(self, strip, old, new):
        """Pictures old..new-1 added at the strip's end: each list names them
        after its own entries, so the animations can use them."""
        for owner in self._list_owners(strip):
            path = os.path.join(_dir(self.root), owner.lower() + ".pictures.tsv")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            atomic_write(path, text.rstrip("\n") + "\n" + "".join(f"{n}\n" for n in range(old, new)))

    def add_picture(self, sprite_id, copy_of):
        """A new picture at the strip's end, a copy of picture `copy_of` to
        draw over; its number in the animations."""
        info = self.info(sprite_id)
        w, fh, frames = info["width"], info["height"], info["frames"]
        if not 0 <= copy_of < frames:
            raise ValueError(tr("This sprite has no picture {n}.", n=copy_of))
        if frames > MAX_PICTURE:
            raise ValueError(tr("A sprite can have up to {n} pictures.", n=MAX_PICTURE + 1))
        path = strip_path(self.root, info["strip"])
        with Image.open(path) as img:
            img.load()
            out = Image.new("P", (w, fh * (frames + 1)), 0)
            out.putpalette(img.getpalette())
            out.paste(img, (0, 0))
            out.paste(img.crop((0, copy_of * fh, w, copy_of * fh + fh)), (0, frames * fh))
        _write_strip(path, out, len(self.palette()))
        self._list_added(info["strip"], frames, frames + 1)
        got = self.animations(sprite_id)
        return len(got["pictures"]) - 1 if got.get("pictures") else frames

    def remove_last_picture(self, sprite_id):
        """Take the strip's last picture away, when no animation shows it."""
        info = self.info(sprite_id)
        w, fh, frames = info["width"], info["height"], info["frames"]
        last = frames - 1
        if frames < 2:
            raise ValueError(tr("A sprite needs at least one picture."))
        owners = sorted({u["animations"] for u in self.users(info["strip"]) if u["animations"] not in ("", "-")})
        lists = {}
        for owner in owners:
            path = _animation_path(self.root, owner)
            if not os.path.exists(path):
                continue
            listed = _picture_list(self.root, owner)
            shown = {int(r["value"]) for rows in read_animations(path) for r in rows
                     if r["command"] == "picture" and r["value"].isdigit()}
            if listed is not None:
                # Only the list's own last entry may name it, and no animation may use that entry.
                at = [i for i, v in enumerate(listed) if v == str(last)]
                if at and (at != [len(listed) - 1] or at[0] in shown):
                    raise ValueError(tr("{name}'s animations show picture {n}, so it can't be taken away.",
                                        name=owner, n=last))
                if at:
                    lists[owner] = listed
            elif last in shown:
                raise ValueError(tr("{name}'s animations show picture {n}, so it can't be taken away.",
                                    name=owner, n=last))
        path = strip_path(self.root, info["strip"])
        with Image.open(path) as img:
            img.load()
            out = img.crop((0, 0, w, fh * last))
            out.putpalette(img.getpalette())
        _write_strip(path, out, len(self.palette()))
        for owner, listed in lists.items():
            lpath = os.path.join(_dir(self.root), owner.lower() + ".pictures.tsv")
            with open(lpath, encoding="utf-8") as f:
                lines = f.read().rstrip("\n").split("\n")
            atomic_write(lpath, "\n".join(lines[:-1]) + "\n")
        return last

    # ---- an animation copied from another sprite --------------------------------------

    def copy_animation(self, target_id, number, source_id, from_number=None):
        """Give the target sprite's animation number `number` a copy of what
        the source plays as `from_number` (the same number by default): the
        pictures it shows, every facing's, added at the end of the target's
        pictures to draw over, and its steps showing them. The target's
        number then plays the copy; what else plays its old animation keeps
        it. Returns {number, pictures: [first new picture number, count],
        users}."""
        from_number = number if from_number is None else from_number
        t, src = self.get(target_id), self.get(source_id)
        owner = t["animations"]
        if not owner or owner == "-" or not os.path.exists(_animation_path(self.root, owner)):
            raise ValueError(tr("This sprite has no animations of its own to change."))
        if not 0 <= number < 255:
            raise ValueError(tr("A sprite can have up to {n} animations.", n=255))
        sslots = self.slots(source_id)
        if not 0 <= from_number < len(sslots) or sslots[from_number]["steps"] is None:
            raise ValueError(tr("{name} has no animation {n}.", name=src["name"], n=from_number))
        tinfo, sinfo = self.info(target_id), self.info(source_id)
        if (tinfo["width"], tinfo["height"]) != (sinfo["width"], sinfo["height"]):
            raise ValueError(tr("{a}'s pictures are {w}×{h} and {b}'s are {w2}×{h2}: an animation can only be copied "
                                "between sprites of the same size.", a=src["name"], b=t["name"], w=sinfo["width"],
                                h=sinfo["height"], w2=tinfo["width"], h2=tinfo["height"]))
        steps = [dict(r) for r in sslots[from_number]["steps"]]
        src_list = _picture_list(self.root, src["animations"]) if src["animations"] not in ("", "-") else None
        tgt_list = _picture_list(self.root, owner)
        src_kind, tgt_kind = _int(src["row"][4]), _int(t["row"][4])

        # The pictures each step shows: its number and the next ones, a picture for each facing.
        kind, wanted = src_kind, []
        for r in steps:
            if r["command"] == "kind":
                kind = _int(r["value"])
            elif r["command"] == "picture":
                g = (_int(r["value"]), KIND_PICTURES.get(kind, 1))
                if g not in wanted:
                    wanted.append(g)
        frames = tinfo["frames"]
        first = len(tgt_list) if tgt_list is not None else frames  # the first new picture's number
        rows, renumber = [], {}
        for v, span in wanted:
            renumber[v] = first + len(rows)
            for k in range(span):
                i = v + k
                if src_list is not None:
                    i = int(src_list[i]) if i < len(src_list) and src_list[i].isdigit() else -1
                rows.append(i if 0 <= i < sinfo["frames"] else -1)
        if first + len(rows) - 1 > MAX_PICTURE or frames + len(rows) > MAX_PICTURE + 1:
            raise ValueError(tr("{name} would have more than {n} pictures with these {k} added.", name=t["name"],
                                n=MAX_PICTURE + 1, k=len(rows)))
        for r in steps:
            if r["command"] == "picture":
                r["value"] = str(renumber[_int(r["value"])])
        if tgt_kind != src_kind and not any(r["command"] == "kind" for r in steps[:1]):
            # The target turns another way: this animation turns as the source's did.
            for r in steps:
                if r["command"] == "jump":
                    r["value"] = str(_int(r["value"]) + 1)
            steps.insert(0, {"command": "kind", "value": str(src_kind), "ticks": ""})

        scripts = [list(a) for a in self._scripts(owner)]
        numbers = _number_list(self.root, owner)
        listed = numbers is not None
        if numbers is None:
            numbers = [str(i) for i in range(len(scripts))]
        cap = t["row"][12].strip() if len(t["row"]) > 12 else ""
        scripts.append(steps)
        new = str(len(scripts) - 1)
        if number < len(numbers):
            numbers[number] = new
        else:
            numbers += [numbers[0]] * (number - len(numbers)) + [new]
        if not listed and numbers == [str(i) for i in range(len(scripts))]:
            numbers = None  # each number its own animation, as without a list
        problem = (self._check_numbers(numbers, len(scripts)) if numbers is not None else None) or check_animations(
            scripts, (len(tgt_list) if tgt_list is not None else frames) + len(rows),
            len(numbers) if numbers is not None else None)
        if problem:
            raise ValueError(problem)

        # The pictures, at the end of the target's strip.
        path = strip_path(self.root, tinfo["strip"])
        w, fh = tinfo["width"], tinfo["height"]
        with Image.open(path) as img, Image.open(strip_path(self.root, sinfo["strip"])) as simg:
            img.load()
            simg.load()
            out = Image.new("P", (w, fh * (frames + len(rows))), 0)
            out.putpalette(img.getpalette())
            out.paste(img, (0, 0))
            for k, i in enumerate(rows):
                if i >= 0:
                    out.paste(simg.crop((0, i * fh, w, i * fh + fh)), (0, (frames + k) * fh))
        _write_strip(path, out, len(self.palette()))
        self._list_added(tinfo["strip"], frames, frames + len(rows))
        apath = _animation_path(self.root, owner)
        with open(apath, encoding="utf-8") as f:
            header = tuple(f.readline().rstrip("\n").split("\t"))
        atomic_write(apath, _animation_text(scripts, header))
        if numbers is not None:
            _write_number_list(self.root, owner, numbers)
        self.__dict__.pop("_script_cache", None)
        note = None
        if cap.isdigit() and number >= int(cap):
            note = tr("{name} plays only its first {n} animation numbers, so it won't play this one.",
                      name=t["name"], n=cap)
        return {"number": number, "pictures": [first, len(rows)], "rows": [frames, len(rows)],
                "users": [u["name"] for u in self.rows if u["animations"] == owner], "note": note}

    # ---- comparing sprites' animations ------------------------------------------------

    def slots(self, sprite_id):
        """The animations the game finds for this sprite, by number, as it
        builds them (sprite.c in alchemy's ags-graphics): the animation owner's
        list, OWNER.animations.tsv, where it has one (a number, or OTHER:number
        for another sprite's), else each of its animations in turn; cut to the
        row's animation_count. [{owner, script, steps}], steps None when the
        animation named isn't there."""
        s = self.get(sprite_id)
        owner = s["animations"]
        if not owner or owner == "-":
            return []
        listed = os.path.join(_dir(self.root), owner.lower() + ".animations.tsv")
        if os.path.exists(listed):
            with open(listed, encoding="utf-8") as f:
                entries = [l.strip() for l in f.read().splitlines()[1:] if l.strip()]
        else:
            entries = [str(i) for i in range(len(self._scripts(owner)))]
        cap = s["row"][12].strip() if len(s["row"]) > 12 else ""
        if cap.isdigit():
            entries = entries[:int(cap)]
        out = []
        for e in entries:
            who, _, n = e.rpartition(":")
            who = who or owner
            scripts = self._scripts(who)
            n = int(n) if n.isdigit() else -1
            out.append({"owner": who, "script": n, "steps": scripts[n] if 0 <= n < len(scripts) else None})
        return out

    def _scripts(self, owner):
        cache = self.__dict__.setdefault("_script_cache", {})
        if owner not in cache:
            path = _animation_path(self.root, owner)
            try:
                cache[owner] = read_animations(path) if os.path.exists(path) else []
            except ValueError:
                cache[owner] = []
        return cache[owner]

    def compare(self, sprite_ids):
        """The animations of several sprites side by side, by the number the
        game plays them by, with what each number is (animation_names). For
        each sprite and number, a state: "own" (an animation of its own),
        "borrowed" (another sprite's), "shared" (one animation played by
        several of its numbers: all but one stand in for something it hasn't
        got), "still" (only number 0's standing picture held, where another
        of the sprites compared moves) or "missing" (no animation this number,
        where another has one). A sprite's holes are its numbers that aren't
        an animation of their own: shared ones but one, still and missing."""
        names = animation_labels(self.root)
        columns = []
        for sid in sprite_ids:
            s = self.get(sid)
            info = self.info(sid) if self.strip(s) else None
            slots = self.slots(sid)
            plays = [play([x["steps"] or [] for x in slots], i)[0] for i in range(len(slots))]
            standing = sorted({p for p, _ in plays[0] if p >= 0}) if plays else []
            users = {}
            for i, x in enumerate(slots):
                users.setdefault((x["owner"], x["script"]), []).append(i)
            cells = []
            for i, x in enumerate(slots):
                pictures = sorted({p for p, _ in plays[i] if p >= 0})
                cell = {"steps": len(x["steps"] or []), "pictures": len(pictures),
                        "ticks": sum(t for _, t in plays[i]), "owner": x["owner"]}
                same = [j for j in users[(x["owner"], x["script"])] if j != i]
                if x["steps"] is None:
                    cell["state"] = "missing"
                elif same:
                    cell["state"], cell["same_as"] = "shared", same
                elif i and standing and pictures == standing:
                    cell["state"] = "still"
                else:
                    cell["state"] = "borrowed" if x["owner"] != s["name"] else "own"
                cells.append(cell)
            columns.append({"id": sid, "name": s["name"], "frames": info["frames"] if info else 0,
                            "count": len(slots), "cells": cells})
        rows = max([c["count"] for c in columns] + [max(names) + 1 if names else 0])
        moves = [any(n < len(c["cells"]) and c["cells"][n]["state"] in ("own", "borrowed")
                     and c["cells"][n]["pictures"] > 1 for c in columns) for n in range(rows)]
        for c in columns:
            for n, cell in enumerate(c["cells"]):
                if cell["state"] == "still" and not moves[n]:
                    cell["state"] = "own"
            seen, holes = set(), 0
            for n in range(rows):
                cell = c["cells"][n] if n < len(c["cells"]) else None
                if cell is None:
                    holes += any(n < len(o["cells"]) and o["cells"][n]["state"] != "missing" for o in columns)
                elif cell["state"] in ("still", "missing"):
                    holes += 1
                elif cell["state"] == "shared":
                    key = min([n] + cell["same_as"])
                    holes += key in seen
                    seen.add(key)
            c["holes"] = holes
        return {"rows": [{"number": n, **names.get(n, {})} for n in range(rows)], "columns": columns}

    def slot_gif(self, sprite_id, number, zoom=2):
        """Animation `number` as the game plays it for this sprite (slots)."""
        slots = self.slots(sprite_id)
        if not 0 <= number < len(slots) or slots[number]["steps"] is None:
            raise ValueError(tr("There's no animation {n}.", n=number))
        return self.animation_gif(sprite_id, number, zoom, animations=[x["steps"] or [] for x in slots])

    # ---- an animation as a GIF --------------------------------------------------------

    def animation_gif(self, sprite_id, number, zoom=3, animations=None):
        """Animation `number` as an animated GIF, `zoom` times bigger, at the
        game's 60 ticks a second: it repeats if the animation loops. Given
        `animations`, it plays those, in this sprite's pictures."""
        got = self.animations(sprite_id)
        anims = got["animations"] if animations is None else animations
        if not 0 <= number < len(anims):
            raise ValueError(tr("There's no animation {n}.", n=number))
        info = self.info(sprite_id)
        w, fh = info["width"], info["height"]
        listed = got.get("pictures")
        shown, repeats = play(anims, number)
        if not shown:
            raise ValueError(tr("Animation {a} shows nothing.", a=number))
        with Image.open(strip_path(self.root, info["strip"])) as img:
            img.load()
            pictures = []
            for n, ticks in shown:
                if listed is not None:
                    n = int(listed[n]) if 0 <= n < len(listed) and listed[n] != "-" else -1
                pic = Image.new("P", (w, fh), 0) if not 0 <= n < info["frames"] else img.crop((0, n * fh, w, n * fh + fh))
                pic = self._recoloured(pic if pic.mode == "P" else pic.convert("P"), img.getpalette())
                pictures.append((pic.resize((w * zoom, fh * zoom), Image.NEAREST), ticks))
        # GIF delays are in hundredths of a second; carry the rounding over so the total stays right.
        frames, durations, owed = [], [], 0.0
        for pic, ticks in pictures:
            owed += ticks * 100 / 60
            cs = max(2, round(owed))
            owed -= cs
            frames.append(pic)
            durations.append(cs * 10)
        buf = io.BytesIO()
        extra = {"loop": 0} if repeats else {}
        frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=durations,
                       transparency=0, disposal=2, optimize=False, **extra)
        return buf.getvalue()

    def export_gif(self, sprite_id, number, folder):
        """Game number `number` (slots) as a GIF, three times bigger, in folder."""
        info = self.info(sprite_id)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{info['strip'].lower()}-animation-{number}.gif")
        body = self.slot_gif(sprite_id, number, zoom=3)
        with open(path, "wb") as f:
            f.write(body)
        return path

    def recolour(self, sprite_id, swaps):
        """Swap colour numbers in the sprite's strip: swaps is {from: to}, each
        one of the 224 (0, transparent, can't be swapped in or out)."""
        info = self.info(sprite_id)
        n = len(self.palette())
        table = list(range(256))
        for a, b in swaps.items():
            a, b = int(a), int(b)
            if not (1 <= a < n and 1 <= b < n):
                raise ValueError(tr("Colours are numbered 1 to {last}.", last=n - 1))
            table[a] = b
        path = strip_path(self.root, info["strip"])
        with Image.open(path) as img:
            img.load()
            out = img.point(table)
            out.putpalette(img.getpalette()[:n * 3])
        _write_strip(path, out, n)
        return {"users": info["users"]}

    def colours_used(self, sprite_id):
        """{colour number: pixels} in the sprite's strip, colour 0 left out."""
        info = self.info(sprite_id)
        with Image.open(strip_path(self.root, info["strip"])) as img:
            counts = img.histogram()
        return {i: c for i, c in enumerate(counts) if c and i}


ANIMATION_COLUMNS = ("animation", "command", "value", "ticks")
ANIMATION_HEADERS = (ANIMATION_COLUMNS, ("animation", "command", "value", "frames"))  # frames before 3a55647bcc
# What each command takes (sprite.c in alchemy's ags-graphics): picture shows
# picture `value` for `ticks`; the others take one number, written where the
# game's own tables write it.
COMMANDS = {"picture": ("value", "ticks"), "wait": ("ticks",), "blank": ("ticks",), "kind": ("value",),
            "play": ("value",), "jump": ("value",), "loop": (), "hold": (), "end": (), "command": ("value", "ticks")}
# hold and end may carry a number the game ignores; it is kept, being in the game's bytes.
OPTIONAL = {"hold": "value", "end": "value"}
MAX_PICTURE = 238  # picture N, N below 239 (the rest are the commands' codes)


# How many pictures a pose has, one for each way it can face, by the facing
# table a sprite's draw column (or an animation's kind step) names: the game's
# ANIMATION_FACING_KIND. A kind with no table shows the one picture.
KIND_PICTURES = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 8: 8, 20: 2, 22: 2, 88: 8}


def _int(v):
    try:
        return int(str(v).strip() or 0)
    except ValueError:
        return 0


def _number_list(root, owner):
    """OWNER.animations.tsv: what each game number plays, or None."""
    path = os.path.join(_dir(root), owner.lower() + ".animations.tsv")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f.read().splitlines()[1:] if l.strip()]


def _write_number_list(root, owner, numbers):
    path = os.path.join(_dir(root), owner.lower() + ".animations.tsv")
    if numbers is None:
        if os.path.exists(path):
            fsio_remove(path)
        return
    atomic_write(path, "animation\n" + "".join(f"{n}\n" for n in numbers))


def _read_names(root):
    try:
        with open(_names_path(root), encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def animation_labels(root, owner=None):
    """{number: {name, about, own}}: the game's names for a person's
    animations (animation_names), with the names given in the editor over
    them: for every sprite (mod/names.json's animations["*"]) and, over
    those, for one sprite's animations (animations[OWNER]). `own` says the
    name was given in the editor."""
    out = {n: dict(v, own=False) for n, v in animation_names(root).items()}
    given = _read_names(root).get("animations") or {}
    for scope in ("*", owner):
        for k, v in (given.get(scope) or {}).items() if scope else ():
            if str(k).isdigit() and isinstance(v, str) and v.strip():
                out.setdefault(int(k), {"name": "", "about": ""})
                out[int(k)].update(name=v.strip(), own=True)
    return out


def set_animation_name(root, number, name, owner=None):
    """Name animation `number` for every sprite (owner None) or for one
    sprite's animations; an empty name goes back to the game's."""
    number = int(number)
    if not 0 <= number < 255:
        raise ValueError(tr("Animations are numbered 0 to {last}.", last=254))
    name = " ".join(str(name or "").split())[:60]
    names = _read_names(root)
    scope = (names.setdefault("animations", {})).setdefault(owner or "*", {})
    if name:
        scope[str(number)] = name
    else:
        scope.pop(str(number), None)
    os.makedirs(os.path.dirname(_names_path(root)), exist_ok=True)
    atomic_write(_names_path(root), json.dumps(names, ensure_ascii=False, indent=1) + "\n")


def animation_names(root):
    """{number: {name, about}} for a person's animation numbers, from the
    game's enum ACTOR_ANIMATION (layout.ACTOR_ANIMATIONS): the name without
    ANIM_, and what its comments say. A comment beside an entry (and the lines
    under it, at the same column) is that entry's; one above an entry, at its
    indent, is that entry's; one indented further is a group's, for each entry
    after it with none of its own. {} without the enum."""
    try:
        with open(os.path.join(root, layout.ACTOR_ANIMATIONS), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {}
    m = re.search(r"typedef\s+enum\s+ACTOR_ANIMATION\s*\{(.*?)\}", text, re.S)
    if not m:
        return {}
    out, block, group, current, column, grouping = {}, [], [], None, None, False
    lines = m.group(1).split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        code, _, note = line.partition("//")
        e = re.match(r"\s*ANIM_(\w+)\s*=\s*(\d*)", code)
        if e:
            indent = len(line) - len(line.lstrip())
            value = e.group(2)
            if not value and i + 1 < len(lines):  # ANIM_X =\n    22, // ...
                i += 1
                line = lines[i]
                code, _, note = line.partition("//")
                value = (re.match(r"\s*(\d+)", code) or [None, ""])[1]
            if not value:
                i += 1
                continue
            mine = [note.strip()] if note.strip() else []
            column = line.index("//") if note.strip() else None
            if not mine and block:
                mine, block = block, []
            current = {"name": " ".join(w.capitalize() for w in e.group(1).split("_")), "own": bool(mine),
                       "about": mine, "indent": indent}
            if mine:
                group = []
            elif group:
                current["about"] = group
            out[int(value)] = current
        elif line.strip().startswith("//"):
            at = line.index("//")
            if current is not None and column is not None and at == column and not block:
                current["about"] = current["about"] + [note.strip()]
            else:
                column = None
                if current is not None and at > current["indent"] and not block:
                    group = group if grouping else []
                    group.append(note.strip())
                    grouping = True
                    i += 1
                    continue
                block.append(note.strip())
        elif line.strip():
            column = None
        grouping = False
        i += 1
    return {n: {"name": v["name"], "about": " ".join(" ".join(v["about"]).split())} for n, v in out.items()}


def _animation_path(root, name):
    return os.path.join(_dir(root), name.lower() + ".tsv")


def _picture_list(root, name):
    """NAME.pictures.tsv: the picture each number shows ("-" none), or None."""
    path = os.path.join(_dir(root), name.lower() + ".pictures.tsv")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f.read().splitlines()[1:] if l.strip()]


def read_animations(path):
    """[[{command, value, ticks}]] of a sprite's animation table, in order."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    if not lines or tuple(lines[0].split("\t")) not in ANIMATION_HEADERS:
        raise ValueError(tr("This sprite's animations ({path}) have columns the editor doesn't know.",
                            path=os.path.basename(path)))
    out, current = [], None
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = (line.strip().split("\t") + ["", "", ""])[:4]
        if cells[0] != current:
            out.append([])
            current = cells[0]
        out[-1].append({"command": cells[1].strip(), "value": cells[2].strip(), "ticks": cells[3].strip()})
    return out


def play(animations, number, limit=600):
    """What animation `number` shows, as the game plays it: ([(picture
    number, ticks)], repeats). Picture -1 is nothing shown. It follows wait,
    blank, jump, play and loop; hold and end stop it."""
    out, anim, step, picture = [], number, 0, -1
    arrived = {(anim, step)}  # where the animation started or a jump landed
    for _ in range(limit):
        rows = animations[anim] if 0 <= anim < len(animations) else []
        if step >= len(rows):
            return out, False
        r = rows[step]
        v = int(r["value"]) if str(r.get("value", "")).isdigit() else 0
        t = int(r["ticks"]) if str(r.get("ticks", "")).isdigit() else 0
        step += 1
        cmd = r["command"]
        if cmd in ("loop", "jump", "play"):
            if cmd == "play":
                anim = v
            step = 0 if cmd != "jump" else v
            if (anim, step) in arrived:  # somewhere it has been: from here on it repeats
                return out, True
            arrived.add((anim, step))
            continue
        if cmd in ("hold", "end"):
            if cmd == "end":
                out.append((-1, 30))
            return out, False
        if cmd in ("picture", "wait", "blank"):
            if cmd == "picture":
                picture = v
            elif cmd == "blank":
                picture = -1
            if t:
                if out and out[-1][0] == picture and cmd == "wait":
                    out[-1] = (picture, out[-1][1] + t)
                else:
                    out.append((picture, t))
    return out, True


def check_animations(animations, pictures, numbers=None):
    """The first problem with these animations, in words, or None: what the
    game's build would refuse, said before it does. `numbers` is how many
    animation numbers the sprite has (its list's length), when it has a list:
    play takes one of those."""
    if not animations:
        return tr("A sprite needs at least one animation.")
    for a, rows in enumerate(animations):
        if not rows:
            return tr("Animation {a} has no steps.", a=a)
        for i, r in enumerate(rows):
            where = tr("Animation {a}, step {i}", a=a, i=i + 1)
            need = COMMANDS.get(r.get("command"))
            if need is None:
                return tr("{where}: unknown step {command}.", where=where, command=r.get("command"))
            for key in ("value", "ticks"):
                v = str(r.get(key, "")).strip()
                if OPTIONAL.get(r["command"]) == key and v:
                    need = need + (key,)
                if key in need and not v.isdigit():
                    return tr("{where}: {command} needs a whole number.", where=where, command=r["command"])
                if key in need and int(v) > 255:
                    return tr("{where}: numbers go up to 255.", where=where)
            if r["command"] == "picture" and (int(r["value"]) > MAX_PICTURE or int(r["value"]) >= pictures):
                return tr("{where}: there's no picture {n}; this sprite has {count}.", where=where, n=r["value"],
                          count=pictures)
            if r["command"] == "jump" and not 0 < int(r["value"]) < min(len(rows), 128):
                return tr("{where}: jump goes to a later step of the same animation, counted from 0.", where=where)
            if r["command"] == "play" and int(r["value"]) >= (numbers if numbers is not None else len(animations)):
                return tr("{where}: there's no animation {n}.", where=where, n=r["value"])
    return None


def _animation_text(animations, header=ANIMATION_COLUMNS):
    lines = ["\t".join(header)]
    for a, rows in enumerate(animations):
        for r in rows:
            need = COMMANDS[r["command"]] + ((OPTIONAL[r["command"]],) if str(r.get(OPTIONAL.get(r["command"]), "")).strip() else ())
            cells = [str(a), r["command"],
                     str(int(r["value"])) if "value" in need else "",
                     str(int(r["ticks"])) if "ticks" in need else ""]
            if r["command"] in ("wait", "blank"):  # their one number sits in the ticks column
                cells[2:] = ["", str(int(r["ticks"]))]
            while len(cells) > 2 and not cells[-1]:
                cells.pop()
            lines.append("\t".join(cells))
    return "\n".join(lines) + "\n"


def _palette_entries(png, colours):
    """The PNG with its palette cut to `colours` entries: Pillow writes 256."""
    out, i = [png[:8]], 8
    while i < len(png):
        n, kind = struct.unpack(">I4s", png[i:i + 8])
        body = png[i + 8:i + 8 + n]
        if kind == b"PLTE":
            body = body[:colours * 3]
        if kind != b"tRNS":
            out.append(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body)))
        i += 12 + n
    return b"".join(out)


def _shrink(rgba, size, scale):
    """Art drawn `scale` times bigger, down to size: each block of pixels
    becomes its most common colour, or transparent where most of it is, so
    pixel art drawn big comes back exactly; a block with no colour in the
    majority (a painting rather than pixel art) takes their average."""
    w, h = size
    src = rgba.load()
    out = Image.new("RGBA", size)
    dst = out.load()
    half = scale * scale / 2
    for y in range(h):
        for x in range(w):
            counts = {}
            for dy in range(scale):
                for dx in range(scale):
                    q = src[x * scale + dx, y * scale + dy]
                    q = (0, 0, 0, 0) if q[3] < ALPHA_CUT else q[:3] + (255,)
                    counts[q] = counts.get(q, 0) + 1
            best, n = max(counts.items(), key=lambda kv: kv[1])
            if n <= half and best[3]:
                inked = [(q, c) for q, c in counts.items() if q[3]]
                total = sum(c for _, c in inked)
                if total > half:
                    best = tuple(round(sum(q[k] * c for q, c in inked) / total) for k in range(3)) + (255,)
            dst[x, y] = best
    return out


_game_palettes = {}


def game_palette(root):
    """The colours the game draws every field sprite with, [(r, g, b)], from
    graphics/palettes/basic.pal (or basic.png in older checkouts); None where
    a checkout has neither. Kept while the file stays the same."""
    from . import palfile
    path = palfile.source(os.path.join(root, layout.SRC, "graphics", "palettes"), "basic")
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if _game_palettes.get(path, (None,))[0] != key:
        try:
            _game_palettes[path] = (key, [tuple(c[:3]) for c in palfile.colours(path)])
        except (OSError, ValueError):
            return None
    return list(_game_palettes[path][1])


def _shown(img):
    """An indexed strip as RGBA, colour 0 transparent, as the game shows it."""
    rgba = img.convert("RGB").convert("RGBA")
    # From the colour numbers themselves: point() on an indexed picture goes
    # through its palette, which Pillow 10 reads differently.
    rgba.putalpha(Image.frombytes("L", img.size, img.tobytes()).point([0] + [255] * 255))
    return rgba


def _write_strip(path, img, colours):
    """An 8-bit indexed PNG of `colours` palette entries and nothing else, as
    the strips are: the build reads the colour numbers and keeps them."""
    img = img.copy()
    pal = img.getpalette()[:colours * 3]
    img.putpalette(pal)
    buf = io.BytesIO()
    img.save(buf, "PNG", bits=8, optimize=False)
    # Through the editor's transaction, so Undo puts the strip back.
    atomic_write(path, _palette_entries(buf.getvalue(), colours))
