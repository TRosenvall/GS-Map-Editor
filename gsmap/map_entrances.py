"""A map's own arrival points and scene points (The Lost Age).

The Lost Age keeps most arrival points beside the map, not in the scene's C:
entrances.tsv, `id x z flags` (pixels; flags: facing in sixteenths of a turn
in the low nibble, 0x10 stands 8 pixels up, 0x20 keeps the camera's bounds),
packed with points.tsv (`id x z`, where chests and placed actors stand) and
bounds.tsv into the map's scene block. Field_ApplyEntrance
(field/field_sequence_run.c) takes the scene's C entrance row for the number
asked for, else the map's row, else the C table's first row.

The English edition reads the files contents.tsv names for it (scene.scene.lz,
or another map's, empty_map/scene.scene.lz); _ja files and other editions'
rows are never touched. A save rewrites only the cells that changed, so an
unchanged table stays byte for byte as it was.
"""

import os

from . import layout
from .fsio import atomic_write

# The pseudo table the Scene panel edits a map's arrival points through.
SYMBOL = "gMap_EntrancesOnTheMap"
FACING_STEP = 0x1000  # a sixteenth of a turn, the facing nibble's unit


def scene_folder(info):
    """The folder of the scene block the English edition loads for this map,
    or None when the map has none (or the game keeps arrival points in C)."""
    if not layout.MAP_ENTRANCES or not info.tables_layout():
        return None
    from .project import read_rows
    try:
        _, rows = read_rows(os.path.join(info.folder, "contents.tsv"))
    except OSError:
        return None
    for block, file, *_ in rows:
        if block == "scene" and file:
            if "/" in file:
                return os.path.dirname(os.path.join(os.path.dirname(info.folder), file))
            return info.folder
    return None


def _path(info, name):
    folder = scene_folder(info)
    return os.path.join(folder, name) if folder and name else None


def entrances_path(info):
    return _path(info, layout.MAP_ENTRANCES)


def _read(path, columns):
    """[(line index, {column: int})] of a table's rows, and its lines."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        return [], []
    header = lines[0].split("\t")
    if not all(c in header for c in columns):
        return [], lines
    at = [header.index(c) for c in columns]
    ed = header.index("edition") if "edition" in header else None
    out = []
    for i, line in enumerate(lines[1:], 1):
        if not line:
            continue
        cells = line.split("\t")
        if ed is not None and ed < len(cells) and cells[ed] not in ("", "en"):
            continue
        try:
            out.append((i, {c: int(cells[a], 0) for c, a in zip(columns, at)}))
        except (IndexError, ValueError):
            continue
    return out, lines


def read_entrances(info):
    """[{entrance, x, z, flags, facing}] of the map's arrival points, in file order."""
    path = entrances_path(info)
    if not path:
        return []
    rows, _ = _read(path, ("id", "x", "z", "flags"))
    return [{"entrance": r["id"], "x": r["x"], "z": r["z"], "flags": r["flags"],
             "facing": (r["flags"] & 15) * FACING_STEP} for _, r in rows]


def read_points(info):
    """{point id: (x, z)} of the map's scene points (pixels)."""
    path = _path(info, layout.MAP_POINTS)
    if not path:
        return {}
    rows, _ = _read(path, ("id", "x", "z"))
    return {r["id"]: (r["x"], r["z"]) for _, r in rows}


def as_table_rows(entrances, hidden=()):
    """The map's arrival points as SceneEntrance rows the Scene panel edits,
    leaving out numbers in `hidden` (the scene's C rows win those), ended as a
    C table is."""
    rows = [{"entrance": e["entrance"], "requiredFlag": -1, "x": e["x"], "y": 0, "z": e["z"],
             "facing": e["facing"], "unused1": 0, "cameraLeft": -1, "cameraTop": -1, "cameraRight": -1,
             "cameraBottom": -1, "unused2": 0, "flags": e["flags"]}
            for e in entrances if e["entrance"] not in hidden]
    return rows + [{"entrance": -1, "requiredFlag": 0, "x": 0, "y": 0, "z": 0, "facing": 0, "unused1": 0,
                    "cameraLeft": 0, "cameraTop": 0, "cameraRight": 0, "cameraBottom": 0, "unused2": 0}]


def save_entrances(info, rows):
    """Write the positions (and flags, when given) of these rows back to the
    map's entrances.tsv, by number: rows not given, and every other line, stay
    as they are. Returns whether the file changed."""
    path = entrances_path(info)
    if not path:
        raise ValueError("this map keeps no arrival points of its own")
    table, lines = _read(path, ("id", "x", "z", "flags"))
    header = lines[0].split("\t")
    cols = {c: header.index(c) for c in ("x", "z", "flags")}
    wanted = {}
    for r in rows:
        n = int(r["entrance"])
        if n < 0:
            continue
        x, z = int(r["x"]), int(r["z"])
        if not (-32768 <= x <= 32767 and -32768 <= z <= 32767):
            raise ValueError(f"arrival point {n} is off the map")
        wanted.setdefault(n, (x, z, r.get("flags")))
    changed = False
    seen = set()
    for i, r in table:
        if r["id"] not in wanted or r["id"] in seen:
            continue
        seen.add(r["id"])  # the first row of a number is the one the game finds
        x, z, flags = wanted[r["id"]]
        new = {"x": x, "z": z, "flags": r["flags"] if flags is None else int(flags)}
        cells = lines[i].split("\t")
        for c, v in new.items():
            if v != r[c]:
                cells[cols[c]] = str(v)
                changed = True
        lines[i] = "\t".join(cells)
    missing = set(wanted) - seen
    if missing:
        raise ValueError(f"no arrival point {min(missing)} in {os.path.basename(path)}")
    if changed:
        atomic_write(path, "\n".join(lines))
    return changed
