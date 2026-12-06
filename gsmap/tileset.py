"""Custom images into a map's own tile set.

A map's tiles live in three 512-tile sheets (char blocks 1-3, the PNGs its
gMaps row names) and its colours in 14 palette rows of 16; there is no
more background VRAM. Importing an image therefore:

  1. cuts it into 8x8 tiles and gives each the palette row that fits it best
     (colour 0 is transparent);
  2. reuses an identical tile already in a reachable sheet (also mirrored);
  3. places new tiles in blank tiles no block uses, then, if needed, in tiles
     only used by blocks the map doesn't place - those blocks are *retired*:
     the editor hides them and Stamp refuses them, so nothing draws them;
  4. appends one block per 16x16 cell to the map's cell_tiles.tsv
     (cell_pictures.tsv before 2026-11-25).

Only for maps with a tile set no other map uses (27 of the 182 in a stock
checkout, and the mod's sandbox). Retired blocks and
the block family (the table a map's blocks were copied from, for Stamp) are
kept in alchemy's games/tbs/src/mod/tilesets.json.
"""

from collections import Counter
import base64
import hashlib
import io
import json
import os
import re

from PIL import Image

from . import layout
from . import picfit
from . import table as tablemod
from .fsio import atomic_write
from .i18n import tr

ROWS = 14  # palette rows a map owns


def meta_path(root):
    return os.path.join(root, layout.MOD, "tilesets.json")


def load_meta(root):
    p = meta_path(root)
    try:
        with open(p, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):  # no notes, or unreadable: nothing is marked as retired
        return {}
    return meta if isinstance(meta, dict) else {}


def save_meta(root, meta):
    atomic_write(meta_path(root), json.dumps(meta, indent=1, sort_keys=True) + "\n")


def table_hash(path, rows=None):
    """Fingerprint of a block table, or of its first `rows` blocks."""
    lines = open(path, encoding="utf-8").read().split("\n")
    if rows is not None:
        lines = lines[: 1 + rows]
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:16]


def block_family(project, info):
    """(family hash, family size): blocks 0..size-1 are shared with the
    family's other maps, so stamps between them keep their meaning."""
    meta = load_meta(project.root).get(info.number, {})
    path = info.cells_path()
    if "family" in meta:
        return meta["family"], meta["family_size"]
    rows = len(project.load_metatiles(info).rows)
    return table_hash(path), rows


def retired_blocks(project, info):
    return set(load_meta(project.root).get(info.number, {}).get("retired", []))


def _sheets(project, info):
    return {project.label_path(label) for row in [info.resources] + info.alternates if row
            for label in row["blocks"] if label} - {None}


def own_tileset_maps(project):
    """Map numbers own_tileset accepts, working out every map's sheets once."""
    sheets = {n: _sheets(project, m) for n, m in project.maps.items()}
    users = Counter(path for paths in sheets.values() for path in paths)
    return sorted(n for n, paths in sheets.items() if paths and all(users[p] == 1 for p in paths))


def own_tileset(project, info):
    """True when no other map draws any of this map's tile sheets. Compares the
    files, since a set's label can be built from another set's sheet; one
    shared sheet is enough for an import to change how another map looks."""
    mine = _sheets(project, info)
    # Another map shares a sheet when one of its labels names a file in `mine`
    # (files that exist, so the existence test _sheets makes can be skipped).
    return bool(mine) and not any(
        m is not info and any(project.symbols.get(label or "") in mine
                              for row in [m.resources] + m.alternates if row for label in row["blocks"] if label)
        for m in project.maps.values())


def _tile(img, t):
    return img.crop(((t % 32) * 8, (t // 32) * 8, (t % 32) * 8 + 8, (t // 32) * 8 + 8))


def _key(pixels):
    return tuple(v & 15 for v in pixels)


def _flips(key):
    rows = [key[r * 8:(r + 1) * 8] for r in range(8)]
    h = tuple(v for r in rows for v in reversed(r))
    v = tuple(x for r in reversed(rows) for x in r)
    hv = tuple(x for r in reversed(rows) for x in reversed(r))
    return {(key, 0): 0, (h, 0): 0x400, (v, 0): 0x800, (hv, 0): 0xC00}


_ROW_WRITE = re.compile(r"\bBG_PLTT_COLOR\s*\(\s*([^,()]*(?:\([^()]*\)[^,()]*)*)\s*,"
                        r"|\bBG_PLTT\s*\[\s*([^\]]+)\]|\b(BG_PLTT|PLTT)\b(?!_)")


def _value(expr, numbers):
    """An expression of numbers and named numbers, worked out, or None."""
    text = re.sub(r"\b[A-Za-z_]\w*\b", lambda m: str(numbers[m.group(0)]) if isinstance(numbers.get(m.group(0)), int)
                  else "?", expr.strip())
    text = re.sub(r"(?<=\d)[uUlL]+\b", "", text)
    if "?" in text or not re.fullmatch(r"[\d\s+\-*/()x]+", text):
        return None
    try:
        return int(eval(text.replace("/", "//"), {"__builtins__": {}}))  # noqa: S307 - digits and operators only
    except Exception:  # noqa: BLE001
        return None


def colour_rows(project, scenes, info):
    """Which of the place's 14 colour rows a picture may take for colours of
    its own: {free: [rows], used: [rows its blocks use], written: {row:
    "file:line"} its scene code changes, why: None, or why none may be
    taken}. A row is free when no block of the place uses it and its scene
    code doesn't change it; none is when the palette is another place's too,
    or the code changes colours in a way the editor can't work out."""
    from .codeshift import _blank_comments
    from .doors import _scene_files, _source_text
    from .scene_cells import _numbers
    out = {"free": [], "used": [], "written": {}, "why": None}
    try:
        mine = project.palette_path(info)
    except FileNotFoundError:
        out["why"] = tr("This place has no colours of its own to change.")
        return out
    others = sorted({m.number for m in project.maps.values() if m is not info
                     for row in [m.resources] + list(m.alternates) if row and row.get("palette")
                     and project.label_path(row["palette"]) == mine})
    if others:
        out["why"] = tr("This place's colours are also {places}'s, so new colours here would change them too.",
                        places=", ".join(others[:3]))
        return out
    if any(row and row.get("palette") and project.label_path(row["palette"]) != mine for row in info.alternates):
        out["why"] = tr("This place switches to other colours at times, so colours of its own would be missing then.")
        return out
    used = {(e >> 12) & 15 for row in project.load_metatiles(info).rows for e in row}
    out["used"] = sorted(r for r in used if r < ROWS)
    written = {0: "backdrop"}
    if scenes is not None:
        rows = scenes.for_rows(info.gmaps_rows())
        for ovl in sorted({r["overlay"] for r in rows}):
            try:
                o = scenes.overlay(ovl)
            except FileNotFoundError:
                continue
            numbers = None
            for path in _scene_files(project.tbs, o):
                text = _blank_comments(_source_text(path))
                for m in _ROW_WRITE.finditer(text):
                    where = f"{os.path.relpath(path, project.root)}:{text.count(chr(10), 0, m.start()) + 1}"
                    if m.group(3):
                        out["why"] = tr("This place's scene code changes its colours in a way the editor can't follow "
                                        "({where}), so it can't tell which are free.", where=where)
                        return out
                    if numbers is None:
                        numbers = _numbers(project.tbs, o)
                    v = _value(m.group(1) if m.group(1) is not None else m.group(2), numbers)
                    if v is None:
                        out["why"] = tr("This place's scene code changes colours the editor can't work out ({where}), "
                                        "so it can't tell which are free.", where=where)
                        return out
                    written.setdefault(v if m.group(1) is not None else v // 16, where)
    out["written"] = {r: w for r, w in sorted(written.items()) if r < ROWS}
    out["free"] = [r for r in range(1, ROWS) if r not in used and r not in written]
    if not out["free"]:
        out["why"] = tr("Every colour row of this place is in use, so a picture has to use the place's colours.")
    return out


def _write_row(path, row, colours):
    """Colours 1-15 of palette row `row` in the palette picture at path, its
    format kept (an indexed PNG whose pixels number its colours)."""
    with Image.open(path) as img:
        img.load()
        n = len(img.getpalette()) // 3
        if img.mode == "P":
            pal = img.getpalette()[:3 * n]
            for c, rgb in enumerate(colours[:15], start=1):
                i = img.getpixel((c, row))
                pal[3 * i:3 * i + 3] = list(rgb)
            img.putpalette(pal)
            out = img
        else:
            out = img.convert("RGB")
            for c, rgb in enumerate(colours[:15], start=1):
                out.putpixel((c, row), tuple(rgb))
        buf = io.BytesIO()
        out.save(buf, "PNG")
    data = buf.getvalue()
    if img.mode == "P":
        from .sprites import _palette_entries
        data = _palette_entries(data, n)
    atomic_write(path, data)


def import_image(project, info, png_bytes, layer, dry_run=True, size=None, shape="fit", colours="place",
                 dither=False, scenes=None, row=None):
    """Fit an image into info's tile set for drawing on `layer`.
    `size` (blocks across, down) brings the picture to that size first
    (picfit.fitted, by `shape`); without it the picture is used as drawn.
    `colours` "place" matches it to the place's colour rows; "own" gives it
    up to 15 colours of its own in a free row (colour_rows; `row` picks
    one). `dither` blends where the colours fall short.
    Returns a report; unless dry_run, writes sheets, blocks, palette and
    metadata."""
    """Fit an image into info's tile set for drawing on `layer`.
    Returns a report; unless dry_run, writes sheets, blocks and metadata."""
    if not own_tileset(project, info):
        raise ValueError(tr("This place shares its tile art with other places, so a picture here would change them too. Import pictures into a place with art of its own."))
    base = info.char_base[layer]
    reach = [b for b in (base, base + 1) if 1 <= b <= 3]  # char blocks a layer's 1024 tiles span
    sheets = {b: Image.open(project.label_path(info.resources["blocks"][b - 1])) for b in (1, 2, 3)}
    for b in sheets:
        sheets[b].load()
    pal_img = Image.open(project.palette_path(info)).convert("RGB")
    palette = [[pal_img.getpixel((c, r)) for c in range(16)] for r in range(min(ROWS, pal_img.height))]

    img = picfit.open_picture(png_bytes)
    source_size = [img.width, img.height]
    if size:
        w16, h16 = int(size[0]), int(size[1])
        if w16 < 1 or h16 < 1:
            raise ValueError(tr("A picture needs at least one block each way."))
    else:
        w16, h16 = (img.width + 15) // 16, (img.height + 15) // 16
    if w16 * h16 > 256:
        raise ValueError(tr("That picture is too big: at most 256 squares, for example 256×256 pixels."))
    canvas = Image.new("RGBA", (w16 * 16, h16 * 16), (0, 0, 0, 0))
    canvas.paste(picfit.fitted(img, (w16 * 16, h16 * 16), shape) if size else img, (0, 0))
    own = None
    if colours == "own":
        rows_ok = colour_rows(project, scenes, info)
        if rows_ok["why"]:
            raise ValueError(rows_ok["why"])
        own = row if row in rows_ok["free"] else rows_ok["free"][0]
        picked = picfit.own_colours(canvas, 15)
        if not picked:
            raise ValueError(tr("That picture is all clear: there's nothing to import."))
        palette[own] = [palette[own][0]] + picked + [palette[own][len(picked) + 1 + k] for k in range(15 - len(picked))]
    elif colours != "place":
        raise ValueError(tr("Unknown colour choice: {c}.", c=colours))

    mt_path = info.cells_path()
    mt = tablemod.load(mt_path)
    retired = retired_blocks(project, info)

    # which blocks the map places, and which blocks use each tile
    placed = set()
    blocks = project.resolved_blocks(info)
    for li, l in enumerate(info.layers):
        if not info.priority[li]:
            continue
        ox, oy = project.layer_origin(info, li)
        left, top = info.bounds[0] // 2, info.bounds[1] // 2
        for y in range(info.size[1]):
            for x in range(info.size[0]):
                placed.add(blocks[(oy + top + y) % 128][(ox + left + x) % 128] & 0xFFF)
    users = {}
    bases = sorted({info.char_base[li] for li in range(len(info.layers)) if info.priority[li]})
    for bid, row in enumerate(mt.rows):
        if bid in retired:
            continue
        for e in row:
            for bs in bases:
                a = bs * 512 + (e & 0x3FF)
                users.setdefault((a // 512, a % 512), set()).add(bid)

    # existing tiles a layer can reach, for reuse
    known = {}
    for b in reach:
        for t in range(512):
            if (b, t) in users or t == 0:
                k = _key(_tile(sheets[b], t).getdata())
                for (fk, _), flip in _flips(k).items():
                    known.setdefault(fk, (b, t, flip))
    blank_rel = next(((b * 512 + t) - base * 512 for b in reach for t in range(512)
                      if all(v & 15 == 0 for v in _tile(sheets[b], t).getdata())), None)

    def nearest(row, rgb):
        return min(((c, (rgb[0] - row[c][0]) ** 2 + (rgb[1] - row[c][1]) ** 2 + (rgb[2] - row[c][2]) ** 2)
                    for c in range(1, 16)), key=lambda t: t[1])

    # One row for the whole image keeps its colours consistent from tile to
    # tile; only when no row comes close does each tile pick its own.
    opaque_px = [q[:3] for q in canvas.getdata() if q[3] >= 128]
    if own is not None:
        image_row, per_tile = own, False
    else:
        sample = opaque_px if len(opaque_px) <= 4096 else opaque_px[::len(opaque_px) // 4096]
        row_cost = [sum(nearest(row, c)[1] for c in sample) for row in palette]
        image_row = min(range(len(palette)), key=lambda r: row_cost[r])
        per_tile = bool(sample) and row_cost[image_row] / len(sample) > 40 ** 2
    if not per_tile and opaque_px:
        # One row for the whole picture: match it to that row's 15 colours now, blended if asked,
        # so each tile below finds its colours exactly.
        idx = picfit.match(canvas, palette[image_row][1:16], dither)
        exact = [(0, 0, 0, 0) if v == 0 else tuple(palette[image_row][v]) + (255,) for v in idx]
        canvas.putdata(exact)

    def fit(tile_rgba):
        """Palette row and 4-bit indices for one 8x8 tile."""
        px = list(tile_rgba.getdata())
        best = None
        for r, row in enumerate(palette):
            if not per_tile and r != image_row:
                continue
            idx, cost = [], 0
            for (rr, gg, bb, aa) in px:
                if aa < 128:
                    idx.append(0)
                    continue
                c, d = min(((c, (rr - row[c][0]) ** 2 + (gg - row[c][1]) ** 2 + (bb - row[c][2]) ** 2)
                            for c in range(1, 16)), key=lambda t: t[1])
                idx.append(c)
                cost += d
            if best is None or cost < best[0]:
                best = (cost, r, idx)
        if dither and per_tile:
            # Blended within the tile, in the row it fits best.
            return best[1], picfit.match(tile_rgba, palette[best[1]][1:16], True)
        return best[1], best[2]

    # free tiles: blank and unused first, then tiles only retireable blocks use
    free = [(b, t) for b in reach for t in range(1, 512)
            if (b, t) not in users and all(v & 15 == 0 for v in _tile(sheets[b], t).getdata())]
    reclaimable = sorted(
        ((b, t) for (b, t), us in users.items() if b in reach and t != 0 and not (us & placed)),
        key=lambda bt: len(users[bt]))

    preview = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    new_tiles, reused, newly_retired, in_use = {}, 0, set(), set()
    cells = []
    for cy in range(h16):
        row_ids = []
        for cx in range(w16):
            entries, opaque = [], False
            for sy in (0, 8):
                for sx in (0, 8):
                    t_rgba = canvas.crop((cx * 16 + sx, cy * 16 + sy, cx * 16 + sx + 8, cy * 16 + sy + 8))
                    if all(p[3] < 128 for p in t_rgba.getdata()):
                        if blank_rel is None:
                            raise ValueError(tr("no blank tile reachable for transparent parts"))
                        entries.append(blank_rel)
                        continue
                    opaque = True
                    r, idx = fit(t_rgba)
                    k = tuple(idx)
                    if k in known and known[k][:2] not in new_tiles.values():
                        b, t, flip = known[k]
                        reused += 1
                        in_use.add((b, t))
                    elif k in new_tiles:
                        b, t = new_tiles[k]
                        flip = 0
                    else:
                        if free:
                            b, t = free.pop(0)
                        elif reclaimable:
                            # never reclaim a tile this image reuses
                            while reclaimable and reclaimable[0] in in_use:
                                reclaimable.pop(0)
                            if not reclaimable:
                                raise ValueError(tr("no room left in this tile set"))
                            b, t = reclaimable.pop(0)
                            newly_retired |= users.get((b, t), set())
                        else:
                            raise ValueError(tr("no room left in this tile set"))
                        new_tiles[k] = (b, t)
                        flip = 0
                        sheets[b].putdata(_put(sheets[b], t, idx))
                    entries.append(((b * 512 + t) - base * 512) | flip | (r << 12))
                    # preview with the colours the game will show
                    pv = Image.new("RGBA", (8, 8))
                    pv.putdata([(0, 0, 0, 0) if v == 0 else palette[r][v] + (255,) for v in idx])
                    preview.paste(pv, (cx * 16 + sx, cy * 16 + sy))
            row_ids.append(entries if opaque else None)
        cells.append(row_ids)

    report = {
        "cells": [w16, h16], "layer": layer, "source": source_size, "own_row": own,
        "own_colours": [list(c) for c in palette[own][1:16]] if own is not None else None,
        "palette_row": None if per_tile else image_row,
        "new_tiles": len(new_tiles), "reused_tiles": reused,
        "retired_blocks": len(newly_retired), "free_tiles_left": len(free) + len(reclaimable),
    }
    buf = io.BytesIO()
    preview.save(buf, "PNG")
    report["preview"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    if dry_run:
        return report

    # write: sheets, blocks, metadata
    count = sum(1 for row in cells for entries in row if entries is not None)
    if len(mt.rows) + count > 4095:
        raise ValueError(tr("a map holds at most 4,095 blocks"))
    family, fsize = block_family(project, info)
    if own is not None:
        _write_row(project.palette_path(info), own, palette[own][1:16])
    for b, im in sheets.items():
        if any(nb == b for nb, _ in new_tiles.values()):
            png = io.BytesIO()
            im.save(png, "PNG")
            atomic_write(project.label_path(info.resources["blocks"][b - 1]), png.getvalue())
    ids = []
    for row in cells:
        out = []
        for entries in row:
            if entries is None:
                out.append(None)
            else:
                mt.append(entries)
                out.append(len(mt.rows) - 1)
        ids.append(out)
    tablemod.save(mt, mt_path)
    project._parse_cache.pop(mt_path, None)
    meta = load_meta(project.root)
    entry = meta.setdefault(info.number, {})
    entry["family"], entry["family_size"] = family, fsize
    entry["retired"] = sorted(set(entry.get("retired", [])) | newly_retired)
    save_meta(project.root, meta)
    project._sheet_cache.clear()
    report["blocks"] = ids
    return report


def _put(sheet, t, idx):
    """Sheet pixels with tile t replaced by idx (4-bit values)."""
    data = list(sheet.getdata())
    w = sheet.width
    x0, y0 = (t % 32) * 8, (t // 32) * 8
    for i, v in enumerate(idx):
        data[(y0 + i // 8) * w + x0 + i % 8] = v
    return data


# ---- drawing on a block's tiles (the pixel editor) ------------------------------------
#
# A block is four 8×8 tiles, each drawn with one palette row (of the map's 14)
# and maybe mirrored. Drawing on a block changes those tiles in their sheets:
# every block that uses a tile, in this map and in every map drawn from the
# same sheet, changes with it. The editor says so before saving.

def _sheet_maps(project, path):
    """Numbers of the maps that draw a sheet (by file)."""
    return sorted(n for n, m in project.maps.items() if path in _sheets(project, m))


def _block_tile(info, entry, base):
    """(char block, tile) an entry of a block names on a layer whose tiles start at `base`."""
    a = base * 512 + (entry & 0x3FF)
    return a // 512, a % 512


def block_tiles(project, info, block, layer):
    """What the pixel editor needs to draw on block `block` as layer `layer`
    shows it: its four entries (tile, mirroring, palette row), each tile's
    pixels (0-15, 0 transparent), the palette rows, how many other blocks of
    this map use each tile, and the other maps drawn from the same sheets."""
    mt = project.load_metatiles(info)
    if not 0 <= block < len(mt.rows):
        raise ValueError(tr("There's no block {n}.", n=block))
    if not 0 <= layer < len(info.layers):
        raise ValueError(tr("There's no layer {n}.", n=layer))
    base = info.char_base[layer]
    palette = project.palette_rows(info)[:ROWS]
    labels = info.resources["blocks"] if info.resources else [None] * 3
    sheets, entries, tiles = {}, [], {}
    animated = project.animated_tiles(info)  # drawn by the tile animations from sheet D, not from these sheets
    for e in mt.rows[block]:
        b, t = _block_tile(info, e, base)
        row = e >> 12
        path = project.label_path(labels[b - 1]) if 1 <= b <= 3 else None
        locked = path is None or row >= len(palette)
        if not locked and b not in sheets:
            sheets[b] = Image.open(path)
            sheets[b].load()
        locked = locked or (t // 32 + 1) * 8 > sheets[b].height or (b * 512 + t) in animated
        key = f"{b}:{t}"
        entries.append({"tile": key, "hflip": bool(e & 0x400), "vflip": bool(e & 0x800), "row": row,
                        "locked": locked, "animated": (b * 512 + t) in animated})
        if not locked and key not in tiles:
            tiles[key] = [v & 15 for v in _tile(sheets[b], t).getdata()]
    retired = retired_blocks(project, info)
    users = {k: 0 for k in tiles}
    for bid, r in enumerate(mt.rows):
        if bid == block or bid in retired:
            continue
        for k in {"%d:%d" % _block_tile(info, e, base) for e in r} & users.keys():
            users[k] += 1
    places = set()
    for b in sheets:
        places.update(_sheet_maps(project, project.label_path(labels[b - 1])))
    places.discard(info.number)
    return {"block": block, "layer": layer, "entries": entries, "tiles": tiles,
            "palette": [[list(c) for c in r] for r in palette], "users": users, "places": sorted(places),
            "own_tileset": own_tileset(project, info)}


def set_block_tiles(project, info, block, layer, tiles):
    """Write the tiles of block `block` (as layer `layer` reaches them) drawn
    in the editor: {"<char block>:<tile>": [64 values 0-15]}. Each sheet keeps
    its file's format; only the tiles' pixels change."""
    from .images import write_like
    now = block_tiles(project, info, block, layer)
    mine = {e["tile"] for e in now["entries"] if not e["locked"]}
    if not isinstance(tiles, dict) or not tiles or not set(tiles) <= mine:
        raise ValueError(tr("That drawing doesn't fit this block."))
    labels = info.resources["blocks"]
    by_sheet = {}
    for key, px in tiles.items():
        if not isinstance(px, list) or len(px) != 64 or not all(isinstance(v, int) and 0 <= v < 16 for v in px):
            raise ValueError(tr("That drawing doesn't fit this block."))
        b, t = map(int, key.split(":"))
        by_sheet.setdefault(b, []).append((t, px))
    for b, changes in by_sheet.items():
        path = project.label_path(labels[b - 1])
        with Image.open(path) as img:
            img.load()
            sheet = img.copy()
        data = list(sheet.getdata())
        w = sheet.width
        for t, px in changes:
            x0, y0 = (t % 32) * 8, (t // 32) * 8
            for i, v in enumerate(px):
                at = (y0 + i // 8) * w + x0 + i % 8
                data[at] = (data[at] & ~15) | v  # an index's upper bits, if a sheet has any, stay
        sheet.putdata(data)
        write_like(path, sheet)
    project._sheet_cache.clear()
    return {"tiles": len(tiles)}


def separate_block(project, info, block, layer):
    """Give block `block` tiles of its own: each of its tiles that another
    block uses is copied to a blank tile no block uses, and the block made to
    use the copy. Only in a map whose art no other map draws (own_tileset),
    so drawing on it afterwards changes this block alone."""
    from .images import write_like
    if not own_tileset(project, info):
        raise ValueError(tr("This place shares its tile art with other places, so a picture here would change them too. Import pictures into a place with art of its own."))
    path_cells = info.cells_path()
    if any(m is not info and m.cells_path() == path_cells for m in project.maps.values()):
        raise ValueError(tr("Another place uses this place's blocks, so they can't be changed here."))
    now = block_tiles(project, info, block, layer)
    shared = [i for i, e in enumerate(now["entries"]) if not e["locked"] and now["users"].get(e["tile"])]
    if not shared:
        return {"copied": 0}
    mt = tablemod.load(path_cells)
    base = info.char_base[layer]
    reach = [b for b in (base, base + 1) if 1 <= b <= 3]
    labels = info.resources["blocks"]
    sheets = {}
    for b in reach:
        with Image.open(project.label_path(labels[b - 1])) as img:
            img.load()
            sheets[b] = img.copy()
    used = set()
    retired = retired_blocks(project, info)
    for bid, r in enumerate(mt.rows):
        if bid in retired:
            continue
        for li in range(len(info.layers)):
            for e in r:
                used.add(_block_tile(info, e, info.char_base[li]))
    free = [(b, t) for b in reach for t in range(1, (sheets[b].height // 8) * 32)
            if (b, t) not in used and all(v & 15 == 0 for v in _tile(sheets[b], t).getdata())]
    copies = {}
    for i in shared:
        key = now["entries"][i]["tile"]
        if key not in copies:
            if not free:
                raise ValueError(tr("There's no room left in this place's tile set for more tiles."))
            copies[key] = free.pop(0)
    row = list(mt.rows[block])
    changed = set()
    for i in shared:
        key = now["entries"][i]["tile"]
        b, t = copies[key]
        rel = b * 512 + t - base * 512
        row[i] = (row[i] & ~0x3FF) | rel
        sb, st = map(int, key.split(":"))
        src = sheets[sb] if sb in sheets else Image.open(project.label_path(labels[sb - 1]))
        px = [v & 15 for v in _tile(src, st).getdata()]
        data = list(sheets[b].getdata())
        w = sheets[b].width
        x0, y0 = (t % 32) * 8, (t // 32) * 8
        for k, v in enumerate(px):
            at = (y0 + k // 8) * w + x0 + k % 8
            data[at] = (data[at] & ~15) | v
        sheets[b].putdata(data)
        changed.add(b)
    for b in changed:
        write_like(project.label_path(labels[b - 1]), sheets[b])
    for col, value in enumerate(row):
        if value != mt.rows[block][col]:
            mt.set(block, col, value)
    tablemod.save(mt, path_cells)
    project._parse_cache.pop(path_cells, None)
    project._sheet_cache.clear()
    return {"copied": len(copies)}
