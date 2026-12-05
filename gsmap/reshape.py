"""A place made bigger on any side, and an area of it moved.

A place is a window onto the 128x128 grid for each of its layers: header.tsv's
bounds give its size (left, top, right, bottom in 8-pixel units, a byte each,
so at most 127 cells across), layers.tsv each layer's scroll offset (x, y in
8-pixel units, a byte each), and a layer's window starts at grid cell
offset / 2 + bounds left (top) / 2. Positions in the place count from layer
0's offset: pixel x is grid column offset / 2 + x / 16 (field/field_map_grid.c;
Project.ground_height).

Made bigger on the right or at the bottom, a window just takes in the cells
past its edge. Made bigger on the left or at the top, a window's offset moves
back instead of its cells moving on: the grid stays as it was, and so do
everything kept by grid cell (chests and stones in spots.tsv, the doors,
signs and step events painted into the behaviour plane, the cell copies of the
scene code). What counts from the place's corner moves by as much: the
people a scene places, its arrival points (and the camera's bounds there), its
exit boxes, and The Lost Age's points, arrival points and camera boxes beside
the map.

Where the bigger windows would run into each other, or into cells the scene
code copies from, the upper layers' windows move to free space with their
cells. One the scene code copies cells into or out of stays where it is (its
calls name grid cells); the change is refused then.

Positions written in the scene code (people walked to a spot, the camera
moved) count from the place's corner too. They are found and listed, from
calls whose parameters are named x and z, or ...X and ...Z (fdActorSetPos,
fdActorWalkTo, SC_MOVE, a scene's own helpers): see code_positions.
"""

import os
import re

from . import grid as gridmod
from . import layout
from .fsio import atomic_write
from .i18n import tr
from .project import read_rows
from .sceneedit import copy_rows

MAX_CELLS = 127  # a byte of 8-pixel units: 254 is the last even bound


# ---- the place's frame ---------------------------------------------------------


def _windows(info):
    """[{"layers": [i..], "x": col, "y": row}] for the layers the place shows,
    layers with the same window together (grid cells)."""
    out = []
    for li, l in enumerate(info.layers):
        if not info.priority[li]:
            continue
        x, y = (l[0] // 2 + info.bounds[0] // 2) % 128, (l[1] // 2 + info.bounds[1] // 2) % 128
        same = next((g for g in out if (g["x"], g["y"]) == (x, y)), None)
        if same:
            same["layers"].append(li)
        else:
            out.append({"layers": [li], "x": x, "y": y})
    return out


def _cells(x, y, w, h):
    return {((x + i) % 128, (y + j) % 128) for j in range(h) for i in range(w)}


def _grids(info):
    """The TableGrids of every edition's grid in the place's own folder."""
    folder = info.folder
    out = []
    for name in sorted(os.listdir(folder)):
        if name.startswith("grid_picture") and name.endswith(".tsv"):
            out.append(gridmod.load_tables(os.path.join(folder, name)))
    return out


def _check_own(project, info):
    """Refuse a place whose frame or grid another place shares, or that isn't
    in the table layout."""
    if not info.tables_layout():
        raise ValueError(tr("This version of the game source keeps places in a way the editor can't resize. "
                            "Update the game source first."))
    if os.path.dirname(info.grid_path()) != info.folder:
        raise ValueError(tr("This place borrows its grid from another place, so it can't be resized on its own."))
    for path in gridmod.table_paths(info.grid_path()).values():
        if os.path.dirname(path) != info.folder:
            raise ValueError(tr("This place borrows part of its grid from another place, so it can't be resized "
                                "on its own."))
    for other in project.maps.values():
        if other is not info and getattr(other, "folder", None) != info.folder and \
                os.path.dirname(other.grid_path()) == info.folder:
            raise ValueError(tr("Another place uses this place's grid, so it can't be resized on its own."))
    for li, l in enumerate(info.layers):
        if info.priority[li] and (l[0] % 2 or l[1] % 2):
            raise ValueError(tr("This place's layers sit between grid squares, so the editor can't resize it."))


def _scene_rows(scenes, info):
    return scenes.for_rows(info.gmaps_rows())


def _copies(project, scenes, info):
    """The cell copies the scene code of the place's scenes can make: [(sx, sy,
    w, h, dx, dy)] in grid cells (sets of one cell left out: they count from
    the window)."""
    from .scene_cells import room_changes
    out = []
    for s in _scene_rows(scenes, info):
        try:
            o = scenes.overlay(s["overlay"])
        except FileNotFoundError:
            continue
        for c in room_changes(project.tbs, o, s["name"]) or ():
            if not isinstance(c[6], tuple):
                out.append(tuple(c[:6]))
    return out


def _fill(planes, windows, w, h, reserved):
    """{plane: value} the grid's unused cells mostly hold, the game's nothing."""
    used = set(reserved)
    for g in windows:
        used |= _cells(g["x"], g["y"], w, h)
    out = {}
    for name, rows in planes.items():
        count = {}
        for y in range(128):
            for x in range(128):
                if (x, y) not in used:
                    v = rows[y][x] & (0xFFF if name == "metatile" else 0xFFFF)
                    count[v] = count.get(v, 0) + 1
        out[name] = max(count, key=count.get) if count else 0
    return out


# ---- making it bigger ----------------------------------------------------------


def plan_resize(project, scenes, info, left, top, right, bottom):
    """What making the place bigger by these many cells on each side does,
    without doing it: {size, windows: [{layers, x, y, to_x, to_y, moves}],
    shift: [dx, dz] pixels, code: [positions in scene code], tables: n}."""
    _check_own(project, info)
    sides = [int(v) for v in (left, top, right, bottom)]
    if any(v < 0 for v in sides):
        raise ValueError(tr("A place can only be made bigger here."))
    left, top, right, bottom = sides
    w, h = info.size
    nw, nh = w + left + right, h + top + bottom
    if (nw, nh) == (w, h):
        raise ValueError(tr("Add at least one square on some side."))
    if nw > MAX_CELLS or nh > MAX_CELLS:
        raise ValueError(tr("A place can be at most {n}×{n} squares; this would be {w}×{h}.", n=MAX_CELLS, w=nw, h=nh))
    if info.bounds[2] + 2 * (nw - w) > 255 or info.bounds[3] + 2 * (nh - h) > 255:
        raise ValueError(tr("A place can be at most {n}×{n} squares; this would be {w}×{h}.", n=MAX_CELLS, w=nw, h=nh))
    windows = _windows(info)
    copies = _copies(project, scenes, info)
    old = {id(g): _cells(g["x"], g["y"], w, h) for g in windows}
    every_old = set().union(*old.values()) if old else set()
    copied = set()
    for sx, sy, cw, ch, dx, dy in copies:
        copied |= _cells(sx, sy, cw, ch) | _cells(dx, dy, cw, ch)
    reserved = copied - every_old  # spare cells the code copies from (or to)

    for g in windows:
        g["to_x"], g["to_y"] = (g["x"] - left) % 128, (g["y"] - top) % 128
        g["moves"] = False
    # Layer 0's window (the one positions count from) grows where it is.
    first = next((g for g in windows if 0 in g["layers"]), windows[0])
    taken = set(reserved)

    def fits(g):
        return not (_cells(g["to_x"], g["to_y"], nw, nh) & taken)

    if not fits(first):
        raise ValueError(tr("The scene code keeps cells just past this side of the place, so it can't grow there."))
    taken |= _cells(first["to_x"], first["to_y"], nw, nh)
    for g in windows:
        if g is first:
            continue
        if fits(g):
            taken |= _cells(g["to_x"], g["to_y"], nw, nh)
            continue
        if copied & old[id(g)]:
            raise ValueError(tr("Layer {n}'s cells are copied by the scene code, so the editor can't move them out "
                                "of the way to make the place bigger.", n=g["layers"][0] + 1))
        spot = _free_spot(taken, nw, nh)
        if spot is None:
            raise ValueError(tr("The grid has no room for all of this place's layers at {w}×{h}.", w=nw, h=nh))
        g["to_x"], g["to_y"], g["moves"] = spot[0], spot[1], True
        taken |= _cells(spot[0], spot[1], nw, nh)
    return {"size": [nw, nh], "was": [w, h], "sides": sides, "windows": windows,
            "shift": [16 * left, 16 * top], "reserved": reserved,
            "code": code_positions(project, scenes, info) if (left or top) else []}


def _free_spot(taken, w, h):
    """The first top-left (row by row) of a w×h block of free cells, or None."""
    free = [[(x, y) not in taken for x in range(128)] for y in range(128)]
    # run[y][x]: free cells from (x, y) rightwards, wrapping
    run = [[0] * 128 for _ in range(128)]
    for y in range(128):
        row = free[y]
        n = 0
        for x in range(255, -1, -1):
            n = n + 1 if row[x % 128] else 0
            if x < 128:
                run[y][x] = min(n, 128)
    for y in range(128):
        for x in range(128):
            if all(run[(y + j) % 128][x] >= w for j in range(h)):
                return x, y
    return None


def resize(project, scenes, info, left, top, right, bottom):
    """Make the place bigger; inside the caller's transaction. Returns the plan
    carried out (plan_resize)."""
    plan = plan_resize(project, scenes, info, left, top, right, bottom)
    if plan["code"]:
        raise ValueError(tr("This place's scene code puts people and the camera at {n} spots counted from its "
                            "top-left corner, and the editor can't shift those yet. Make it bigger on the right or "
                            "at the bottom for now.", n=len(plan["code"])))
    w, h = plan["was"]
    nw, nh = plan["size"]
    left, top = plan["sides"][0], plan["sides"][1]
    windows = plan["windows"]
    for tg in _grids(info):
        planes = tg.planes
        fill = _fill(planes, windows, w, h, plan["reserved"])
        for g in windows:
            if g["moves"]:
                for name, rows in planes.items():
                    block = [[rows[(g["y"] + j) % 128][(g["x"] + i) % 128] for i in range(w)] for j in range(h)]
                    for j in range(h):
                        for i in range(w):
                            rows[(g["y"] + j) % 128][(g["x"] + i) % 128] = fill[name]
                    for j in range(h):
                        for i in range(w):
                            rows[(g["to_y"] + top + j) % 128][(g["to_x"] + left + i) % 128] = block[j][i]
        # The new cells: whatever was there before is nothing of this place's.
        for g in windows:
            inside = _cells(g["to_x"] + left, g["to_y"] + top, w, h)
            for (x, y) in _cells(g["to_x"], g["to_y"], nw, nh) - inside:
                for name, rows in planes.items():
                    rows[y][x] = fill[name]
        gridmod.save_tables(tg)
    _write_frame(info, nw, nh, windows)
    if left or top:
        shift_positions(project, scenes, info, 16 * left, 16 * top, None)
    project.refresh(info)
    return plan


def _write_frame(info, nw, nh, windows):
    """header.tsv's right and bottom, layers.tsv's offsets."""
    header, rows = _raw(info.path)
    w, h = info.size
    for r in rows:  # by what was added: a bound may sit half a square in (Sanctum's bottom is 33)
        r[2], r[3] = str(int(r[2]) + 2 * (nw - w)), str(int(r[3]) + 2 * (nh - h))
    _write_raw(info.path, header, rows)
    moved = {}
    for g in windows:
        for li in g["layers"]:
            moved[li] = (2 * (g["to_x"] - g["x"]), 2 * (g["to_y"] - g["y"]))
    path = os.path.join(info.folder, "layers.tsv")
    header, rows = _raw(path)
    seen = {}
    ed = header.index("edition") if "edition" in header else None
    for r in rows:
        tag = r[ed] if ed is not None and ed < len(r) else ""
        li = seen.get(tag, 0)
        seen[tag] = li + 1
        if li in moved:
            r[0] = str((int(r[0]) + moved[li][0]) % 256)
            r[1] = str((int(r[1]) + moved[li][1]) % 256)
    _write_raw(path, header, rows)


def _raw(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    header = lines[0].split("\t")
    return header, [line.split("\t") for line in lines[1:] if line]


def _write_raw(path, header, rows):
    atomic_write(path, "\n".join(["\t".join(header)] + ["\t".join(r) for r in rows]) + "\n")


# ---- what counts from the place's corner -------------------------------------


def _scene_editor(project, scenes):
    from .names import Names
    from .sceneedit import SceneEditor
    return SceneEditor(project, scenes, Names(project.root))


def _own_tables(project, scenes, info, kind):
    """[(overlay, symbol, rows)] of `kind` this place's scenes load, as the mod
    build sees them; refused when another place's scenes load one too."""
    from .modgen import Overrides
    se = _scene_editor(project, scenes)
    try:
        overlays = se._overlays(info)
    except ValueError:
        return [], None
    ov = Overrides(project.root)
    mine = se._map_scene_ids(info)
    tables = se._tables(overlays, ov, kind, need=False, scene_ids=mine)
    others = {s["id"] for s in scenes.scenes if s["overlay"] in {o.id for o in overlays}} - mine
    if others and tables:
        for o in overlays:
            theirs = se._names_for(o, kind, others)
            shared = [n for oo, n, _ in tables if oo is o and (theirs is None or n in theirs)]
            if shared:
                raise ValueError(tr("Another place's scenes use this place's table {name}, so its positions can't "
                                    "move with this place alone.", name=shared[0]))
    return tables, ov


def _in(box, x, z):
    return box is None or (box[0] <= x < box[2] and box[1] <= z < box[3])


def shift_positions(project, scenes, info, dx, dz, box):
    """Move by (dx, dz) pixels what this place's scenes and files place by
    pixel (inside box, [x0, z0, x1, z1) in pixels, or everywhere). Returns how
    many moved."""
    from .doors import DoorEditor  # noqa: F401  (the scene editors' module, loaded)
    moved = 0
    changed = []
    tables, ov = _own_tables(project, scenes, info, "placements")
    for o, name, rows in tables:
        n = 0
        for r in rows:
            if r["sprite"] < 0:
                break
            if r.get("flags", 0) & 0x02:  # ACTOR_PLACEMENT_AT_SCENE_POINT: x is a point's number
                continue
            if _in(box, r["x"] >> 16, r["z"] >> 16):
                r["x"] += dx << 16
                r["z"] += dz << 16
                n += 1
        if n:
            changed.append((o, name, rows))
            moved += n
    for kind in ("entrances", "regions"):
        tables, _ = _own_tables(project, scenes, info, kind)
        for o, name, rows in tables:
            n = 0
            for r in rows:
                if kind == "entrances":
                    if r["entrance"] < 0:
                        break
                    if not _in(box, r["x"], r["z"]):
                        continue
                    r["x"] += dx
                    r["z"] += dz
                    if box is None:  # the camera's bounds go with the place, not with a moved area
                        for k, d in (("cameraLeft", dx), ("cameraRight", dx), ("cameraTop", dz), ("cameraBottom", dz)):
                            if r[k] != -1:
                                r[k] += d
                    n += 1
                else:
                    if r["minX"] == -1:
                        break
                    if box is not None and not (_in(box, r["minX"], r["minZ"]) and _in(box, r["maxX"] - 1, r["maxZ"] - 1)):
                        continue
                    r["minX"] += dx
                    r["maxX"] += dx
                    r["minZ"] += dz
                    r["maxZ"] += dz
                    n += 1
            if n:
                changed.append((o, name, rows))
                moved += n
    if changed:
        from .modgen import Overrides, generate
        ov = Overrides(project.root)
        for o, name, rows in changed:
            if rows == o.rows(name):
                ov.remove(o.id, name)
            else:
                ov.set(o.id, name, o.tables[name]["kind"], rows)
        ov.save()
        generate(project.root, scenes, ov)
    moved += _shift_map_files(info, dx, dz, box)
    return moved


def _shift_map_files(info, dx, dz, box):
    """The Lost Age's entrances.tsv and points.tsv (pixels) and bounds.tsv
    (cells), every edition's row."""
    from .map_entrances import scene_folder
    folder = scene_folder(info)
    if not folder:
        return 0
    moved = 0
    for name, cols, unit in (("entrances", ("x", "z"), 1), ("points", ("x", "z"), 1),
                             ("bounds", ("left", "top", "right", "bottom"), 16)):
        for f in sorted(os.listdir(folder)):
            if not (f == name + ".tsv" or (f.startswith(name + "_") and f.endswith(".tsv"))):
                continue
            path = os.path.join(folder, f)
            header, rows = _raw(path)
            if not all(c in header for c in cols):
                continue
            idx = [header.index(c) for c in cols]
            n = 0
            for r in rows:
                vals = [int(r[i]) for i in idx]
                if unit == 1:
                    if not _in(box, vals[0], vals[1]):
                        continue
                    r[idx[0]], r[idx[1]] = str(vals[0] + dx), str(vals[1] + dz)
                else:
                    if box is not None:
                        continue  # a camera box belongs to the place, not to a moved area
                    cx, cz = dx // 16, dz // 16
                    r[idx[0]], r[idx[1]] = str(vals[0] + cx), str(vals[1] + cz)
                    r[idx[2]], r[idx[3]] = str(vals[2] + cx), str(vals[3] + cz)
                n += 1
            if n:
                _write_raw(path, header, rows)
                moved += n
    return moved


# ---- positions in the scene code -------------------------------------------------

_PARAMS_CACHE = {}
RELATIVE = re.compile(r"^(d[xyz]$|delta|offset|step|speed|distance|radius)", re.I)
GRID = re.compile(r"MapGrid|Metatile|Cell", re.I)


# A function's declaration or definition: a return type before its name on the line.
DECLARATION = re.compile(r"^[ \t]*(?:(?:static|inline|const|extern|INLINE)\s+)*[A-Za-z_]\w*[\s\*]+(\w+)\s*"
                         r"\(([^;{}()]*)\)\s*(?:\{|;)", re.M)
NOT_A_SPOT = re.compile(r"By|Offset|Relative|Delta|Shake", re.I)  # moves by an amount, or shakes
TABLE_ROW = re.compile(r"PLACEMENT|ENTRANCE|REGION")  # rows of the scene tables: those move through the editor's own copies


def _signatures(texts):
    """{function or macro: [parameter names]} from these sources."""
    out = {}
    for text in texts:
        for m in re.finditer(r"#define\s+(\w+)\(([^)]*)\)", text):
            out[m.group(1)] = [p.strip() for p in m.group(2).split(",")]
        for m in DECLARATION.finditer(text):
            params = m.group(2).strip()
            if not params or params == "void" or m.group(1) in ("if", "while", "for", "switch", "return", "sizeof"):
                continue
            names = []
            for p in params.split(","):
                ids = re.findall(r"\w+", p)
                if len(ids) < 2:  # a call, not a declaration
                    names = None
                    break
                names.append(ids[-1])
            if names:
                out.setdefault(m.group(1), names)
    return out


def _position_args(params):
    """[(i, j)] argument pairs that are a position in the place: x and z, or
    ...X and ...Z (not offsets)."""
    pairs = []
    for i, p in enumerate(params):
        if RELATIVE.match(p):
            continue
        if p == "x":
            j = next((k for k, q in enumerate(params) if q == "z"), None)
        elif p.endswith("X") and len(p) > 1:
            j = next((k for k, q in enumerate(params) if q == p[:-1] + "Z"), None)
        else:
            continue
        if j is not None:
            pairs.append((i, j))
    return pairs


def _headers(tbs):
    key = tbs
    if key not in _PARAMS_CACHE:
        texts = []
        inc = os.path.join(os.path.dirname(tbs), "include")
        for folder, _, files in os.walk(inc):
            for f in files:
                if f.endswith(".h"):
                    with open(os.path.join(folder, f), encoding="utf-8", errors="replace") as fh:
                        texts.append(fh.read())
        _PARAMS_CACHE[key] = _signatures(texts)
    return _PARAMS_CACHE[key]


def _split_args(text, start):
    """(args, end) of the call whose '(' is at start."""
    depth, args, cur, i = 0, [], [], start
    while i < len(text):
        c = text[i]
        if c == "(":
            depth += 1
            if depth > 1:
                cur.append(c)
        elif c == ")":
            depth -= 1
            if depth == 0:
                args.append("".join(cur))
                return args, i + 1
            cur.append(c)
        elif c == "," and depth == 1:
            args.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    return None, start


NUMBER = re.compile(r"\s*-?\d+\s*")


def code_positions(project, scenes, info):
    """[{file, line, call, x, z}] positions written as numbers in the scene code
    of this place's scenes, found by parameter name (see the module's notes).
    Code shared with another place's scenes is listed too, with "shared"."""
    from .doors import _scene_files
    mine = {s["overlay"] for s in _scene_rows(scenes, info)}
    out = []
    sigs = dict(_headers(project.tbs))
    files = []
    for ovl in sorted(mine):
        try:
            o = scenes.overlay(ovl)
        except FileNotFoundError:
            continue
        shared = any(s["overlay"] == ovl and s not in _scene_rows(scenes, info) for s in scenes.scenes)
        for path in _scene_files(project.tbs, o):
            files.append((path, shared))
    texts = {}
    for path, _ in files:
        with open(path, encoding="utf-8", errors="replace") as f:
            texts[path] = f.read()
    for name, params in _signatures(texts.values()).items():
        sigs.setdefault(name, params)
    wanted = {name: _position_args(p) for name, p in sigs.items()}
    wanted = {k: v for k, v in wanted.items() if v and not GRID.search(k) and not NOT_A_SPOT.search(k) and not TABLE_ROW.search(k)}
    if not wanted:
        return out
    call = re.compile(r"\b(" + "|".join(sorted(map(re.escape, wanted), key=len, reverse=True)) + r")\s*\(")
    for path, shared in files:
        text = texts[path]
        for m in call.finditer(text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            if text[line_start:m.start()].lstrip().startswith(("#define", "//", "*")):
                continue
            args, _ = _split_args(text, m.end() - 1)
            if not args:
                continue
            for i, j in wanted[m.group(1)]:
                if j >= len(args) or not NUMBER.fullmatch(args[i]) or not NUMBER.fullmatch(args[j]):
                    continue
                x, z = int(args[i]), int(args[j])
                if (x, z) == (0, 0):
                    continue  # put out of the way, not a spot in the place
                out.append({"file": os.path.relpath(path, project.root), "line": text.count("\n", 0, m.start()) + 1,
                            "call": m.group(1), "x": x, "z": z, "shared": shared})
    return out


# ---- moving an area --------------------------------------------------------------


def move_area(project, scenes, info, x, y, w, h, dx, dy, carry=True):
    """Move the cells of the window area (x, y, w, h) by (dx, dy) cells, on every
    layer and plane of every edition's grid; the cells left behind become the
    grid's nothing. With carry, what stands in the area (people, arrival
    points, exit boxes, chests and stones) moves with it. Returns
    {moved, code}: how many things moved, and positions in the scene code
    inside the area (left as they are)."""
    _check_own(project, info)
    x, y, w, h, dx, dy = (int(v) for v in (x, y, w, h, dx, dy))
    W, H = info.size
    if w < 1 or h < 1 or x < 0 or y < 0 or x + w > W or y + h > H:
        raise ValueError(tr("Pick an area inside the place."))
    if (dx, dy) == (0, 0):
        raise ValueError(tr("Drag the area somewhere else to move it."))
    if x + dx < 0 or y + dy < 0 or x + dx + w > W or y + dy + h > H:
        raise ValueError(tr("The area would end up outside the place. Make the place bigger first."))
    windows = _windows(info)
    copies = _copies(project, scenes, info)
    for g in windows:
        area = _cells(g["x"] + x, g["y"] + y, w, h) | _cells(g["x"] + x + dx, g["y"] + y + dy, w, h)
        for sx, sy, cw, ch, tx, ty in copies:
            if area & (_cells(sx, sy, cw, ch) | _cells(tx, ty, cw, ch)):
                raise ValueError(tr("The scene code copies cells in this area (a door that opens, a bridge that "
                                    "lowers), so it can't be moved."))
    reserved = set()
    for sx, sy, cw, ch, tx, ty in copies:
        reserved |= _cells(sx, sy, cw, ch) | _cells(tx, ty, cw, ch)
    for tg in _grids(info):
        planes = tg.planes
        fill = _fill(planes, windows, W, H, reserved)
        for g in windows:
            for name, rows in planes.items():
                block = [[rows[(g["y"] + y + j) % 128][(g["x"] + x + i) % 128] for i in range(w)] for j in range(h)]
                for j in range(h):
                    for i in range(w):
                        rows[(g["y"] + y + j) % 128][(g["x"] + x + i) % 128] = fill[name]
                for j in range(h):
                    for i in range(w):
                        rows[(g["y"] + y + dy + j) % 128][(g["x"] + x + dx + i) % 128] = block[j][i]
        gridmod.save_tables(tg)
    moved = 0
    # Pixels count from layer 0's offset, the window from bounds left and top on.
    bx, bz = info.bounds[0] * 8, info.bounds[1] * 8
    box = [bx + x * 16, bz + y * 16, bx + (x + w) * 16, bz + (y + h) * 16]
    if carry:
        moved += shift_positions(project, scenes, info, dx * 16, dy * 16, box)
        moved += _move_markers(project, info, windows, x, y, w, h, dx, dy)
    code = [c for c in code_positions(project, scenes, info) if _in(box, c["x"], c["z"])]
    return {"moved": moved, "code": code}


def _move_markers(project, info, windows, x, y, w, h, dx, dy):
    """Chests and stones (spots.tsv, grid cells) standing in the area: but they
    are grid cells of layer 0's window, so they follow it."""
    if not project.has_markers(info):
        return 0
    first = next((g for g in windows if 0 in g["layers"]), None)
    if first is None:
        return 0
    path, t = project.load_markers(info)
    area = _cells(first["x"] + x, first["y"] + y, w, h)
    n = 0
    for r in t.rows:
        if tuple(r[:3]) == (0xFF, 0xFF, 0xFF):
            continue
        if (r[0], r[1]) in area:
            r[0], r[1] = (r[0] + dx) % 128, (r[1] + dy) % 128
            n += 1
    if n:
        t.save()
    return n
