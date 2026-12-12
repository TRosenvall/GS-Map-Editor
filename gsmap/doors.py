"""Doors as one action: see where a door leads, send it somewhere else, make
a new one, remove one.

A door is a chain (docs/research/local-connections.md §1-2):

    collision code at the cell -> EVENT_EXIT event {0x1, code, -1, kind}
    -> the scene's exit segment: kind -> (scene, entrance)
    -> the target scene's entrance row (where the party arrives)

The exit segment is chosen by the scene being left, so the same code can lead
to different places in different scenes sharing a map. Kind 255 in a segment
matches every kind. A scene may have several event and exit tables (story
stages); a door is changed in all of them, so it leads to the same place
throughout the game. Rows go into editor overrides; scene .c files are never
touched.

Cells are in the 128x128 grid of layer 0's window, which is where the game's
doors are painted.
"""

import glob
import os
import re
import threading
import time

from . import layout
from .i18n import tr
from .modgen import Overrides, generate
from .sceneedit import EVENTS_END, EXITS_END, SceneEditor

EVENT_EXIT, EVENT_TOUCH = 0x1, 0x2
ANY_KIND = 0xFF
# The cell codes a new door or event spot may take, and the ones events answer:
# layout.FREE_CODES and layout.EVENT_CODES, per game.


_FILE_CACHE = {}  # scene .c path -> (mtime, defined table symbols, {function: kinds}, docs, text)
_SOURCES = {}  # game source root -> its scene sources
# Which scene sources define which tables is asked thousands of times by one
# whole-game check, and asking the disk each time (a stat per source file, a
# hundred files) was most of its time. The sources are looked at again when
# FRESH seconds have passed since they last were; the editor never writes them.
FRESH = 2.0
_CHECKED = {}  # game source root -> time.monotonic() of the last look
_GENERATION = {}  # game source root -> count of changes seen to its scene sources
_LOCK = threading.Lock()
_EXIT_NAMES = {}  # scene_exits.h path -> {exit name: kind}
# A script door that leaves by the kind of the square stepped on (the game's
# step cue: the cell's code), as most towns' house doors in The Lost Age do:
# slImportScriptSetExitRequest(state->stepCue), or through a local set from it.
STEP_CUE = -1
_REQUEST = "(?:" + "|".join(layout.EXIT_REQUESTS) + ")"  # a regex: either name
_WINDOWS = {}  # (left, top, width, height) in grid cells -> its cells, as DoorEditor._window gives them


def _named_numbers(text):
    """{NAME: value} of the enum constants and #defines in C text that spell out
    a number, counting on from the last one as C does for those that don't."""
    out = {}
    for block in re.findall(r"enum\s*\w*\s*\{(.*?)\}", text, re.S):
        value = -1
        block = re.sub(r"/\*.*?\*/|//[^\n]*", "", block, flags=re.S)
        for item in block.split(","):
            m = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*(?:=\s*(\w+)\s*)?", item)
            if not m:
                value = None
                continue
            if m.group(2):
                value = int(m.group(2), 0) if re.fullmatch(r"\d+|0x[0-9a-fA-F]+", m.group(2)) else out.get(m.group(2))
            elif value is not None:
                value += 1
            if value is not None:
                out[m.group(1)] = value
    for name, value in re.findall(r"^#define\s+(\w+)\s+(\d+|0x[0-9a-fA-F]+)\s*$", text, re.M):
        out[name] = int(value, 0)
    return out


def _exit_names(path):
    """The exit kinds scene_exits.h names, for a scene source at `path`."""
    header = os.path.join(path.split(f"/{layout.SRC}/")[0], layout.EXIT_NAMES)
    if header not in _EXIT_NAMES:
        _EXIT_NAMES[header] = _named_numbers(open(header, encoding="utf-8").read()) if os.path.exists(header) else {}
    return _EXIT_NAMES[header]


def _scan(path):
    mtime = os.path.getmtime(path)
    hit = _FILE_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit
    text = open(path, encoding="utf-8").read()
    tables = set(re.findall(r"\b((?:g[A-Z]|[A-Z][a-z0-9])\w*)\s*\[[^\]]*\]\s*=", text))  # gVale_Triggers, ValeCues
    # Exit helpers: functions passing their one argument on as the exit kind
    # (Vale_RequestBackdropExit(no) ... Import_EventSetExitRequest(no)), in this
    # file or a scene header it includes (scene/shared/vale.h).
    helper_text = text
    for inc in re.findall(r'^#include "([^"]+)"', text, re.M):
        hp = os.path.join(os.path.dirname(path), inc)
        if os.path.exists(hp):
            helper_text += "\n" + open(hp, encoding="utf-8").read()
    helpers = {*layout.EXIT_REQUESTS, *layout.EXIT_REQUEST_HELPERS}  # and the game's own inline ones (event_inline.h)
    for m in re.finditer(r"^(?:static\s+)?\w[\w\s\*]*?\b(\w+)\s*\(\s*(?:s32|Sint32)\s+(\w+)\s*\)\s*\{(.*?)^\}",
                         helper_text, re.S | re.M):
        if re.search(rf"{_REQUEST}\(\s*{m.group(2)}\s*\)", m.group(3)):
            helpers.add(m.group(1))
    call = re.compile(r"\b(" + "|".join(sorted(helpers)) + r")\(\s*(\w+)\s*\)")
    cue_call = re.compile(r"\b(?:" + "|".join(sorted(helpers)) + r")\(\s*(\*?\s*\w+(?:\s*->\s*\w+)?)\s*\)")

    def step_cue(body, asks=None):
        """Whether the function asks for the kind of the square stepped on (in
        `asks`, the part of its body to look in, if not all of it)."""
        for arg in cue_call.findall(body if asks is None else asks):
            a = re.sub(r"\s", "", arg)
            if a.endswith("->stepCue"):
                return True
            v = a.lstrip("*")
            if "->" not in v and re.search(rf"\b{v}\s*=\s*&?[^;=]*->\s*stepCue\s*;", body):  # state->stepCue, or a cast's
                return True
        return False
    numbers = {**_exit_names(path), **_named_numbers(helper_text)}

    def kind_of(word):
        return int(word, 0) if re.fullmatch(r"\d+|0x[0-9a-fA-F]+", word) else numbers.get(word)

    scene_names = _scene_id_names(path)
    funcs, docs, by_scene, calls, always = {}, {}, {}, {}, {}
    # A script's comment is the // lines right above it (/// before alchemy d9f01a96fb).
    for m in re.finditer(r"((?:^//[^\n]*\n)*)^(?:static\s+)?\w[\w\s\*]*?\b(\w+)\s*\(([^;{)]*)\)\s*\{(.*?)^\}",
                         text, re.S | re.M):
        name, body = m.group(2), m.group(4)
        if m.group(1):
            docs[name] = " ".join(re.sub(r"^///?", "", l).strip() for l in m.group(1).splitlines()).strip()
        if name in helpers:
            continue
        # Each request is one source of kinds: {scene name, or None for any other scene: kinds}.
        # Those asked for outside any test (if, loop, switch) are the ones it always asks for.
        top = [s for s, conds in _statements(body) if not conds]
        said = "\n".join(top)
        sources, always[name] = [], []
        for _, k in call.findall(body):
            if kind_of(k) is not None:
                src = {None: {kind_of(k)}}
            else:  # a local the script sets: exit = MIKASALLA_NORTH_CHAMBER_HOLE
                src = _local_exit(body, m.group(3), k, kind_of, scene_names)
                if not src:
                    continue
            sources.append(src)
            if re.search(rf"\b(?:{'|'.join(sorted(helpers))})\(\s*{k}\s*\)", said):
                always[name].append(src)
        if step_cue(body):
            sources.append({None: {STEP_CUE}})
            if step_cue(body, said):
                always[name].append({None: {STEP_CUE}})
        if sources:
            by_scene[name] = sources
        # A script that always ends in another of the file's that always leaves is a door
        # too, as each way onto Mikasalla's ladder ends in scMikasallaClimbDownLadder();
        # one that leaves only sometimes (a seal opening the last of four) doesn't make
        # a pushed statue a door, nor does one called under a test (a yes to a question).
        calls[name] = {c.group(1) for s in top for c in [re.fullmatch(r"\s*(\w+)\(\s*\)\s*;\s*", s)] if c} - {name}
    changed = True
    while changed:
        changed = False
        for name, callees in calls.items():
            for c in sorted(callees & always.keys()):
                for src in always[c]:
                    if src not in always[name]:
                        always[name].append(src)
                        by_scene.setdefault(name, []).append(src)
                        changed = True
    scene_kinds = {}  # function -> {scene name, or None for the rest: kinds}, where the scene decides
    for name, sources in by_scene.items():
        funcs[name] = {k for src in sources for ks in src.values() for k in ks}
        keys = {key for src in sources for key in src} - {None}
        if keys:
            scene_kinds[name] = {key: {k for src in sources for k in src.get(key, src.get(None, ()))}
                                 for key in keys | {None}}
    _FILE_CACHE[path] = (mtime, tables, funcs, docs, text, scene_kinds)
    return _FILE_CACHE[path]


_SCENE_ID_NAMES = {}  # scene_ids.h path -> {"SCENE_MIKASALLA": "Mikasalla"}
_SCENE_IS = re.compile(r"\s*MainRoutineStateWork\s*\.\s*next\s*==\s*(SCENE_\w+)\s*")


def _scene_id_names(path):
    """{SCENE_ name: scene name} from scene_ids.h, for a scene source at `path`:
    #define SCENE_MIKASALLA ((Sint32)&SceneIdMikasalla)."""
    header = os.path.join(path.split(f"/{layout.SRC}/")[0], os.path.dirname(layout.EXIT_NAMES), "scene_ids.h")
    if header not in _SCENE_ID_NAMES:
        text = open(header, encoding="utf-8").read() if os.path.exists(header) else ""
        _SCENE_ID_NAMES[header] = dict(re.findall(r"^#define\s+(SCENE_\w+)\s+\(\(\w+\)\s*&SceneId(\w+)\)", text, re.M))
    return _SCENE_ID_NAMES[header]


def _statements(body):
    """[(statement, [the tests round it])] of a C function body, each test
    ("if", its condition), ("else", the condition of the if it follows) or
    ("other", ...) for a loop or switch. Just enough C for scene scripts."""
    body = re.sub(r"/\*.*?\*/|//[^\n]*", " ", body, flags=re.S)
    out, n = [], len(body)

    def skip(i):
        while i < n and body[i].isspace():
            i += 1
        return i

    def parens(i):  # body[i] == "(": (what's inside, the index past it)
        depth = 0
        for j in range(i, n):
            depth += {"(": 1, ")": -1}.get(body[j], 0)
            if depth == 0:
                return body[i + 1:j], j + 1
        return body[i + 1:], n

    def statement(i, conds):
        i = skip(i)
        if i >= n:
            return n
        if body[i] == "}":  # one too many: step past it
            return i + 1
        if body[i] == "{":
            i = skip(i + 1)
            while i < n and body[i] != "}":
                i = skip(statement(i, conds))
            return i + 1
        kw = re.match(r"(if|for|while|switch|do)\b", body[i:i + 8])
        word = kw.group(1) if kw else None
        if word in ("if", "for", "while", "switch"):
            j = skip(i + len(word))
            if j < n and body[j] == "(":
                test, j = parens(j)
                if word != "if":
                    return statement(j, conds + [("other", test)])
                j = statement(j, conds + [("if", test)])
                k = skip(j)
                if re.match(r"else\b", body[k:k + 5]):
                    j = statement(k + 4, conds + [("else", test)])
                return j
        if word == "do":
            j = statement(i + 2, conds + [("other", "")])
            return statement(j, conds)  # the while (...); after it
        depth, j = 0, i  # a plain statement, to its ";" (an initializer's braces and all)
        while j < n and not (body[j] == ";" and depth == 0):
            depth += {"(": 1, ")": -1, "{": 1, "}": -1}.get(body[j], 0)
            if depth < 0:  # the "}" closing the block: a statement without its ";"
                out.append((body[i:j], conds))
                return j
            j += 1
        out.append((body[i:j + 1], conds))
        return j + 1

    i = 0
    while i < n:
        i = skip(statement(i, []))
    return out


def _local_exit(body, params, var, kind_of, scene_names):
    """{scene name: kinds, None: kinds in any other scene} a function's own
    local `var` holds when the function asks for that exit, as Mikasalla's
    ladder sets it: exit = A, or exit = B when MainRoutineStateWork.next is
    SCENE_... (if/else if/else). None when it is a parameter, is set from
    anything but an exit kind, or is set under any other test (a flag, where
    the party stands): which exit it takes then can't be told."""
    if re.search(rf"\b{var}\b", params):
        return None
    statements = _statements(body)
    if not any(re.fullmatch(rf"(?!return\b)(?:const\s+)?[A-Za-z_]\w*\s+\**\s*{var}\s*(?:=[^=].*)?;", s.strip(), re.S)
               for s, _ in statements):
        return None  # not declared here: a global or a field
    out, saw_scene = {None: set()}, False
    for stmt, conds in statements:
        s = re.sub(r"\s+", " ", stmt).strip()
        if not re.search(rf"\b{var}\b", s):
            continue
        if re.search(rf"&\s*{var}\b|\b{var}\s*(?:\+\+|--|[-+*/%|&^]=|<<=|>>=)|(?:\+\+|--)\s*{var}\b", s):
            return None  # changed some other way
        m = re.fullmatch(rf"(?:(?:const\s+)?[A-Za-z_]\w*\s+\**\s*)?{var}\s*=\s*(\w+)\s*;", s)
        if m is None:
            if re.search(rf"\b{var}\s*=[^=]", s):
                return None  # set from something else
            continue  # read: the request itself, a test
        kind = kind_of(m.group(1))
        if kind is None:
            return None
        scene = None
        for c, test in conds:
            t = _SCENE_IS.fullmatch(test)
            if c == "other" or t is None or t.group(1) not in scene_names:
                return None
            if c == "if":
                if scene is not None:
                    return None
                scene = scene_names[t.group(1)]
        if scene is not None:
            saw_scene = True
            out.setdefault(scene, set()).add(kind)
        elif conds:  # the else of every scene's test
            out[None].add(kind)
        elif saw_scene:
            return None  # set for every scene after one scene's own: keep it simple
        else:
            out[None] = {kind}  # wins over what came before
    return out if any(out.values()) else None


def _source_text(path):
    hit = _FILE_CACHE.get(path)
    if hit is not None and hit[0] == os.path.getmtime(path):
        return hit[4]
    with open(path, encoding="utf-8") as f:
        return f.read()


def script_docs(tbs, overlay):
    """{function address: (name, its comment)} for an overlay's functions."""
    docs = {}
    for path in _scene_files(tbs, overlay):
        docs.update(_FILE_CACHE[path][3])
    return {addr & ~1: (name, docs.get(name, "")) for name, (addr, _, typ) in overlay.symbols.items()
            if typ == "FUNC"}


def _sources(tbs):
    """The scene sources, each scanned as it is now (or within FRESH seconds)."""
    with _LOCK:
        if tbs not in _SOURCES:
            root = tbs[:-len(layout.SRC)]
            _SOURCES[tbs] = [p for folder in layout.SCENE_SOURCES
                             for p in glob.glob(os.path.join(root, folder, "**", "*.c"), recursive=True)]
        now = time.monotonic()
        if now - _CHECKED.get(tbs, -FRESH) >= FRESH:
            changed = False
            for p in _SOURCES[tbs]:
                before = _FILE_CACHE.get(p)
                changed |= _scan(p) is not before
            if changed:
                _GENERATION[tbs] = _GENERATION.get(tbs, 0) + 1
            _CHECKED[tbs] = time.monotonic()
        return _SOURCES[tbs]


def sources_generation(tbs):
    """A number that changes whenever the scene sources do (seen within FRESH
    seconds): what's worked out from them can be kept until it moves."""
    _sources(tbs)
    return _GENERATION.get(tbs, 0)


_OVERLAY_SCRIPTS = {}  # overlay.ld path -> (mtime, {overlay name: [its C sources]})


def _included(path, out):
    """path, then the scene files it includes (shared/scene_entrances_default.c,
    shared/*.h), each once, scanned."""
    if path in out or not os.path.exists(path):
        return
    out.append(path)
    _scan(path)
    for inc in re.findall(r'^#include "([^"]+)"', _FILE_CACHE[path][4], re.M):
        _included(os.path.normpath(os.path.join(os.path.dirname(path), inc)), out)


def overlay_sources(tbs):
    """{overlay name: [C sources]} from the overlays' linker script, where each
    overlay's block names its objects: `#elif defined(OVERLAY_Daila)` then
    `SCENE(daila)`, or its statements written out. None when the game's table
    names say which source an overlay is (layout.OVERLAY_SCRIPT unset)."""
    if not layout.OVERLAY_SCRIPT:
        return None
    root = tbs[:-len(layout.SRC)]
    script = os.path.join(root, layout.OVERLAY_SCRIPT)
    try:
        stamp = os.path.getmtime(script)
    except OSError:
        return {}
    hit = _OVERLAY_SCRIPTS.get(script)
    if hit and hit[0] == stamp:
        return hit[1]
    with open(script, encoding="utf-8") as f:
        text = f.read()
    out = {}
    macros = _ld_macros(text)
    blocks = re.split(r"^#(?:el)?if\s+defined\(OVERLAY_(\w+)\)\s*$", text, flags=re.M)
    for name, body in zip(blocks[1::2], blocks[2::2]):
        # Since alchemy 7d77375c81 a block is OVERLAY_SCENE(madra, ...) with the shared scene
        # modules it links as lists (FIELD_EFFECT_TEXT, TEXT(scene/shared/...)): the script's
        # own macros, expanded, name every object as "*/games/.../src/<part>.o".
        body = _expand_ld(body.split("#endif")[0], macros)
        # SCENE(daila), and since alchemy 3a55647bcc SCENE_BEFORE(loho, ...),
        # SCENE_AFTER, SCENE_SPLIT, DEBUG_ROOM(level) and
        # OVERLAY_SECTIONS(scene/entry, scene/aqua_rock, ...).
        files = [f"{layout.SRC}/scene/{m}.c" for m in re.findall(r"^\s*SCENE(?:_[A-Z_]+)?\((\w+)[,)]", body, re.M)]
        files += [f"{layout.SRC}/debug/{m}.c" for m in re.findall(r"^\s*DEBUG_ROOM\((\w+)\)", body, re.M)]
        files += [f"{layout.SRC}/{m}.c" for m in
                  re.findall(r"^\s*OVERLAY_SECTIONS\(\s*[\w/]+\s*,\s*((?:scene|debug)/\w+)\s*,", body, re.M)]
        files += [m + ".c" for m in re.findall(rf'"?\*/({re.escape(layout.SRC)}/(?:scene|debug)/[\w/]+)\.o\b', body)]
        paths = []
        for rel in dict.fromkeys(f for f in files if not f.endswith("/entry.c")):
            _included(os.path.join(root, rel), paths)
        out[name] = paths
    _OVERLAY_SCRIPTS[script] = (stamp, out)
    return out


def _ld_macros(text):
    """{name: (parameters or None, body)} of a linker script's #defines,
    continuation lines joined."""
    out = {}
    for m in re.finditer(r"^#define\s+(\w+)(\(([^)]*)\))?[ \t]*((?:[^\n]*\\\n)*[^\n]*)", text, re.M):
        params = [p.strip() for p in m.group(3).split(",")] if m.group(2) else None
        out[m.group(1)] = (params, m.group(4).replace("\\\n", " "))
    return out


def _ld_args(text, at):
    """The arguments of a call whose "(" is at text[at], and where it ends."""
    depth, args, start = 0, [], at + 1
    for i in range(at, len(text)):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                args.append(text[start:i])
                return [a.strip() for a in args], i + 1
        elif c == "," and depth == 1:
            args.append(text[start:i])
            start = i + 1
    return None, at


def _expand_ld(text, macros, depth=0):
    """text with the script's macros expanded, as the C preprocessor would
    (enough of it for overlay.ld: whole identifiers, arguments by position)."""
    if depth > 20:
        return text
    out, pos, changed = [], 0, False
    for m in re.finditer(r"\b[A-Za-z_]\w*\b", text):
        if m.start() < pos or m.group(0) not in macros:
            continue
        params, body = macros[m.group(0)]
        end = m.end()
        if params is not None:
            j = end
            while j < len(text) and text[j] in " \t\n":
                j += 1
            if j >= len(text) or text[j] != "(":
                continue
            args, end = _ld_args(text, j)
            if args is None:
                continue
            body = re.sub(r"\b\w+\b", lambda t: args[params.index(t.group(0))]
                          if t.group(0) in params and params.index(t.group(0)) < len(args) else t.group(0), body)
        out.append(text[pos:m.start()])
        out.append(" " + body + " ")
        pos, changed = end, True
    out.append(text[pos:])
    text = "".join(out)
    return _expand_ld(text, macros, depth + 1) if changed else text


def _scene_files(tbs, overlay):
    """The scene sources of an overlay: those its linker script block names
    (The Lost Age), else those defining any of its tables. `overlay` may be
    the tables' names alone."""
    by_overlay = overlay_sources(tbs)
    if by_overlay is not None and hasattr(overlay, "name"):
        _sources(tbs)
        return by_overlay.get(overlay.name, [])
    names = set(getattr(overlay, "tables", overlay))
    return [p for p in _sources(tbs) if _FILE_CACHE[p][1] & names]


def _script_index(path, scene=None):
    """{function: exit kinds} of a source _scene_files just gave; with a scene
    (its name), the kinds a script asks for there, where that depends on the
    scene it runs in (Mikasalla's ladder), else every kind it can ask for."""
    funcs = _FILE_CACHE[path][2]
    if scene is None:
        return funcs
    by_scene = _FILE_CACHE[path][5]
    return {name: by_scene[name].get(scene, by_scene[name][None]) if name in by_scene else kinds
            for name, kinds in funcs.items()}


def script_exit_kinds(tbs, overlay, scene=None):
    """{function address: exit kinds it asks for} for an overlay's scene
    scripts; with a scene's name, those it asks for in that scene."""
    by_name = {}
    for path in _scene_files(tbs, overlay):
        by_name.update(_script_index(path, scene))
    return {addr & ~1: sorted(by_name[name]) for name, (addr, _, typ) in overlay.symbols.items()
            if typ == "FUNC" and name in by_name}


class DoorEditor(SceneEditor):
    # ---- reading -------------------------------------------------------------

    def _window(self, info):
        """Grid cells of layer 0's visible window, as (gx, gz). Shared: don't change it."""
        ox, oz = self.project.layer_origin(info, 0)
        w, h = info.size
        bx, bz = info.bounds[0] // 2, info.bounds[1] // 2
        key = (ox + bx, oz + bz, w, h)
        cells = _WINDOWS.get(key)
        if cells is None:
            cells = _WINDOWS[key] = tuple(((ox + bx + x) % 128, (oz + bz + z) % 128)
                                          for z in range(h) for x in range(w))
        return cells

    def _window_cells(self, info):
        """{collision code: [[gx, gz], ...]} over layer 0's window, in its
        order; kept until the grid changes. Shared: don't change it."""
        ox, oz = self.project.layer_origin(info, 0)
        key = ("window-cells", ox + info.bounds[0] // 2, oz + info.bounds[1] // 2, *info.size)

        def scan(path):
            col = self.project.load_grid(info, "collision").cells
            cells = {}
            for gx, gz in self._window(info):
                cells.setdefault(col[gz][gx], []).append([gx, gz])
            return cells
        return self.project._parsed(info.grid_path(), scan, key=key)

    def _script_kinds(self, overlay, scene=None):
        """{function address: exit kinds it asks for} for the overlay's scene
        scripts, read from the scene's C source: Import_EventSetExitRequest(k).
        With a scene's name, those it asks for in that scene."""
        # Kept with this build of the overlay (a build moves its functions) until
        # the scene sources change.
        key = ("script-kinds", self.project.tbs, sources_generation(self.project.tbs), scene)
        if key in overlay.memo:
            return overlay.memo[key]
        by_name = {}
        for path in _scene_files(self.project.tbs, overlay):
            for name, kinds in _script_index(path, scene).items():
                by_name[name] = kinds
        out = {}
        for name, (addr, _, typ) in overlay.symbols.items():
            if typ == "FUNC" and name in by_name:
                out[addr & ~1] = sorted(by_name[name])
        overlay.memo[key] = out
        return out

    def _exit_kind(self, event_tables, code, scene_id=None):
        """(kind, scripted) of the door with this trigger, or (None, False).
        As Scene_RunStepTriggerOrExit: a touch event runs first (a script door when
        its function asks for exactly one exit kind), else the EVENT_EXIT row.
        scene_id: the scene the door is in, for scripts whose exit depends on it."""
        sc = next((s for s in self.scenes.scenes if s["id"] == scene_id), None) if scene_id is not None else None
        scene = sc["name"] if sc else None
        for touch in (True, False):
            for o, _, rows in event_tables:
                for r in rows:
                    if r["control"] == EVENTS_END:
                        break
                    if r["trigger"] != code:
                        continue
                    if touch and r["control"] & 0xF == EVENT_TOUCH and r["value"]:
                        if r["value"] < 0x10000:
                            return None, False  # shows a message
                        kinds = self._script_kinds(o, scene).get(r["value"] & ~1, [])
                        if kinds == [STEP_CUE]:  # leaves by the square's own code
                            return code, True
                        return (kinds[0], True) if len(kinds) == 1 else (None, False)
                    if not touch and r["control"] & 0xF == EVENT_EXIT:
                        return r["value"], False
        return None, False

    @staticmethod
    def _destination(exit_tables, scene_id, kind):
        """The exit a kind takes, as Scene_TakeExit (system/main_routine.c) finds it:
        the first of that kind (or kind 255) in the scene's exits; when there
        is none, the scene of its first exit at arrival point 0 (marked
        "fallback"); with no exits for the scene, None: the game stays put."""
        first = None
        for _, _, segs in exit_tables:
            for seg in segs:
                if seg.get("scene") != scene_id:
                    continue
                for ex in seg.get("exits", []):
                    if ex["kind"] in (kind, ANY_KIND):
                        return ex
                if first is None and seg.get("exits"):
                    first = seg["exits"][0]
        if first is not None:
            return {"kind": kind, "scene": first["scene"], "entrance": 0, "flag": None, "fallback": True}
        return None

    def scene_map(self, scene_id):
        """The map a scene loads (a MapInfo), or None."""
        sc = next((s for s in self.scenes.scenes if s["id"] == scene_id), None)
        key = self.project.row_to_map().get(sc["layered_row"]) if sc else None
        return self.project.maps.get(key)

    def entrances(self, scene_id):
        """[{entrance, x, z}] arrival points of a scene (pixels), first row per
        number. Where the map keeps arrival points of its own (The Lost Age's
        entrances.tsv), its numbers the scene's C doesn't list come from there,
        as Field_ApplyEntrance finds them; those are marked "map": True."""
        sc = next(s for s in self.scenes.scenes if s["id"] == scene_id)
        o = self.scenes.overlay(sc["overlay"])
        ov = self._read_overrides()
        seen, out = set(), []
        # Only this scene's tables: rooms sharing an overlay reuse the same numbers.
        for _, _, rows in self._tables([o], ov, "entrances", need=False, scene_ids={scene_id}):
            for r in rows:
                if r["entrance"] >= 0 and r["entrance"] not in seen:
                    seen.add(r["entrance"])
                    out.append({"entrance": r["entrance"], "x": r["x"], "z": r["z"]})
        if layout.MAP_ENTRANCES:
            from .map_entrances import read_entrances
            info = self.scene_map(scene_id)
            for e in read_entrances(info) if info else ():
                if e["entrance"] not in seen:
                    seen.add(e["entrance"])
                    out.append({"entrance": e["entrance"], "x": e["x"], "z": e["z"], "map": True})
        return sorted(out, key=lambda e: e["entrance"])

    def c_entrance_numbers(self, scene_id):
        """The arrival numbers the scene's own C tables list (they win over the map's)."""
        sc = next(s for s in self.scenes.scenes if s["id"] == scene_id)
        o = self.scenes.overlay(sc["overlay"])
        return {r["entrance"] for _, _, rows in self._tables([o], self._read_overrides(), "entrances", need=False,
                                                              scene_ids={scene_id}) for r in rows if r["entrance"] >= 0}

    def list(self, info):
        """{scene id: [{code, kind, cells, scene, entrance, label}]} for the
        map's doors (codes with an EVENT_EXIT event), per scene."""
        cells = {v: c for v, c in self._window_cells(info).items() if v in layout.EVENT_CODES}
        ov = self._read_overrides()
        out = {}
        for sc in self.scenes.for_rows(info.gmaps_rows()):
            try:
                o = self.scenes.overlay(sc["overlay"])
                events = self._tables([o], ov, "events", need=False, scene_ids={sc["id"]})
                exits = self._tables([o], ov, "exits", need=False, scene_ids={sc["id"]})
            except (ValueError, FileNotFoundError):
                continue
            doors = []
            for code in sorted(cells):
                kind, scripted = self._exit_kind(events, code, sc["id"])
                if kind is None:
                    continue
                ex = self._destination(exits, sc["id"], kind)
                doors.append({
                    "code": code, "kind": kind, "cells": cells[code], "scripted": scripted,
                    "scene": ex["scene"] if ex else None,
                    "entrance": ex["entrance"] if ex else None,
                    "shared_kind": bool(ex) and ex["kind"] == ANY_KIND,
                    "fallback": bool(ex and ex.get("fallback")),
                    "label": self.names.scene_label(ex["scene"]) if ex else None,
                })
            out[sc["id"]] = doors
        return out

    # ---- writing --------------------------------------------------------------

    def _check_target(self, target_scene, target_entrance):
        if not any(s["id"] == target_scene for s in self.scenes.scenes):
            raise ValueError(tr("no scene {n}", n=target_scene))
        nums = [e["entrance"] for e in self.entrances(target_scene)]
        if nums and target_entrance not in nums:
            raise ValueError(tr("{place} has no arrival point {n}", place=self.names.scene_label(target_scene),
                                n=target_entrance))

    def _set_exit(self, exit_tables, scene_id, kind, target_scene, target_entrance):
        """Point (scene_id, kind) at the target in every exit table, adding the
        exit (before a kind-255 catch-all, which would otherwise win) or the
        scene's segment where missing."""
        new = {"kind": kind, "scene": target_scene, "entrance": target_entrance, "flag": None, "extra": 0}
        for _, _, segs in exit_tables:
            seg = next((s for s in segs if s.get("scene") == scene_id), None)
            if seg is None:
                end = next(i for i, s in enumerate(segs) if s.get("scene") == EXITS_END)
                seg = {"scene": scene_id, "exits": []}
                segs.insert(end, seg)
            ex = next((e for e in seg["exits"] if e["kind"] == kind), None)
            if ex is not None:
                ex["scene"], ex["entrance"] = target_scene, target_entrance
                continue
            wild = next((i for i, e in enumerate(seg["exits"]) if e["kind"] == ANY_KIND), None)
            seg["exits"].insert(len(seg["exits"]) if wild is None else wild, dict(new))

    def _save(self, ov, tables):
        for o, name, rows in tables:
            if rows == o.rows(name):
                ov.remove(o.id, name)  # same as the scene's own table again
            else:
                ov.set(o.id, name, o.tables[name]["kind"], rows)
        ov.save()
        generate(self.project.root, self.scenes, ov)

    def relink(self, info, scene_id, code, target_scene, target_entrance):
        """Send the door with this code (as scene_id sees it) somewhere else."""
        self._overlays(info, scene_id)  # the scene must use this map
        return self.relink_scene(scene_id, code, target_scene, target_entrance)

    def relink_scene(self, scene_id, code, target_scene, target_entrance, by_kind=False):
        """As relink, for any scene (the world map's icons have no local map).
        by_kind: `code` is the exit kind itself (an area's), not a trigger."""
        self._check_target(target_scene, target_entrance)
        sc = next(s for s in self.scenes.scenes if s["id"] == scene_id)
        overlays = [self.scenes.overlay(sc["overlay"])]
        ov = Overrides(self.project.root)
        events = self._tables(overlays, ov, "events", scene_ids={scene_id})
        kind = code if by_kind else self._exit_kind(events, code, scene_id)[0]
        if kind is None:
            raise ValueError(tr("that isn't a door in this scene"))
        exits = self._tables(overlays, ov, "exits", scene_ids={scene_id})
        self._set_exit(exits, scene_id, kind, target_scene, target_entrance)
        self._save(ov, exits)
        return {"code": code, "kind": kind, "label": self.names.scene_label(target_scene)}

    def add(self, info, scene_id, x, z, target_scene, target_entrance):
        """Make the cell (x, z) a door to the target."""
        self._check_target(target_scene, target_entrance)
        p = self.project
        col = p.load_grid(info, "collision").cells
        if not (0 <= x < 128 and 0 <= z < 128):
            raise ValueError(tr("that cell is outside the map"))
        here = col[z][x]
        if here in layout.EVENT_CODES:
            raise ValueError(tr("Something already happens on that square (a door, chest or event). Pick another."))
        overlays = self._overlays(info, scene_id)
        ov = Overrides(p.root)
        events = self._tables(overlays, ov, "events", scene_ids={scene_id})
        exits = self._tables(overlays, ov, "exits", scene_ids={scene_id})
        # A code from layout.FREE_CODES, free in every overlay that can load this map:
        # other scenes on it would otherwise react to the cell.
        every = self._overlays(info)
        taken = self._taken_codes(every, self._tables(every, ov, "events"))
        code = next((c for c in layout.FREE_CODES if c not in taken), None)
        if code is None:
            raise ValueError(tr("This place has no room for more doors."))
        # A kind no exit, exit event or region of the overlay uses; high kinds,
        # since scene scripts ask for low ones by number.
        all_exits = self._tables(overlays, ov, "exits")
        all_events = self._tables(overlays, ov, "events")
        used = {e["kind"] for _, _, segs in all_exits for s in segs for e in s.get("exits", [])}
        used |= {r["value"] for _, _, rs in all_events for r in rs if r["control"] & 0xF == EVENT_EXIT}
        for _, _, rs in self._tables(overlays, ov, "regions", need=False):
            used |= {r["value"] for r in rs if r["minX"] != -1}
        kind = next((k for k in range(0xFE, 0, -1) if k not in used), None)
        if kind is None:
            raise ValueError(tr("This place has no room for more doors."))
        for _, _, rows in events:
            end = next(i for i, r in enumerate(rows) if r["control"] == EVENTS_END)
            rows.insert(end, {"control": EVENT_EXIT, "trigger": code, "condition": -1, "value": kind})
        self._set_exit(exits, scene_id, kind, target_scene, target_entrance)
        p.apply_edits(info, [{"plane": "collision", "x": x, "y": z, "value": code}])
        self._save(ov, events + exits)
        return {"code": code, "kind": kind, "was": here, "label": self.names.scene_label(target_scene)}

    def remove(self, info, scene_id, x, z):
        """Turn every cell of the door at (x, z) back into ground; its event and
        exit go too unless another map sharing the tables still uses the code."""
        p = self.project
        col = p.load_grid(info, "collision").cells
        code = col[z][x]
        overlays = self._overlays(info, scene_id)
        ov = Overrides(p.root)
        events = self._tables(overlays, ov, "events", scene_ids={scene_id})
        kind, scripted = self._exit_kind(events, code, scene_id)
        if kind is None:
            raise ValueError(tr("that isn't a door in this scene"))
        if scripted:
            raise ValueError(tr("This door is part of a story scene: you can change where it leads, but not remove it."))
        cells = [(gx, gz) for gx, gz in self._window(info) if col[gz][gx] == code]
        others = [m for m in self._sharing_maps(overlays) if m is not info and any(
            code in line for line in p.load_grid(m, "collision").cells)]
        if not others:
            exits = self._tables(overlays, ov, "exits", scene_ids={scene_id})
            for _, _, rows in events:
                rows[:] = [r for r in rows if not (r["trigger"] == code and r["control"] & 0xF == EVENT_EXIT)]
            for _, _, segs in exits:
                for seg in segs:
                    if seg.get("scene") == scene_id:
                        seg["exits"] = [e for e in seg["exits"] if e["kind"] != kind]
            self._save(ov, events + exits)
        # The cells stay if another scene on this map, with tables of its own,
        # still reacts to that code.
        every = self._overlays(info)
        reader = Overrides(p.root)
        mine = {(o.id, name) for o, name, _ in events}
        still = any(r["trigger"] == code and r["control"] != EVENTS_END
                    for o, name, rs in self._tables(every, reader, "events", scene_ids=self._map_scene_ids(info))
                    if (o.id, name) not in mine for r in rs)
        if not still:
            p.apply_edits(info, [{"plane": "collision", "x": gx, "y": gz,
                                  "value": self._restored_code(info, col, gx, gz, code)} for gx, gz in cells])
        return {"code": code, "cells": 0 if still else len(cells), "tables_kept": bool(others) or still}
