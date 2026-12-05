"""Numbers in a place's scene code that say where something is, found and
moved with the place (gsmap/reshape.py).

Two kinds of position are written into scene code as plain numbers:

- a spot in the place, in pixels from its corner (layer 0's offset): a
  person set down or walked somewhere, the camera moved. Calls are known by
  their parameters' names, from the headers and the scene's own source:
  `x` and `z`, or `...X` and `...Z` (fdActorSetPos(actor, x, z),
  fdCameraMoveTo(x, y, z, pan), SC_MOVE(x, y, z), a scene's own helpers),
  not offsets (dx, dz) nor functions that move by an amount (...By...,
  ...Offset...). A FIXED parameter takes 16.16 pixels (toFIXED(n) or n << 16
  written out); the rest whole pixels. The Lost Age's cell behaviour sets
  (layout.CELL_SETS) take 16.16 pixels too. (0, 0) means out of the way, not
  a spot, and is left alone.
- a grid cell, for the cell copies (layout.CELL_COPIES: source, size,
  destination) and the map edits and animations that draw at a cell
  (parameters ...X and ...Y of functions about the map grid).

One overlay's code can serve several rooms, and rooms of other places. A
number is changed only where it runs in a room of this place and in no room
of another place: from each room, what it runs is followed as
gsmap/scene_cells.py follows it (its trigger and placement tables, its
start-up function, every function they name), with the branches that test
for another room left out. A number in code another place's rooms run too is
a conflict. Code no room is found to run (reached some other way) counts as
this place's when its overlay serves no other place, else it is listed and
left alone.
Only numbers are changed: a named constant is listed, not changed.
"""

import os
import re

from . import layout
from .fsio import atomic_write
from .doors import _scene_files, sources_generation
from .getters import _decide, _matching, _scene_macros
from .sceneedit import scene_tables
from .scene_cells import DEFINITION, IDENTIFIER, INLINE, ROOM_KINDS

RELATIVE = re.compile(r"^(d[xyz]$|delta|offset|step|speed|distance|radius)", re.I)
NOT_A_SPOT = re.compile(r"By|Offset|Relative|Delta|Shake", re.I)
TABLE_ROW = re.compile(r"PLACEMENT|ENTRANCE|REGION")  # scene table rows: moved through the editor's own copies
GRIDLIKE = re.compile(r"MapGrid|Metatile|Cell|MapEdit|MAP_EDIT|MapCopy", re.I)
DECLARATION = re.compile(r"^[ \t]*(?:(?:static|inline|const|extern|INLINE)\s+)*[A-Za-z_]\w*[\s\*]+(\w+)\s*"
                         r"\(([^;{}()]*)\)\s*(?:\{|;)", re.M)
LITERAL = re.compile(r"^(\s*)(-?(?:0x[0-9a-fA-F]+|\d+))(\s*)$")
FIXED_LITERAL = re.compile(r"^(\s*toFIXED\s*\(\s*)(-?\d+)(\s*\)\s*)$")


def _blank_comments(text):
    """The text with its comments as spaces (newlines kept): offsets stay."""
    return re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


# ---- what the functions take --------------------------------------------------


def _signatures(texts):
    """{name: [(parameter name, its type text)]} of the functions and macros
    these sources declare."""
    out = {}
    for text in texts:
        for m in re.finditer(r"#define\s+(\w+)\(([^)]*)\)", text):
            out.setdefault(m.group(1), [(p.strip(), "") for p in m.group(2).split(",")])
        for m in DECLARATION.finditer(text):
            params = m.group(2).strip()
            if not params or params == "void" or m.group(1) in ("if", "while", "for", "switch", "return", "sizeof"):
                continue
            got = []
            for p in params.split(","):
                ids = re.findall(r"\w+", p)
                if len(ids) < 2:
                    got = None
                    break
                got.append((ids[-1], " ".join(ids[:-1])))
            if got:
                out.setdefault(m.group(1), got)
    return out


_HEADERS = {}


def _header_signatures(tbs):
    inc = os.path.join(os.path.dirname(tbs), "include")
    key = (inc, sources_generation(tbs))
    if key not in _HEADERS:
        texts = []
        for folder, _, files in os.walk(inc):
            for f in files:
                if f.endswith(".h"):
                    with open(os.path.join(folder, f), encoding="utf-8", errors="replace") as fh:
                        texts.append(_blank_comments(fh.read()))
        _HEADERS.clear()
        _HEADERS[key] = _signatures(texts)
    return _HEADERS[key]


def _spot_pairs(params):
    """[(i, j, fixed)] argument pairs that are a spot in the place, in pixels."""
    names = [p for p, _ in params]
    out = []
    for i, (p, typ) in enumerate(params):
        if RELATIVE.match(p):
            continue
        if p == "x":
            j = names.index("z") if "z" in names else None
        elif len(p) > 1 and p.endswith("X"):
            j = names.index(p[:-1] + "Z") if p[:-1] + "Z" in names else None
        else:
            continue
        if j is not None:
            out.append((i, j, "FIXED" in typ))
    return out


def _cell_pairs(params):
    """[(i, j)] argument pairs that are a grid cell: ...X with ...Y."""
    names = [p for p, _ in params]
    out = []
    for i, p in enumerate(names):
        if len(p) > 1 and p.endswith("X") and p[:-1] + "Y" in names and not RELATIVE.match(p):
            out.append((i, names.index(p[:-1] + "Y")))
    return out


def catalog(tbs, texts):
    """({call: [(i, j, fixed)]} spots, {call: [(sx, sy, w, h, dx, dy)]} copies,
    {call: [(i, j)]} cells drawn at)."""
    sigs = dict(_header_signatures(tbs))
    for name, params in _signatures(texts).items():
        sigs.setdefault(name, params)
    spots, cells = {}, {}
    for name, params in sigs.items():
        if TABLE_ROW.search(name):
            continue
        if NOT_A_SPOT.search(name):
            continue
        if GRIDLIKE.search(name):
            pairs = _cell_pairs(params)
            if pairs and name not in layout.CELL_COPIES and name not in layout.CELL_SETS:
                cells[name] = pairs
            continue
        pairs = _spot_pairs(params)
        if pairs:
            spots[name] = [(i, j, fixed or name.endswith("FX")) for i, j, fixed in pairs]
    for name, (xi, zi, _, _) in layout.CELL_SETS.items():
        spots[name] = [(xi, zi, True)]
    copies = {}
    for name in layout.CELL_COPIES:
        order = layout.CELL_COPY_ORDER.get(name, (0, 1, 2, 3, 4, 5))
        copies[name] = order
    return spots, copies, cells


# ---- what each room runs ------------------------------------------------------


class Source:
    """A scene source: its text, the same with comments blanked, and its
    top-level definitions as {name: (start, end)} (the braces)."""

    def __init__(self, path, text=None):
        self.path = path
        if text is None:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        self.text = text
        self.plain = _blank_comments(self.text)
        self.defs = {}
        for pattern in (DEFINITION, INLINE):
            for m in pattern.finditer(self.plain):
                start = m.end() - 1
                try:
                    end = _matching(self.plain, start, "{", "}")
                except ValueError:
                    continue
                self.defs.setdefault(m.group(1), (start, end))

    def def_at(self, pos):
        for name, (s, e) in self.defs.items():
            if s <= pos < e:
                return name
        return None

    def line(self, pos):
        return self.text.count("\n", 0, pos) + 1


def _dead(plain, start, end, decide):
    """[(s, e)] spans of plain[start:end] a room never runs: the side of an
    `if` that a test of which room is playing rules out."""
    from .scene_cells import _statement_span
    out, pos = [], start
    for m in re.finditer(r"\bif\s*\(", plain[start:end]):
        at = start + m.start()
        if at < pos:
            continue
        open_paren = start + m.end() - 1
        try:
            close = _matching(plain, open_paren, "(", ")")
        except ValueError:
            break
        verdict = decide(plain[open_paren + 1:close - 1])
        if verdict is None:
            continue
        then_s, then_e = _statement_span(plain, close)
        else_span = None
        after = then_e
        while after < len(plain) and plain[after] in " \t\r\n":
            after += 1
        if plain.startswith("else", after) and not re.match(r"\w", plain[after + 4:after + 5]):
            else_span = _statement_span(plain, after + 4)
        if verdict:
            out += _dead(plain, then_s, then_e, decide)
            if else_span:
                out.append(else_span)
        else:
            out.append((then_s, then_e))
            if else_span:
                out += _dead(plain, else_span[0], else_span[1], decide)
        pos = else_span[1] if else_span else then_e
    return out


def room_live(tbs, overlay, sources, scene_name):
    """{(path, def name): dead spans} of what the room runs."""
    macros = _scene_macros(tbs)

    def decide(cond):
        cond = re.sub(r"\bSCENE_\w+\b", lambda m: f"(s32)&SceneId_{macros[m.group(0)]}"
                      if m.group(0) in macros else m.group(0), cond)
        return _decide(" ".join(cond.split()), scene_name or "")
    where = {}
    for src in sources:
        for name in src.defs:
            where.setdefault(name, src)
    roots = []
    for kind in ROOM_KINDS:
        found = scene_tables(tbs, overlay, kind, scene_name)
        roots += found if found is not None else [n for n, t in overlay.tables.items() if t["kind"] == kind]
    for getter in ("initialize", "prepareMap"):
        start = overlay.getter_name(getter) if getter in overlay.getters else None
        if start:
            roots.append(start)
    live, queue = {}, [r for r in roots if r in where]
    seen = set(queue)
    while queue:
        name = queue.pop(0)
        src = where[name]
        s, e = src.defs[name]
        dead = _dead(src.plain, s, e, decide)
        live[(src.path, name)] = dead
        text = list(src.plain[s:e])
        for ds, de in dead:
            text[ds - s:de - s] = " " * (de - ds)
        for word in IDENTIFIER.findall("".join(text)):
            if word in where and word not in seen:
                seen.add(word)
                queue.append(word)
    return live


def _runs(live, path, name, pos):
    dead = live.get((path, name))
    return dead is not None and not any(s <= pos < e for s, e in dead)


# ---- finding and changing the numbers -----------------------------------------


def _args(plain, open_paren):
    """[(start, end)] of a call's arguments, or None."""
    try:
        close = _matching(plain, open_paren, "(", ")")
    except ValueError:
        return None
    out, depth, start = [], 0, open_paren + 1
    for i in range(open_paren + 1, close - 1):
        c = plain[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            out.append((start, i))
            start = i + 1
    out.append((start, close - 1))
    return out


KEEP = re.compile(r"^\w*KEEP\w*$")
CONSTANT = re.compile(r"^[A-Z0-9_+\-*() \t\n]+$")


def _arg(text, start, end, numbers):
    """What one argument is: {s, e, form, value, lead, core, trail}. form is
    "num" (a number), "fixed" (toFIXED of a number: value in pixels),
    "expr" (named constants and arithmetic: value worked out if it can be),
    "keep" (a ..._KEEP: no change asked) or "live" (worked out while playing)."""
    m = re.match(r"^(\s*)(.*?)(\s*)$", text, re.S)
    lead, core, trail = m.group(1), m.group(2), m.group(3)
    out = {"s": start, "e": end, "lead": lead, "core": core, "trail": trail, "value": None}
    if re.fullmatch(r"-?(?:0x[0-9a-fA-F]+|\d+)", core):
        out.update(form="num", value=int(core, 0))
    elif FIXED_LITERAL.match(text):
        out.update(form="fixed", value=int(FIXED_LITERAL.match(text).group(2)))
    elif KEEP.match(core):
        out.update(form="keep")
    elif CONSTANT.match(core) and re.search(r"[A-Z]", core):
        from .scene_cells import _value
        out.update(form="expr", value=_value(core, numbers))
    else:
        out.update(form="live")
    return out


def _moved_text(a, step):
    """The argument's text moved on by step (in its own units)."""
    if a["form"] in ("num", "fixed"):
        if a["form"] == "fixed":
            m = FIXED_LITERAL.match(a["lead"] + a["core"] + a["trail"])
            return m.group(1) + str(a["value"] + step) + m.group(3)
        return a["lead"] + str(a["value"] + step) + a["trail"]
    return a["lead"] + a["core"] + (f" + {step}" if step >= 0 else f" - {-step}") + a["trail"]


class Finding(dict):
    pass


def find(project, scenes, info, texts=None, every=False):
    """Every position number in the code of this place's rooms' overlays:
    [Finding{file, line, call, kind: "spot"|"copy"|"cell", args: [(start,
    end, value, wrapped, affix)], runs: "mine"|"shared"|"none", named}]."""
    mine_rows = scenes.for_rows(info.gmaps_rows())
    mine = {s["id"] for s in mine_rows}
    overlays = sorted({s["overlay"] for s in mine_rows})
    out = []
    for ovl in overlays:
        try:
            o = scenes.overlay(ovl)
        except FileNotFoundError:
            continue
        sources = [Source(p, (texts or {}).get(p)) for p in _scene_files(project.tbs, o)]
        if not sources:
            continue
        spots, copies, cells = catalog(project.tbs, [s.plain for s in sources])
        from .scene_cells import _numbers
        nkey = ("named numbers", project.tbs, sources_generation(project.tbs))
        numbers = o.memo.get(nkey)
        if numbers is None:
            numbers = o.memo[nkey] = _numbers(project.tbs, o)
        rooms = [s for s in scenes.scenes if s["overlay"] == ovl]
        live_mine = [room_live(project.tbs, o, sources, s["name"]) for s in rooms if s["id"] in mine]
        live_other = [room_live(project.tbs, o, sources, s["name"]) for s in rooms if s["id"] not in mine]
        names = {**{k: ("spot", v) for k, v in spots.items()}, **{k: ("cell", v) for k, v in cells.items()},
                 **{k: ("copy", v) for k, v in copies.items()}}
        if not names:
            continue
        call = re.compile(r"\b(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")(?:Far|Stub)?\s*\(")
        for src in sources:
            for m in call.finditer(src.plain):
                line_start = src.plain.rfind("\n", 0, m.start()) + 1
                if src.plain[line_start:m.start()].lstrip().startswith("#"):
                    continue  # a macro's own definition
                name = src.def_at(m.start())
                if name is None:
                    continue  # a declaration, or code outside any function
                spans = _args(src.plain, m.end() - 1)
                if not spans:
                    continue
                kind, how = names[m.group(1)]
                groups = []
                if kind == "spot":
                    groups = [(i, j, fixed) for i, j, fixed in how]
                elif kind == "cell":
                    groups = [(i, j, False) for i, j in how]
                else:
                    groups = [tuple(how)]
                for g in groups:
                    idx = list(g[:2]) if kind != "copy" else list(g)
                    if max(idx) >= len(spans):
                        continue
                    args = [_arg(src.text[spans[k][0]:spans[k][1]], spans[k][0], spans[k][1], numbers) for k in idx]
                    forms = [a["form"] for a in args]
                    if kind == "spot" and not every:
                        if all(f_ in ("live", "keep") for f_ in forms):
                            continue  # worked out while playing, or left as it is
                        if forms == ["num", "num"] and [a["value"] for a in args] == [0, 0]:
                            continue  # out of the way, not a spot
                    if kind == "copy":
                        args = [args[0], args[1], args[4], args[5]]  # source and destination, not the size
                    runs_mine = any(_runs(lv, src.path, name, m.start()) for lv in live_mine)
                    runs_other = any(_runs(lv, src.path, name, m.start()) for lv in live_other)
                    f = Finding(file=os.path.relpath(src.path, project.root), path=src.path, line=src.line(m.start()),
                                call=m.group(1), kind=kind, fixed=g[2] if kind == "spot" else False,
                                runs="shared" if runs_mine and runs_other else "mine" if runs_mine
                                else "other" if runs_other else "none" if live_other else "mine",
                                args=args)
                    out.append(f)
    return out


def edits_for(findings, spot_shift=None, cell_move=None):
    """(edits {path: [(start, end, new text)]}, problems [Finding + why]).

    spot_shift: (dx, dz) pixels, for spots that run in this place's rooms.
    cell_move: f(x, y) -> (x, y) where a grid cell's contents go, either
    coordinate None when worked out while playing; or None to leave cells."""
    edits, problems = {}, []
    for f in findings:
        if f["runs"] == "other":
            continue
        changes = []  # (arg, step)
        why = None
        if f["kind"] == "spot":
            if not spot_shift or spot_shift == (0, 0):
                continue
            for a, d in zip(f["args"], spot_shift):
                if a["form"] in ("num", "fixed", "expr") and d:
                    step = d << 16 if (f["fixed"] and a["form"] != "fixed") else d
                    changes.append((a, step))
        else:
            if cell_move is None:
                continue
            pairs = [f["args"][i:i + 2] for i in range(0, len(f["args"]), 2)]
            for ax, ay in pairs:
                known = [a["value"] if a["form"] in ("num", "expr") else None for a in (ax, ay)]
                if any(a["form"] == "expr" and a["value"] is None for a in (ax, ay)) or \
                        any(a["form"] in ("fixed", "keep") for a in (ax, ay)):
                    why = "named"
                    break
                nx, ny = cell_move(*known)
                for a, old, new in ((ax, known[0], nx), (ay, known[1], ny)):
                    if old is not None and new != old:
                        changes.append((a, new - old))
        if not changes and why is None:
            continue
        if why is None:
            why = {"shared": "shared", "none": "unreached"}.get(f["runs"])
        if why:
            problems.append(Finding(f, why=why))
            continue
        for a, step in changes:
            edits.setdefault(f["path"], []).append((a["s"], a["e"], _moved_text(a, step)))
    return edits, problems


COMPARED = re.compile(r"(?P<lhs>FIELD_METATILE\w*\s*\((?P<inner>[^()]*(?:\([^()]*\))?[^()]*)\)"
                      r"|\b(?:\w+(?:->|\.))*(?P<name>x|z|column|col|row)(?P<part>\.(?:fixed|integer))?)"
                      r"(?P<op>\s*(?:==|!=|<=|>=|<|>)\s*)(?P<num>toFIXED\s*\(\s*-?\d+\s*\)|-?\d+)\b")
SWITCHED = re.compile(r"\bswitch\s*\(\s*(?:FIELD_METATILE\w*\s*\(|(?:\w+(?:->|\.))*(?:x|z|column|col|row)\b)")


def compared(project, scenes, info, shift, texts=None, sites=None):
    """(edits, problems) for the place's own code testing a position against a
    number (`column == 22`, `actor->x.fixed > toFIXED(300)`), the place's
    cells moving on by shift = (columns, rows): the number moves by as much,
    in the test's units (cells for a column, row or FIELD_METATILE; pixels for
    x and z, 16.16 for .fixed written as a plain number). A switch on a
    position can't be followed: a problem."""
    mine_rows = scenes.for_rows(info.gmaps_rows())
    mine = {s["id"] for s in mine_rows}
    edits, problems = {}, []
    for ovl in sorted({s["overlay"] for s in mine_rows}):
        try:
            o = scenes.overlay(ovl)
        except FileNotFoundError:
            continue
        sources = [Source(p, (texts or {}).get(p)) for p in _scene_files(project.tbs, o)]
        live, other = {}, {}
        for s in scenes.scenes:
            if s["overlay"] != ovl:
                continue
            (live if s["id"] in mine else other).update(room_live(project.tbs, o, sources, s["name"]))
        by_path = {src.path: src for src in sources}
        for (path, name), dead in live.items():
            src = by_path[path]
            start, end = src.defs[name]

            def problem(pos, text, why="computed"):
                problems.append(Finding(file=os.path.relpath(path, project.root), path=path, line=src.line(pos),
                                        call=" ".join(text.split()), kind="compare", why=why, runs="mine", args=[]))
            for m in SWITCHED.finditer(src.plain, start, end):
                if not any(ds <= m.start() < de for ds, de in dead):
                    problem(m.start(), m.group(0))
            for m in COMPARED.finditer(src.plain, start, end):
                if any(ds <= m.start() < de for ds, de in dead):
                    continue
                if sites is not None:
                    sites.append((path, m.start("num"), m.end("num"), m.group("num")))
                    continue
                if abs(int(re.search(r"-?\d+", m.group("num")).group(0))) <= 1:
                    continue  # a sign or an edge test (x > 0), not a spot
                if (path, name) in other and not any(ds <= m.start() < de for ds, de in other[(path, name)]):
                    problem(m.start(), m.group(0), "shared")
                    continue
                if m.group("inner") is not None:
                    axis = "x" if re.search(r"\bx\b|\.x\b|->x\b", m.group("inner")) else \
                        "z" if re.search(r"\bz\b|\.z\b|->z\b", m.group("inner")) else None
                    unit = 1
                else:
                    word = m.group("name").lower()
                    axis = "x" if word in ("x", "column", "col") else "z"
                    unit = 1 if word in ("column", "col", "row") else 16
                    if m.group("part") == ".fixed" and "toFIXED" not in m.group("num"):
                        unit = 16 << 16
                if axis is None:
                    problem(m.start(), m.group(0))
                    continue
                step = (shift[0] if axis == "x" else shift[1]) * unit
                if not step:
                    continue
                num = m.group("num")
                n = re.search(r"-?\d+", num)
                new = num[:n.start()] + str(int(n.group(0)) + step) + num[n.end():]
                edits.setdefault(path, []).append((m.start("num"), m.end("num"), new))
    return edits, problems


def restore_mine(project, scenes, info):
    """Edits putting back, in the place's scene sources that differ from the
    copy's own commit (HEAD), the numbers of the calls and tests that run in
    this place's rooms, as HEAD has them: what a resize or a moved area
    changed, and nothing another place's changes made. Calls are matched in
    order; a source whose calls don't match one for one is left as it is.
    Returns (edits, files left)."""
    import subprocess
    root = project.root
    paths = set()
    for ovl in {s["overlay"] for s in scenes.for_rows(info.gmaps_rows())}:
        try:
            paths.update(_scene_files(project.tbs, scenes.overlay(ovl)))
        except FileNotFoundError:
            continue
    head, changed = {}, set()
    for path in paths:
        got = subprocess.run(["git", "-C", root, "show", "HEAD:" + os.path.relpath(path, root)], capture_output=True)
        if got.returncode:
            continue
        head[path] = got.stdout.decode("utf-8")
        with open(path, encoding="utf-8") as f:
            if f.read() != head[path]:
                changed.add(path)
    if not changed:
        return {}, []

    def sites(texts):
        out = {}
        for f in find(project, scenes, info, texts=texts, every=True):
            if f["path"] in changed and f["runs"] == "mine":
                out.setdefault(f["path"], []).append((f["call"], [(a["s"], a["e"]) for a in f["args"]]))
        found = []
        compared(project, scenes, info, (0, 0), texts=texts, sites=found)
        for path, s_, e_, _ in found:
            if path in changed:
                out.setdefault(path, []).append(("compare", [(s_, e_)]))
        return out
    now, then = sites(None), sites(head)
    edits, left = {}, []
    for path in sorted(changed):
        a, b = now.get(path, []), then.get(path, [])
        if [c for c, _ in a] != [c for c, _ in b]:
            left.append(os.path.relpath(path, root))
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for (_, spans_now), (_, spans_then) in zip(a, b):
            for (s1, e1), (s2, e2) in zip(spans_now, spans_then):
                if text[s1:e1] != head[path][s2:e2]:
                    edits.setdefault(path, []).append((s1, e1, head[path][s2:e2]))
    return edits, left


def apply(edits):
    """Write the changed sources (through the caller's transaction)."""
    for path, changes in edits.items():
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for s, e, new in sorted(set(changes), key=lambda c: -c[0]):
            text = text[:s] + new + text[e:]
        atomic_write(path, text)
