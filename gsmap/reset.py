"""Put a place, or the world map, back as the unmodified game has it.

A map's files come back from the commit the mod started from: its own folder,
the folders it borrows its grid and blocks from, and any picture imported into
its tile sheets. The editor's edits to the scene tables only this place loads
are dropped; tables other places share are left alone, and reported, since
dropping them would undo those places too. Text you wrote is removed once
nothing uses any of it. One save, so Undo brings it all back.
"""

import os
import subprocess

from . import table as tablemod
from . import fsio, layout, patch, tileset
from .i18n import tr
from .messages import BEGIN, END, Messages
from .modgen import Overrides, generate
from .sceneedit import SceneEditor

# Tables the editor can make in a place's folder: one the original lacks goes.
TABLES = ("grid_picture.tsv", "grid_behavior.tsv", "grid_shape.tsv", "grid_actors.tsv", "cell_tiles.tsv",
          "spots.tsv", "map.txt", "cell_pictures.tsv", "shapes.tsv", "markers.tsv",
          "points.tsv", "entrances.tsv", "bounds.tsv")  # a borrowed scene made the place's own (gsmap.treasure)
RESTORED = (".s", ".tsv", ".txt", ".png")
KINDS = ("entrances", "exits", "placements", "events", "regions")


def _git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True)


def _restore(root, base, rel):
    """Make one file match the original game. True if that changed it."""
    shown = _git(root, "show", f"{base}:{rel}")
    if shown.returncode != 0:
        return False
    path = os.path.join(root, rel)
    current = None
    if os.path.exists(path):
        with open(path, "rb") as f:
            current = f.read()
    if current == shown.stdout:
        return False
    fsio.atomic_write(path, shown.stdout)
    return True


def _restore_shared_shapes(root, base, rel):
    """A height table other places also use goes back to the original, keeping
    the heights the editor added after it: their squares in those other places
    still point at them. The editor only ever adds rows at the end, so they
    are what follows the original's rows; an unused one there is harmless."""
    shown = _git(root, "show", f"{base}:{rel}")
    path = os.path.join(root, rel)
    if shown.returncode != 0 or not os.path.exists(path):
        return _restore(root, base, rel)
    original = tablemod.parse(shown.stdout.decode("utf-8"))
    current = tablemod.load(path)
    n = len(original.rows)
    if len(current.rows) <= n or current.columns != original.columns:
        return _restore(root, base, rel)
    for row in current.rows[n:]:
        original.append(row)
    text = original.to_text().encode("utf-8")
    with open(path, "rb") as f:
        if f.read() == text:
            return False
    fsio.atomic_write(path, text)
    return True


def _base(root, settings):
    base = patch.base_commit(root, settings)
    if not base:
        raise ValueError(tr("The editor's copy of the game has no record of the original, so it can't reset this."))
    return base


def _drop_tables(root, scenes, names, project, mine, shared_too=False):
    """Forget edits to tables only the scenes in `mine` load, or, with shared_too,
    any they load. (dropped, shared and kept)."""
    editor = SceneEditor(project, scenes, names)
    others = {s["id"] for s in scenes.scenes} - mine
    ov = Overrides(root)
    shared = dropped = 0
    for overlay in {scenes.overlay(s["overlay"]) for s in scenes.scenes if s["id"] in mine}:
        for kind in KINDS:
            own = editor._names_for(overlay, kind, mine)
            elsewhere = editor._names_for(overlay, kind, others)
            for name in (own if own is not None else [n for n, t in overlay.tables.items() if t["kind"] == kind]):
                if ov.get(overlay.id, name) is None:
                    continue
                if not shared_too and (elsewhere is None or name in elsewhere):
                    shared += 1
                else:
                    ov.remove(overlay.id, name)
                    dropped += 1
    if dropped:
        ov.save()
        generate(root, scenes, ov)
    return dropped, shared


def _drop_unused_text(root, base):
    """Once no event uses a line you wrote, the editor's block leaves en.po, and
    nothing else does. Lines can't be taken out one at a time, since message numbers
    have to stay continuous. A block in the checkout's last commit stays: code the
    mod's author wrote could be using it."""
    msgs = Messages(root)
    begin, end = msgs.text.find(BEGIN), msgs.text.find(END)
    if not 0 <= begin < end:
        return False
    committed = _git(root, "show", f"HEAD:{layout.TEXT_EN}")
    if committed.returncode != 0 or BEGIN.encode() in committed.stdout:
        return False
    used = {r["value"] & 0xFFFF for t in Overrides(root).data["tables"].values() if t["kind"] == "events"
            for r in t["rows"]}
    mine = {n for n in msgs.entries if msgs.owned(n)}
    if mine and (mine & used or any(n > min(mine) and n not in mine for n in msgs.entries)):
        return False
    fsio.atomic_write(msgs.path, msgs.text[:begin].rstrip("\n") + "\n" + msgs.text[end + len(END):].lstrip("\n"))
    return True


def _restore_zones(root, base, zones):
    """Put these encounter zones back from the original game, the others left as
    they are: one file holds the world map's battles and every place's. How many changed."""
    from .encounters import restore_zones
    shown = _git(root, "show", f"{base}:{layout.ENCOUNTER_ZONES}")
    if shown.returncode != 0 or not zones:
        return 0
    # None: the original's zones can't be matched to these (a different
    # alchemy's layout). The whole old file wouldn't build either, so they stay.
    return restore_zones(root, shown.stdout.decode("utf-8"), zones) or 0


def _place_zones(root, scenes, mine):
    """(zones, shared): the encounter zones the scenes in `mine` use
    (gScene_EncounterRules), and those of them places elsewhere use too."""
    from .encounters import Encounters
    try:
        rules = Encounters(root).scene_rules
    except (OSError, ValueError):
        return set(), set()
    names = {s["name"] for s in scenes.scenes if s["id"] in mine}
    own = {r["zone"] for r in rules if r["scene"] in names and r["zone"]}
    return own, own & {r["zone"] for r in rules if r["scene"] not in names}


def _refuse_if_set_up_by_hand(project, base, info):
    """A place given its own art outside the editor has a changed row in the map
    list. Its folder alone can't go back: the original files would be drawn with
    the new art, or none."""
    for rel in layout.MAP_TABLES:
        original = _git(project.root, "show", f"{base}:{rel}")
        if original.returncode == 0:
            break
    else:
        return
    rows = project.parse_map_rows(original.stdout.decode("utf-8", "replace"))
    now = project.map_rows()
    for r in [info.resources] + info.alternates:
        if r and (r["row"] >= len(rows) or rows[r["row"]] != now[r["row"]]):
            raise ValueError(tr("This place's art was set up outside the editor, so Reset can't put it back safely. "
                                "Nothing has been changed."))


def reset_map(project, scenes, names, info, settings=None, shared_too=False):
    root = project.root
    base = _base(root, settings)
    folder = os.path.relpath(info.folder, root)
    listing = _git(root, "ls-tree", "-r", "--name-only", base, folder + "/").stdout.decode().split()
    if not listing:
        raise ValueError(tr("The original game has no copy of this place to go back to (you made it)."))
    # A place can draw another's grid or blocks (the test maps draw empty_map's).
    borrowed = {os.path.relpath(p, root) for p in (*info.grid_paths(), info.cells_path(),
                                                   info.source("SHAPES", "shapes.tsv"))} - set(listing)
    _refuse_if_set_up_by_hand(project, base, info)
    changed = 0
    shapes = os.path.relpath(info.source("SHAPES", "shapes.tsv"), root)
    shared_shapes = any(o.number != info.number and os.path.relpath(o.source("SHAPES", "shapes.tsv"), root) == shapes
                        for o in project.maps.values())
    for rel in [r for r in listing if r.endswith(RESTORED)] + sorted(borrowed):
        changed += (_restore_shared_shapes if rel == shapes and shared_shapes else _restore)(root, base, rel)
    # A borrowed grid's actors table can be one the editor made too.
    made = [f"{folder}/{name}" for name in TABLES if f"{folder}/{name}" not in borrowed]
    made += [rel for rel in sorted(borrowed) if os.path.basename(rel) in TABLES
             and _git(root, "cat-file", "-e", f"{base}:{rel}").returncode != 0]
    for rel in made:
        if rel not in listing and os.path.exists(os.path.join(root, rel)):
            fsio.remove(os.path.join(root, rel))
            changed += 1
    # Imported pictures live in the place's own tile sheets.
    meta = tileset.load_meta(root)
    if info.number in meta:
        for label in filter(None, info.resources["blocks"] if info.resources else []):
            path = project.label_path(label)
            if path:
                changed += _restore(root, base, os.path.relpath(path, root))
        del meta[info.number]
        tileset.save_meta(root, meta)
        changed += 1
    # Its colours (the Colours panel), every set it switches between, where
    # no other place draws with them. Ones other places share stay as they
    # are; those that differ from the original are counted for the message.
    shared_palettes = 0
    for _row, label in project.colour_sets(info):
        palette = project.label_path(label)
        if not palette:
            continue
        rel = os.path.relpath(palette, root)
        if not any(o.number != info.number for o in project.palette_users(palette)):
            changed += _restore(root, base, rel)
        else:
            shown = _git(root, "show", f"{base}:{rel}")
            if shown.returncode == 0:
                with open(palette, "rb") as f:
                    shared_palettes += f.read() != shown.stdout
    if layout.SCENE_ITEMS:
        # The Lost Age's chests of this place's scenes, in the one table every scene's are in.
        from .treasure import TreasureEditor, restore_scenes
        original = _git(root, "show", f"{base}:{layout.SCENE_ITEMS}")
        if original.returncode == 0:
            own = [s[1] for s in TreasureEditor(project, names).map_scenes(info)]
            changed += restore_scenes(root, original.stdout.decode("utf-8"), own)
    mine = SceneEditor(project, scenes, names)._map_scene_ids(info)
    # The place's battles, even a zone other places share: they go back too.
    zones, shared_zones = _place_zones(root, scenes, mine)
    restored_zones = _restore_zones(root, base, zones)
    changed += restored_zones
    dropped, shared = _drop_tables(root, scenes, names, project, mine, shared_too)
    if info.number in (Overrides(root).data.get("cycles") or {}):  # its moving colours (gsmap/cycles.py)
        from .cycles import Cycles
        Cycles(project, scenes).write(info, [])
        changed += 1
    text = _drop_unused_text(root, base)
    changed += _restore_scene_code(project, scenes, mine, info)
    project.reload()
    return {"files": changed, "tables": dropped, "shared_tables": shared, "text": text,
            "zones": restored_zones, "shared_zones": len(shared_zones) if restored_zones else 0,
            "shared_palettes": shared_palettes}


def _restore_scene_code(project, scenes, mine, info=None):
    """The scene sources of overlays only this place's scenes load, as the
    copy's own commit has them: a resize or a moved area changes numbers in
    them (gsmap/reshape.py), and the place's files going back makes those
    wrong. Code other places' scenes run too is left as it is. From HEAD, not
    the original game: in a checkout with commits of its own, those stay.
    In code other places' scenes share, only the numbers of this place's own
    calls go back (codeshift.restore_mine)."""
    from .doors import _scene_files
    changed = 0
    shared = set()
    for ovl in sorted({s["overlay"] for s in scenes.scenes if s["id"] in mine}):
        if any(s["overlay"] == ovl and s["id"] not in mine for s in scenes.scenes):
            shared.add(ovl)
            continue
        try:
            o = scenes.overlay(ovl)
        except FileNotFoundError:
            continue
        for path in _scene_files(project.tbs, o):
            changed += _restore(project.root, "HEAD", os.path.relpath(path, project.root))
    if shared:
        # Code other places run too: only the numbers in this place's own calls go back.
        from . import codeshift
        info = info or next((m for m in project.maps.values()
                             if {s["id"] for s in scenes.for_rows(m.gmaps_rows())} & mine), None)
        if info is not None:
            edits, _ = codeshift.restore_mine(project, scenes, info)
            codeshift.apply(edits)
            changed += len(edits)
    return changed


def world_files(root):
    """The files reset_world puts back whole: the world's blocks, cells,
    walkability and colours, and its town icons' table (The Lost Age's places, moved and
    added in the main program's table) or the pause-screen map's markers the
    editor gives added icons (The Broken Seal's map_screen_markers.c; the
    older scripts.s, which the editor never writes, is left alone)."""
    files = [layout.WORLD_BLOCKS, layout.first_existing(root, layout.WORLD_CELLS), layout.first_existing(root, layout.WORLD_COLLISION)]
    # Its colours (the Colours panel's "world:S"), one palette a graphics set.
    from . import palfile
    for s in (layout.WORLD_SETS or {}).values():
        path = palfile.source(os.path.join(root, layout.WORLD_GRAPHICS), s[2])
        if os.path.exists(path):
            files.append(os.path.relpath(path, root))
    if layout.WORLD_PLACES:
        files.append(layout.places_table(root))
    else:
        markers = layout.first_existing(root, layout.AREA_MARKERS)
        if markers and markers.endswith(".c"):
            files.append(markers)
    return files


def reset_world(project, scenes, names, settings=None):
    """The world map: its painted blocks, its towns' places and links, and its battles."""
    root = project.root
    base = _base(root, settings)
    from .encounters import Encounters
    changed = sum(_restore(root, base, rel) for rel in world_files(root))
    # Only the world map's zones: places' battles are theirs to reset.
    try:
        changed += _restore_zones(root, base, Encounters(root).world_zones())
    except (OSError, ValueError):
        pass  # battle files it can't read: left as they are, rather than guessed at
    from .world import WORLD_SCENE
    dropped, shared = _drop_tables(root, scenes, names, project, {WORLD_SCENE}, True)
    text = _drop_unused_text(root, base)
    project.reload()
    return {"files": changed, "tables": dropped, "shared_tables": shared, "text": text}
