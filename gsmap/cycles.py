"""Moving colours: colour cycles a modder adds to a place.

A cycle turns a run of one colour row's colours one place every few frames,
as the game's own flowing water does: each colour takes its neighbour's, and
the last (or first) goes round to the other end. The game's own cycles are
written into each scene's code and stay as they are; these are the editor's.

They're kept in the mod folder's overrides.json, under "cycles":
{"<place>": {"rows": [its gMaps rows], "cycles": [{"row", "first", "last",
"frames", "forward"}]}}, and built into mod.c (c_code) through the hook the
scene tables use: for every scene of the place, Mod_SceneLoaded points the
overlay's initialize entry at a wrapper that starts one frame function and
then runs the scene's own. That function keeps nothing in RAM (the mod has
none): on each frame whose count `frames` divides, it turns the colours in
the palette itself. The Colours panel's preview follows the same rule
(static/paledit.js): after k steps, colour i of a forward run shows the one
k places before it. Without cycles nothing of this is in mod.c, and without
GSMOD the hook is nothing, so the game builds as before.
"""

import copy
import os

from . import layout
from .i18n import tr
from .modgen import Overrides, generate

KEY = "cycles"
ROWS = 14            # a place's own colour rows (gsmap.tileset.ROWS); 14 and 15 are the menus'
MOST = 8             # cycles a place may have
FRAMES = (1, 255)    # frames between steps
BG_PALETTE = 0x05000000


def check(cycles):
    """The cycles as stored: [{row, first, last, frames, forward}], or
    ValueError saying in plain words what's wrong."""
    if not isinstance(cycles, list):
        raise ValueError(tr("Those aren't moving colours."))
    if len(cycles) > MOST:
        raise ValueError(tr("A place can have at most {n} sets of moving colours.", n=MOST))
    out, taken = [], {}
    for n, c in enumerate(cycles, 1):
        if not isinstance(c, dict):
            raise ValueError(tr("Those aren't moving colours."))
        try:
            row, first, last, frames = (int(c[k]) for k in ("row", "first", "last", "frames"))
        except (KeyError, TypeError, ValueError):
            raise ValueError(tr("Those aren't moving colours.")) from None
        if any(isinstance(c[k], bool) or not isinstance(c[k], (int, float)) or c[k] != int(c[k])
               for k in ("row", "first", "last", "frames")):
            raise ValueError(tr("Those aren't moving colours."))
        if not 0 <= row < ROWS:
            raise ValueError(tr("Moving colours {n}: the row must be 0 to {last}.", n=n, last=ROWS - 1))
        if not 1 <= first < last <= 15:
            raise ValueError(tr("Moving colours {n}: pick at least two colours, from 1 to 15 (colour 0 is "
                                "see-through).", n=n))
        if not FRAMES[0] <= frames <= FRAMES[1]:
            raise ValueError(tr("Moving colours {n}: a step every {low} to {high} frames.",
                                n=n, low=FRAMES[0], high=FRAMES[1]))
        for i in range(first, last + 1):
            if (row, i) in taken:
                raise ValueError(tr("Moving colours {n} and {m} both move colour {c} of row {row}: they would "
                                    "fight over it.", n=taken[(row, i)], m=n, c=i, row=row))
            taken[(row, i)] = n
        out.append({"row": row, "first": first, "last": last, "frames": frames, "forward": c.get("forward") is not False})
    return out


class Cycles:
    def __init__(self, project, scenes):
        self.project, self.scenes = project, scenes

    def why_not(self, info):
        """Why this place can't have moving colours, or None."""
        if not layout.sgl(self.project.root):
            return tr("This version of the game source is too old for moving colours: update it first.")
        if self.scenes is None or not self.scenes.for_rows(info.gmaps_rows()):
            return tr("No scene shows this place, so its colours can't move in the game.")
        return None

    def read(self, info):
        """{cycles: [...], why: None or why none can be added, scenes: how
        many scenes show the place}."""
        entry = (Overrides(self.project.root).data.get(KEY) or {}).get(info.number) or {}
        scenes = self.scenes.for_rows(info.gmaps_rows()) if self.scenes is not None else []
        return {"cycles": copy.deepcopy(entry.get("cycles", [])), "why": self.why_not(info), "scenes": len(scenes)}

    def write(self, info, cycles):
        """Keep the place's cycles (none: forget them) and make mod.c again.
        Call inside the editor's transaction, so Undo puts the files back."""
        cycles = check(cycles)
        if cycles:
            why = self.why_not(info)
            if why:
                raise ValueError(why)
        ov = Overrides(self.project.root)
        kept = copy.deepcopy(ov.data.get(KEY) or {})
        if cycles:
            kept[info.number] = {"rows": sorted(info.gmaps_rows()), "cycles": cycles}
        else:
            kept.pop(info.number, None)
        if kept:
            ov.data[KEY] = kept
        else:
            ov.data.pop(KEY, None)
        if cycles and self.scenes is not None:
            rows_now = {n: i.gmaps_rows() for n, i in self.project.maps.items()}
            for a, b, row, c in overlaps(self.scenes, ov, rows_now):
                if info.number in (a, b):
                    raise ValueError(tr("{other} is shown by a scene that shows this place too, and its moving "
                                        "colours already move colour {c} of row {row}: they would fight over it. "
                                        "Pick other colours.", other=b if a == info.number else a, c=c, row=row))
        if kept or os.path.exists(ov.path):  # none, and no file yet: none made for nothing
            ov.save()
        summary = generate(self.project.root, self.scenes, ov)
        return {"cycles": cycles, "enabled": summary["enabled"]}


def place_rows(root):
    """{place: its gMaps rows now}, or None when the places can't be read."""
    from .project import Project
    try:
        return {n: info.gmaps_rows() for n, info in Project(root).maps.items()}
    except (SystemExit, OSError, ValueError):
        return None


def _entries(overrides, rows_now):
    """(place, cycles, gMaps rows) of every entry the game gets. The rows are
    the place's as they are now (a game source update can move them); a place
    no longer there is left out of the game, its entry kept in the file in
    case it comes back. Without `rows_now`, the rows kept at saving."""
    for number, entry in sorted((overrides.data.get(KEY) or {}).items()):
        try:
            cycles = check(entry.get("cycles"))
        except (ValueError, AttributeError):
            continue  # a hand-damaged entry: left out of the game, kept in the file
        if rows_now is None:
            rows = set(entry.get("rows") or [])
        elif number in rows_now:
            rows = rows_now[number]
        else:
            continue
        yield number, cycles, rows


def _scene_cycles(scenes, overrides, rows_now=None):
    """{scene id: [cycles]} from every place's, the scenes of the English
    build; a scene shown by two places with cycles gets both's."""
    out = {}
    for _, cycles, rows in _entries(overrides, rows_now):
        for s in scenes.for_rows(rows):
            out.setdefault(s["id"], []).extend(cycles)
    return out


def overlaps(scenes, overrides, rows_now):
    """[(place, other place, row, colour)]: two places one scene shows both
    move that colour, so it would turn twice as fast, or the two fight over it."""
    by_scene = {}
    for number, cycles, rows in _entries(overrides, rows_now):
        for s in scenes.for_rows(rows):
            by_scene.setdefault(s["id"], []).append((number, cycles))
    found = {}
    for _, places in sorted(by_scene.items()):
        taken = {}
        for number, cycles in places:
            for c in cycles:
                for i in range(c["first"], c["last"] + 1):
                    other = taken.setdefault((c["row"], i), number)
                    if other != number:
                        found.setdefault(tuple(sorted((other, number))), (c["row"], i))
    return [(a, b, row, i) for (a, b), (row, i) in sorted(found.items())]


# Turns colours first to last (counted from the BG palette's first) one place.
TURN_C = [
    "/* Moving colours: each turns a run of one BG palette row one place. */",
    "static void Mod_TurnColours(u32 first, u32 last, u32 forward) {",
    f"  volatile u16 *colour = (volatile u16 *)0x{BG_PALETTE:08x};",
    "  u16 kept;",
    "  u32 i;",
    "  if (forward) {",
    "    kept = colour[last];",
    "    for (i = last; i > first; i--)",
    "      colour[i] = colour[i - 1];",
    "    colour[first] = kept;",
    "  } else {",
    "    kept = colour[first];",
    "    for (i = first; i < last; i++)",
    "      colour[i] = colour[i + 1];",
    "    colour[last] = kept;",
    "  }",
    "}",
    "",
]


def c_code(root, scenes, overrides, skip=()):
    """(C lines, [(scene id, initialize wrapper)]) for mod.c: the cycles'
    frame functions and the wrappers that start them, one of each for
    scenes alike. Scenes in `skip`, scenes whose overlay hasn't been built
    (mod.c is made again after every build) and ones with no start-up are
    left out. Nothing for a checkout too old (layout.sgl)."""
    if not layout.sgl(root):
        return [], []
    lines, cases = [], []
    turners, starters = {}, {}  # cycles -> frame function; (start-up, frame function) -> wrapper
    rows_now = place_rows(root) if overrides.data.get(KEY) else None
    for sid, cycles in sorted(_scene_cycles(scenes, overrides, rows_now).items()):
        scene = next((s for s in scenes.scenes if s["id"] == sid), None)
        if scene is None or sid in skip:
            continue
        try:
            o = scenes.overlay(scene["overlay"])
        except FileNotFoundError:
            continue
        init = o.getters["initialize"]
        if not init:
            continue
        if not lines:
            lines += TURN_C
        key = tuple((c["row"], c["first"], c["last"], c["frames"], c["forward"]) for c in cycles)
        turn = turners.get(key)
        if turn is None:
            turn = turners[key] = f"Mod_Cycles_{len(turners)}"
            lines.append(f"static void {turn}(void) {{")
            lines.append("  u32 tick = TickCount;")
            for c in cycles:
                first, last = c["row"] * 16 + c["first"], c["row"] * 16 + c["last"]
                lines.append(f"  if (tick % {c['frames']} == 0) /* row {c['row']}, colours {c['first']}-{c['last']} */")
                lines.append(f"    Mod_TurnColours({first}, {last}, {1 if c['forward'] else 0});")
            lines.append("}")
            lines.append("")
        start = starters.get((init, turn))
        if start is None:
            start = starters[(init, turn)] = f"Mod_CyclesStart_{len(starters)}"
            name = o.getter_name("initialize") or f"0x{init:08x}"
            lines.append(f"static s32 {start}(void) {{ /* {turn}, then {name} (overlay {o.id:#x}) */")
            lines.append(f"  slSetEvent({turn}, EVENT_PASS_TICK);")
            lines.append(f"  return ((s32 (*)(void))0x{init:08x})();")
            lines.append("}")
            lines.append("")
        cases.append((sid, start))
    return lines, cases
