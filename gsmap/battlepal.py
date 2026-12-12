"""Battle sprites' and portraits' colours: where the game keeps them, for the
Colours panel (gsmap.palettes) and the Images page.

What the checkout does with each (alchemy's Makefile and tools/ags-graphics):
- Battle sprites, the party's (graphics/sprite/battle_*.png, weapon_*.png)
  and the monsters' (graphics/monster/*.png, NAME.pictures.lz), are 8-bit
  pictures whose colour numbers alone are built: every one is drawn with the
  224 colours all sprites share (graphics/palettes/basic.pal, loaded into the
  sprite palette in battle as in the field). Their PNG palettes are copies the
  build ignores. A monster shown in other colours (a battle sprite row's
  palette, 1 to 5) is the same picture with each colour number swapped for
  another of those 224 (field/sprite_color_tables.c, made for the stock
  colours), so it changes too, though not as a plain swap of the new colours.
  Target "battle:REL": REL a battle picture under graphics/; the colours
  written are basic.pal's, the preview is the picture.
- Portraits (graphics/ui/icons/NAME.png) are 32x32 pictures of 16 colours;
  the icon bank (icons.tsv, icons.icons4) packs each with its own palette,
  read from the PNG. Target "portrait:NAME": only that PNG's palette changes.
- Other pictures (battle effects, summons, battle backgrounds) carry their own
  palette when a list table builds NAME.gbapal (or NAME.strips) from them;
  an animation's pictures NAME_00.png, NAME_01.png... take NAME_00's. Where
  a list table builds a picture with no palette of its own, its colours come
  from elsewhere and changing its PNG palette would do nothing:
  colours_target() says so.
"""

import collections
import os
import re

from PIL import Image

from . import layout, sprites as spritesmod
from .i18n import N_, tr, translate

PALETTE_FORMS = {"gbapal", "strips"}  # forms ags-graphics builds with the picture's own palette
BATTLE_ROWS = ("BATTLE_", "WEAPON_")  # sprite rows drawn in battle
PREVIEW_FRAMES = 4                    # pictures side by side in a battle sprite's preview

_cache = {}


def graphics_dir(root):
    return os.path.join(root, layout.SRC, "graphics")


def _stamp(paths):
    out = []
    for p in paths:
        try:
            st = os.stat(p)
            out.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((p, None, None))
    return tuple(out)


def _cached(name, root, paths, make):
    """make(), kept while the files it reads (paths) stay the same."""
    key = (name, root)
    stamp = _stamp(paths)
    got = _cache.get(key)
    if got is None or got[0] != stamp:
        got = (stamp, make())
        _cache[key] = got
    return got[1]


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def words(name):
    """ISAAC_CHILD -> Isaac child."""
    w = name.replace("_", " ").strip().lower()
    return w[:1].upper() + w[1:]


# -- monsters: which enemies each picture draws ----------------------------------------

def _list_tables(folder):
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if n.endswith(".list.tsv"):
            out.append(os.path.join(folder, n))
    return out


def _monster_files(root):
    g = graphics_dir(root)
    return ([os.path.join(root, d) for d in layout.DIRECTORIES]
            + [os.path.join(root, layout.SRC, "field", "sprite_sources.s"),
               os.path.join(root, layout.SRC, "battle", "battle_sprites.c")]
            + _list_tables(os.path.join(g, "monster")))


def enemies_by_sprite(root):
    """{SPRITE_BATTLE_X: [(enemy name, palette variant)]} from battle/battle_sprites.c,
    each enemy's name its comment (the English release's)."""
    text = _read(os.path.join(root, layout.SRC, "battle", "battle_sprites.c"))
    out = collections.defaultdict(list)
    for m in re.finditer(r"(?:^[ \t]*//[ \t]*([^\n]*)\n)?[ \t]*\[(ENEMY_\w+)\]\s*=\s*\{(.*?)\}", text, re.S | re.M):
        name, ident, body = m.group(1), m.group(2), m.group(3)
        a = re.search(r"\.animation\s*=\s*(SPRITE_\w+)", body)
        if not a or ident == "ENEMY_NONE":
            continue
        p = re.search(r"\.palette\s*=\s*(\d+)", body)
        label = (name or "").strip() or words(ident[len("ENEMY_"):])
        if label.startswith(("Unused", "XXX")):
            label = words(ident[len("ENEMY_"):])
        pair = (label, int(p.group(1)) if p else 0)
        if pair not in out[a.group(1)]:
            out[a.group(1)].append(pair)
    return dict(out)


def monster_pictures(root):
    """{"monster/NAME.png": {"sprite": SPRITE_BATTLE_X or None, "enemies": [(name, variant)]}}
    for every monster picture, by the chain the game follows: the monster list
    (label -> NAME.pictures.lz), the resource directory (resource -> label),
    field/sprite_sources.s (resource -> battle sprite) and the battle sprite
    rows (enemy -> battle sprite)."""
    def make():
        g = graphics_dir(root)
        label_file = {}
        for t in _list_tables(os.path.join(g, "monster")):
            last = None
            for line in _read(t).splitlines()[1:]:
                c = line.split("\t")
                if len(c) < 2:
                    continue
                last = c[0].strip() or last
                if last and c[1].endswith(".pictures.lz"):
                    label_file.setdefault(last, c[1][:-len(".pictures.lz")])
        resource_label = {}
        for d in layout.DIRECTORIES:
            for m in re.finditer(r"^\s*resource\s+(\w+)\s*,\s*(\w+)", _read(os.path.join(root, d)), re.M):
                resource_label[m.group(1)] = m.group(2)
        file_sprite = {}
        src = _read(os.path.join(root, layout.SRC, "field", "sprite_sources.s"))
        for m in re.finditer(r"^\s*sprite_source\s+(\w+)\s*,\s*(\w+)", src, re.M):
            stem = label_file.get(resource_label.get(m.group(1), ""))
            if stem:
                file_sprite.setdefault(stem, m.group(2))
        enemies = enemies_by_sprite(root)
        out = {}
        folder = os.path.join(g, "monster")
        for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if n.endswith(".png"):
                sprite = file_sprite.get(n[:-4])
                out["monster/" + n] = {"sprite": sprite, "enemies": enemies.get(sprite, [])}
        return out
    return _cached("monsters", root, _monster_files(root) + [os.path.join(graphics_dir(root), "monster")], make)


def monster_name(info, stem):
    """A monster picture's name: its first enemy in its own colours, else its file's."""
    plain = [n for n, v in info["enemies"] if v == 0] or [n for n, _ in info["enemies"]]
    return plain[0] if plain else words(stem)


# -- battle pictures --------------------------------------------------------------------

def _sprite_rows(root):
    try:
        return spritesmod.Sprites(root)
    except (OSError, ValueError):
        return None


def battle_pictures(root):
    """{REL: {"label" (for label_text), "frame": (w, h), "enemies": [(name, variant)], "rows": [sprite names]}}:
    every picture drawn in battle with the sprites' shared colours: the
    monsters', and the strips of the sprite rows named BATTLE_* and WEAPON_*."""
    sp_dir = os.path.join(root, layout.SPRITE_PICTURE_DIR)

    def make():
        out = {}
        for rel, info in monster_pictures(root).items():
            path = os.path.join(graphics_dir(root), rel)
            try:
                with Image.open(path) as img:
                    w = img.width
            except OSError:
                continue
            out[rel] = {"label": ("text", monster_name(info, rel[8:-4])), "frame": (w, w), "enemies": info["enemies"],
                        "rows": [info["sprite"]] if info["sprite"] else []}
        sp = _sprite_rows(root)
        if sp:
            for s in sp.rows:
                if not s["name"].startswith(BATTLE_ROWS) or not s["width"] or not s["height"]:
                    continue
                strip = sp.strip(s)
                if not strip:
                    continue
                rel = os.path.relpath(spritesmod.strip_path(root, strip), graphics_dir(root)).replace(os.sep, "/")
                if not os.path.exists(os.path.join(graphics_dir(root), rel)):
                    continue
                e = out.setdefault(rel, {"label": ("row", s["name"]), "frame": (s["width"], s["height"]),
                                         "enemies": [], "rows": []})
                e["rows"].append(s["name"])
        return out
    return _cached("battle", root, _monster_files(root) + [os.path.join(root, layout.SPRITE_TABLE), sp_dir,
                                                           os.path.join(graphics_dir(root), "monster")], make)


def label_text(label):
    """A name kept as (kind, value) in a cache, in the editor's language now."""
    kind, value = label
    return battle_row_name(value) if kind == "row" else value


def battle_row_name(name):
    """BATTLE_ISAAC -> "Isaac in battle", WEAPON_ISAAC_SWORD -> "Weapon: Isaac sword"."""
    if name.startswith("BATTLE_"):
        return tr("{name} in battle", name=words(name[7:]))
    if name.startswith("WEAPON_"):
        return tr("Weapon: {name}", name=words(name[7:]))
    return words(name)


def battle_path(root, rel):
    """The file of a battle picture, never anything else."""
    pics = battle_pictures(root)
    if rel not in pics:
        raise ValueError(tr("There's no battle sprite {name}.", name=rel))
    return os.path.join(graphics_dir(root), rel)


def battle_frames(root, rel):
    """The battle picture's first few pictures side by side, as an indexed
    image (its colour numbers)."""
    info = battle_pictures(root)[rel]
    w, h = info["frame"]
    with Image.open(battle_path(root, rel)) as img:
        img.load()
        if img.mode != "P":
            raise ValueError(tr("There's no palette {name}.", name="battle:" + rel))
        count = max(1, img.height // h) if h else 1
        picks = []
        for f in range(count):
            box = (0, f * h, w, f * h + h)
            if img.crop(box).getbbox() is None:  # nothing drawn
                continue
            picks.append(box)
            if len(picks) == PREVIEW_FRAMES:
                break
        picks = picks or [(0, 0, w, h)]
        out = Image.new("P", (w * len(picks), h), 0)
        for i, box in enumerate(picks):
            out.paste(img.crop(box), (i * w, 0))
    return out


def sprite_colour_users(root):
    """{colour number: [what's drawn with it, as (kind, value) for label_text]}:
    every sprite strip the sprite table uses and every monster picture."""
    sp_dir = os.path.join(root, layout.SPRITE_PICTURE_DIR)

    def make():
        users = collections.defaultdict(list)
        named = {}  # file -> name
        sp = _sprite_rows(root)
        if sp:
            for s in sp.rows:
                strip = sp.strip(s)
                if strip and s["width"]:
                    path = spritesmod.strip_path(root, strip)
                    named.setdefault(path, ("row", strip) if strip.startswith(BATTLE_ROWS) else ("text", words(strip)))
        for rel, info in monster_pictures(root).items():
            named.setdefault(os.path.join(graphics_dir(root), rel), ("text", monster_name(info, rel[8:-4])))
        for path, name in sorted(named.items(), key=lambda kv: kv[1][1].lower()):
            try:
                with Image.open(path) as img:
                    if img.mode != "P":
                        continue
                    hist = img.histogram()
            except OSError:
                continue
            for c in range(1, min(256, len(hist))):
                if hist[c] and name not in users[c]:
                    users[c].append(name)
        return dict(users)
    files = [os.path.join(root, layout.SPRITE_TABLE)]
    try:
        files += [os.path.join(sp_dir, n) for n in sorted(os.listdir(sp_dir)) if n.endswith(".png")]
    except OSError:
        pass
    files += [os.path.join(graphics_dir(root), r) for r in monster_pictures(root)]
    return _cached("users", root, files, make)


# -- portraits --------------------------------------------------------------------------

def _icon_banks(root):
    """The icon banks' tables (columns slot, icon, align): ui/icons/icons.tsv
    and each edition's."""
    out = []
    folder = os.path.join(graphics_dir(root), "ui", "icons")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if n.endswith(".tsv") and not n.endswith(".list.tsv"):
            path = os.path.join(folder, n)
            if _read(path).split("\n", 1)[0].strip() == "slot\ticon\talign":
                out.append(path)
    return out


def portraits(root):
    """{NAME: {"path", "slots": [slot numbers], "name"}}: the pictures the icon
    banks pack, each with its own 16 colours."""
    def make():
        out = {}
        for t in _icon_banks(root):
            for line in _read(t).splitlines()[1:]:
                c = line.split("\t")
                if len(c) != 3 or not c[1].strip():
                    continue
                stem = c[1].strip().lower()
                path = os.path.join(os.path.dirname(t), stem + ".png")
                if not os.path.exists(path):
                    continue
                e = out.setdefault(stem, {"path": path, "slots": [], "name": words(stem)})
                try:
                    slot = int(c[0])
                except ValueError:
                    continue
                if slot not in e["slots"]:
                    e["slots"].append(slot)
        return out
    return _cached("portraits", root, _icon_banks(root), make)


def portrait_path(root, key):
    got = portraits(root).get(key)
    if not got:
        raise ValueError(tr("There's no portrait {name}.", name=key))
    return got["path"]


# -- which colours a picture on the Images page is drawn with ---------------------------------

def _built_forms(root):
    """{picture path without .png: {forms built from it}} from every list table
    under graphics/."""
    def make():
        out = collections.defaultdict(set)
        for t in _all_lists(root):
            folder = os.path.dirname(t)
            lines = _read(t).splitlines()
            if not lines or not lines[0].startswith("name\tfile"):
                continue
            for line in lines[1:]:
                c = line.split("\t")
                if len(c) > 1 and c[1].strip():
                    f = c[1].strip()
                    stem, _, form = os.path.basename(f).partition(".")
                    out[os.path.normpath(os.path.join(folder, os.path.dirname(f), stem))].add(form.split(".")[0])
        return dict(out)
    return _cached("forms", root, _all_lists(root), make)


def _all_lists(root):
    key = ("lists", root)
    got = _cache.get(key)
    g = graphics_dir(root)
    try:
        stamp = os.stat(g).st_mtime_ns
    except OSError:
        return []
    if got is None or got[0] != stamp:
        found = []
        for folder, dirs, files in os.walk(g):
            dirs.sort()
            found += [os.path.join(folder, n) for n in sorted(files) if n.endswith(".list.tsv")]
        got = (stamp, found)
        _cache[key] = got
    return got[1]


_RUN = re.compile(r"^(.*)_(\d\d)$")
NOT_HERE = N_("The game draws this picture with colours kept elsewhere, so they can't be changed from here.")


def colours_target(root, rel):
    """(the Colours panel's target for a picture on the Images page (REL under
    graphics/), or None, and why not). A monster's is "battle:", a portrait's
    "portrait:", a picture of an animation whose colours are its first
    picture's "image:" that one, a picture built with no colours of its own
    None; any other keeps "image:REL"."""
    if rel in battle_pictures(root):
        return "battle:" + rel, ""
    stem = rel[:-4] if rel.endswith(".png") else rel
    if os.path.dirname(rel) == "ui/icons" and os.path.basename(stem) in portraits(root):
        return "portrait:" + os.path.basename(stem), ""
    forms = _built_forms(root)
    full = os.path.normpath(os.path.join(graphics_dir(root), stem))
    if full in forms:
        if forms[full] & PALETTE_FORMS:
            return "image:" + rel, ""
        return None, translate(NOT_HERE)
    m = _RUN.match(full)
    if m and m.group(1) in forms and full + ".png" in run_siblings(m.group(1) + "_00.png"):
        first = m.group(1) + "_00"
        if forms.get(first, set()) & PALETTE_FORMS:
            return "image:" + os.path.relpath(first, graphics_dir(root)).replace(os.sep, "/") + ".png", ""
        return None, translate(NOT_HERE)
    return "image:" + rel, ""


def run_siblings(path):
    """The other pictures of the animation whose colours path (NAME_00.png) is:
    NAME_01.png and on, as long as they run."""
    m = _RUN.match(path[:-4]) if path.endswith(".png") else None
    if not m or m.group(2) != "00":
        return []
    out = []
    for i in range(1, 100):
        p = f"{m.group(1)}_{i:02d}.png"
        if not os.path.exists(p):
            break
        out.append(p)
    return out


def picture_label(root, rel):
    """A friendlier name for a picture on the Images page, or None: a monster's
    enemy, a portrait's person."""
    return picture_labels(root)(rel)


def picture_labels(root):
    """picture_label for many pictures: the tables are looked at once."""
    pics, people = battle_pictures(root), None

    def label(rel):
        nonlocal people
        if rel in pics:
            return label_text(pics[rel]["label"])
        if os.path.dirname(rel) == "ui/icons":
            people = portraits(root) if people is None else people
            p = people.get(os.path.basename(rel)[:-4])
            if p:
                return tr("Portrait: {name}", name=p["name"])
        return None
    return label
