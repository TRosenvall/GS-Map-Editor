"""Overrides for scene tables, and the C that applies them.

overrides.json (in alchemy's games/tbs/src/mod/, owned by gs-mapedit) holds
edited copies of scene overlay tables, keyed "<overlay hex>:<symbol>". mod.c
is generated from it. For each overlay with overrides it has, per table kind,
a wrapper that calls the overlay's original getter (by its address in the
English build) and, when that returns an overridden table (by address),
returns the edited copy instead. All of a scene's own logic for choosing
tables (story flags, scene variants) still runs. The hook
(MOD_SCENE_LOADED in Scene_LoadOverlay, system/main_routine.c) points gOverlayArea's getters at
the wrappers for every scene using that overlay.

Addresses come from out/tbs-en, so mod.c applies to the English edition only;
other editions build with the hook doing nothing.
"""

import hashlib
import json
import os
import re
import struct

from . import layout
from .fsio import atomic_write
from .i18n import tr
from .scenes import KINDS, encode_rows

STEP_TRIGGER = 2



def header_types():
    """The C type each of the editor's kinds of table is returned as."""
    return {
        "entrances": "const struct SceneEntrance *",
        "exits": "const u32 *",
        "placements": "const struct ActorPlacement *",
        "events": "const struct Trigger *",
        "regions": f"const struct {layout.REGION_STRUCT} *",
    }
# The overlay table's member for each of the editor's kinds: layout.ENTRY_FIELDS.


_PARSED = {}  # overrides.json path -> (mtime, parsed)


class DamagedFile(ValueError):
    """A file the editor saves can't be read; the message says what to do."""


class Overrides:
    def __init__(self, root):
        self.dir = os.path.join(root, layout.MOD)
        self.path = os.path.join(self.dir, "overrides.json")
        self.data = {"version": 1, "tables": {}}
        if os.path.exists(self.path):
            # Parsed once per version of the file. The tables' rows are shared:
            # readers copy them (sceneedit.copy_rows) and set() replaces them.
            stamp = os.stat(self.path).st_mtime_ns
            cached = _PARSED.get(self.path)
            if not cached or cached[0] != stamp:
                try:
                    with open(self.path, encoding="utf-8") as f:
                        parsed = json.load(f)
                    tables = parsed.get("tables", {}) if isinstance(parsed, dict) else None
                    if not isinstance(tables, dict) or not all(
                            isinstance(t, dict) and isinstance(t.get("rows"), list) and "kind" in t and "symbol" in t
                            for t in tables.values()):
                        raise ValueError("not an edits file")
                except ValueError as e:
                    raise DamagedFile(tr("The file that holds your people, door and event edits can't be read "
                                         "({file}). Use Undo if a recent save caused "
                                         "this, or restore it from your backup.",
                                         file=f"{layout.MOD}/overrides.json")) from e
                cached = _PARSED[self.path] = (stamp, parsed)
            self.data = {**cached[1], "tables": dict(cached[1].get("tables", {}))}

    @staticmethod
    def key(overlay, symbol):
        return f"{overlay:x}:{symbol}"

    def get(self, overlay, symbol):
        return self.data["tables"].get(self.key(overlay, symbol))

    def set(self, overlay, symbol, kind, rows):
        self.data["tables"][self.key(overlay, symbol)] = {
            "overlay": overlay, "symbol": symbol, "kind": kind, "rows": rows,
        }

    def remove(self, overlay, symbol):
        self.data["tables"].pop(self.key(overlay, symbol), None)

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        atomic_write(self.path, json.dumps(self.data, indent=1, sort_keys=True) + "\n")
        _PARSED.pop(self.path, None)


def validate_rows(kind, rows):
    """Raise ValueError unless the table ends the way the engine expects and
    every value fits, so a bad row can't reach overrides.json and stop every
    later save."""
    try:
        encode_rows(kind, rows)
    except (struct.error, KeyError, TypeError, ValueError) as e:
        raise ValueError(tr("a {kind} row holds a value the game can't store ({error})", kind=kind, error=e)) from None
    if kind == "exits":
        if not any(seg.get("scene") == 0x1FF for seg in rows if "raw" not in seg):
            raise ValueError(tr("exit table must end with the 0x1ff end marker"))
        for seg in rows:
            for ex in seg.get("exits", []):
                if not (1 <= ex["kind"] <= 0xFF and 0 <= ex["entrance"] <= 0xFF and 0 <= ex["scene"] <= 0x1FE):
                    raise ValueError(tr("bad exit {exit}", exit=ex))
        return
    end = {"entrances": ("entrance", -1), "placements": ("sprite", -1),
           "events": ("control", 0xFFFFFFFF), "regions": ("minX", -1)}.get(kind)
    if end and not any(int(r[end[0]]) == end[1] for r in rows):
        raise ValueError(tr("{kind} table must keep its end row ({field} = {value})",
                            kind=kind, field=end[0], value=end[1]))


# The hook, as ensure_hook adds it to a plain alchemy checkout. Off (no GSMOD)
# it compiles to nothing, so the game still builds byte-identical.
HOOK_H = """/* gs-mapedit's single hook into the engine.
   Without GSMOD the hook compiles to nothing, so the build still matches. */
#ifndef GSMOD_HOOK_H
#define GSMOD_HOOK_H
#include "mod_config.h"
#ifdef GSMOD
struct ENTRY_STRUCT;
void Mod_SceneLoaded(int scene, struct ENTRY_STRUCT *entries);
#define MOD_SCENE_LOADED(scene, entries) Mod_SceneLoaded((scene), (entries))
#else
#define MOD_SCENE_LOADED(scene, entries) ((void)0)
#endif
/* The sprite rows the game reads: its own, or with the mod's new sprites
   after them (GSMOD_SPRITE_ROWS, mod_config.h). */
#if defined(GSMOD) && defined(GSMOD_SPRITE_ROWS)
#define MOD_SPRITE_COUNT(stock) (GSMOD_SPRITE_ROWS)
#else
#define MOD_SPRITE_COUNT(stock) (stock)
#endif
#endif
"""
HOOK_INCLUDE = '#include "../mod/mod_hook.h"\n'


def sprite_rows(root):
    """The sprite rows the mod adds after the game's own (The Lost Age's new
    sprites): (the game's rows, the table's rows), or None when it adds none
    or the game takes new sprites another way."""
    if not layout.SPRITE_HOOK:
        return None
    from .scenes import enum_values
    try:
        with open(os.path.join(root, layout.SPRITE_NAMES), encoding="utf-8", errors="replace") as f:
            ids = enum_values(f.read(), "SpriteId")
        with open(os.path.join(root, layout.SPRITE_TABLE), encoding="utf-8") as f:
            rows = sum(1 for line in f.read().split("\n")[1:] if line.strip())
    except OSError:
        return None
    stock = max(ids.values()) + 1 if ids else 0
    return (stock, rows) if stock and rows > stock else None


def sprite_hook(root):
    """(file, the line as the game has it, the hooked line) when this
    checkout's sprite lookup is one the editor can hook, or hooked already;
    else None."""
    if not layout.SPRITE_HOOK:
        return None
    rel, line, hooked = layout.SPRITE_HOOK
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    return layout.SPRITE_HOOK if (line in text or hooked in text) else None


def ensure_sprite_hook(root):
    """The Lost Age's sprite lookup reads rows only up to its last sprite: hook
    it to read the mod's rows after them (MOD_SPRITE_COUNT, off without
    GSMOD). Does nothing when it is hooked."""
    found = sprite_hook(root)
    if not found:
        raise ValueError(tr("this version of the game source looks sprites up differently; "
                            "the editor needs updating for it"))
    rel, line, hooked = found
    path = os.path.join(root, rel)
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    if hooked in text:
        return
    text = text.replace(line, hooked, 1)
    if HOOK_INCLUDE not in text:
        last = list(re.finditer(r"^#include .*\n", text, re.M))[-1]
        text = text[:last.end()] + HOOK_INCLUDE + text[last.end():]
    atomic_write(path, text)


def hook_without_files(root):
    """True when the game's source has the editor's hook but its mod folder
    lacks the files the hook reads (the folder deleted by hand, say): the
    build then fails until generate() writes them again, the mod off unless
    it has edits."""
    hooked = False
    for rel in (layout.hook_file(root), layout.SPRITE_HOOK and layout.SPRITE_HOOK[0]):
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as f:
                hooked |= HOOK_INCLUDE in f.read()
        except (OSError, TypeError):
            pass
    mod_dir = os.path.join(root, layout.MOD)
    return hooked and not all(os.path.exists(os.path.join(mod_dir, n)) for n in ("mod_hook.h", "mod_config.h"))


def ensure_hook(root):
    """Put the mod's hook into the checkout if it isn't there: without it, the
    scene edits in mod.c are never linked or called. Does nothing when it is."""
    load_line, call = layout.hook(root)

    def hook(text):
        if call in text:
            return text
        if load_line not in text:
            raise ValueError(tr("this version of the game source loads scenes differently; the editor needs updating for it"))
        text = text.replace(load_line, load_line + call, 1)
        last = list(re.finditer(r"^#include .*\n", text, re.M))[-1]
        return text[:last.end()] + HOOK_INCLUDE + text[last.end():]

    objects_path, after, rows = layout.object_list(root)

    def objects(text):
        if rows in text:
            return text
        if after not in text:
            raise ValueError(tr("this version of the game source lists its objects differently; the editor needs updating for it"))
        return text.replace(after, after + rows, 1)

    # Both are worked out before either is written, so a source this editor
    # can't hook is reported with nothing changed.
    changes = {}
    for rel, change in ((layout.hook_file(root), hook), (objects_path, objects)):
        path = os.path.join(root, rel)
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        new = change(text)
        if new != text:
            changes[path] = new
    for path, new in changes.items():
        atomic_write(path, new)
    mod_dir = os.path.join(root, layout.MOD)
    os.makedirs(mod_dir, exist_ok=True)
    # The editor's own header, written as this version spells the entry table
    # (an update can change that: SCENE_ENTRY_POINTS since alchemy d9f01a96fb).
    path = os.path.join(mod_dir, "mod_hook.h")
    want = engine_spelling(root, HOOK_H.replace("ENTRY_STRUCT", layout.ENTRY_STRUCT))
    have = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    if have != want:
        atomic_write(path, want)


def fingerprint(overlay, symbol):
    """What identifies a scene table across game-source versions: where it is
    and what the unmodified game holds there. Names change; these say whether
    an edit made to the old table still applies to the one found now.

    "named" is the same contents with every word that points into the
    overlay (a script, an actor's routine) written as the symbol it points
    into, and "refs" those words: {address: "symbol+offset"}. When the scene
    code changes (a place resized moves numbers in it), the code after it
    moves and the table's words with it, but "named" stays: the edit still
    applies once its own pointers follow (reconcile)."""
    data = overlay.table_bytes(symbol)
    refs = _refs(overlay, data)
    named = b"".join(refs.get(w, str(w)).encode() + b"," for w in _words(data))
    return {"addr": overlay.tables[symbol]["addr"],
            "stock": hashlib.sha1(data).hexdigest()[:16],
            "named": hashlib.sha1(named).hexdigest()[:16],
            "refs": {str(a): n for a, n in refs.items()}}


def _words(data):
    return struct.unpack(f"<{len(data) // 4}I", data[:len(data) // 4 * 4])


def _symbol_starts(overlay):
    """Sorted [(address, name)] of the overlay's symbols, kept on it."""
    got = overlay.memo.get("symbol starts")
    if got is None:
        seen = {}
        for name, (a, size, typ) in overlay.symbols.items():
            if typ in ("FUNC", "OBJECT") and not name.startswith("$"):
                seen.setdefault(a & ~1, name)
        got = overlay.memo["symbol starts"] = sorted(seen.items())
    return got


def _name_of(overlay, addr):
    """"symbol+offset" an overlay address points into, or None."""
    from .scenes import OVERLAY_BASE
    if not OVERLAY_BASE <= addr < OVERLAY_BASE + len(overlay.image):
        return None
    starts = _symbol_starts(overlay)
    lo, hi = 0, len(starts)
    while lo < hi:
        mid = (lo + hi) // 2
        if starts[mid][0] <= addr:
            lo = mid + 1
        else:
            hi = mid
    if not lo:
        return None
    a, name = starts[lo - 1]
    return f"{name}+{addr - a}"


def _address_of(overlay, named):
    name, _, off = named.rpartition("+")
    sym = overlay.symbols.get(name)
    if sym is None:
        return None
    return (sym[0] & ~1) + int(off)


def _refs(overlay, data):
    out = {}
    for w in _words(data):
        n = _name_of(overlay, w)
        if n:
            out[w] = n
    return out


def _follow(value, moved):
    """The rows with each old pointer replaced by where its symbol is now."""
    if isinstance(value, dict):
        return {k: _follow(v, moved) for k, v in value.items()}
    if isinstance(value, list):
        return [_follow(v, moved) for v in value]
    if isinstance(value, int) and not isinstance(value, bool):
        if value in moved:
            return moved[value]
        if value < 0 and (value & 0xFFFFFFFF) in moved:  # a signed field holding a pointer
            new = moved[value & 0xFFFFFFFF]
            return new - (1 << 32) if new >= 1 << 31 else new
    return value


def reconcile(overrides, scenes):
    """Match saved edits to the tables of the game as built now. A table renamed
    upstream follows its fingerprint; an edit whose table is gone, or whose
    original contents changed, is stale: it stays saved but isn't built into the
    game, since its rows hold script addresses from the old source. Returns
    the stale entries; changes `overrides` in memory only."""
    stale = []
    for key, t in list(overrides.data["tables"].items()):
        try:
            o = scenes.overlay(t["overlay"])
        except FileNotFoundError:
            stale.append(t)
            continue
        symbol, known = t["symbol"], t.get("fingerprint")
        if symbol not in o.tables and known:
            symbol = next((n for n, x in o.tables.items() if x["editable"] and x["kind"] == t["kind"]
                           and fingerprint(o, n)["stock"] == known["stock"] and x["addr"] == known["addr"]), None)
            if symbol:
                del overrides.data["tables"][key]
                t = dict(t, symbol=symbol)
                overrides.data["tables"][overrides.key(t["overlay"], symbol)] = t
                overrides.renamed = True
        if symbol not in o.tables or not o.tables[symbol]["editable"]:
            stale.append(t)
            continue
        now = fingerprint(o, symbol)
        if known and known["stock"] != now["stock"]:
            if known.get("named") and known["named"] == now["named"]:
                # The same table; the scene code before what it points to moved.
                moved = {}
                for a, n in known.get("refs", {}).items():
                    new = _address_of(o, n)
                    if new is not None and new != int(a):
                        moved[int(a)] = new | (int(a) & 1)
                t["rows"] = _follow(t["rows"], moved)
                t["fingerprint"] = now
                overrides.renamed = True
            else:
                stale.append(t)
    return stale


def name_pointers(overrides, scenes):
    """Give every edit noted before fingerprints named their pointers a named
    one, while the build still matches its table: done before the editor
    changes scene code, so the edits follow it (reconcile). True if any."""
    named = False
    for t in overrides.data["tables"].values():
        known = t.get("fingerprint")
        if not known or "named" in known:
            continue
        try:
            o = scenes.overlay(t["overlay"])
        except FileNotFoundError:
            continue
        if t["symbol"] in o.tables:
            now = fingerprint(o, t["symbol"])
            if now["stock"] == known["stock"]:
                t["fingerprint"] = now
                named = True
    return named


# Play's "start at the place you're editing". The word below stays at its "none"
# value in every build: Play writes the place into a throwaway copy of the ROM
# (gsmap/playtest.py), and Export turns this code off altogether. When the Title
# scene loads in such a copy, its setup is swapped for one that starts a fresh game
# and leaves for that place by the game's own route, as the file screen does.
PLAYTEST_SYMBOL = "gModPlaytestTarget"
PLAYTEST_C = [
    "#define PLAYTEST_NONE 0xffffffff",
    f"volatile const u32 {PLAYTEST_SYMBOL} = PLAYTEST_NONE; /* scene | entrance << 16 */",
    "",
    "static s32 Mod_PlaytestStart(void) {",
    f"  u32 target = {PLAYTEST_SYMBOL};",
    "  MainRoutineWork_InitializeDefaults();",
    "  WindowColor_Apply(gMainRoutineWork.WINDOW_HUE, gMainRoutineWork.WINDOW_BRIGHTNESS);",
    "  gMainRoutineWork.next = target & 0xffff;",
    "  gMainRoutineWork.entrance = target >> 16;",
    "  gFieldWork->exit = EXIT_KEEP_DESTINATION;",
    "  return 0;",
    "}",
    "",
]


def is_step_message(row):
    """A step trigger that shows a message rather than running a scene script."""
    return row["control"] & 0xF == STEP_TRIGGER and row["control"] != 0xFFFFFFFF and 0 < row["value"] < 0x10000


def step_message_functions(messages):
    """C for step messages. The game re-raises a step trigger on every frame the
    leader stands on the cell, and every step trigger of its own runs a script
    that deals with that; a bare message would show again the moment it closed,
    and the player could never walk off. So each runs through one function that
    stays quiet until the trigger has gone unraised for half a second. It keeps
    its frame count in gMainRoutineWork.unused, which no game code reads, because
    the mod's object is placed with no RAM of its own."""
    if not messages:
        return []
    lines = [
        "static void Mod_StepMessage(s32 message) {",
        "  u32 *lastSeen = (u32 *)gMainRoutineWork.unused;",
        "  u32 now = gVBlankCount;",
        "  u32 last = *lastSeen;",
        "  *lastSeen = now;",
        "  if (now - last < 30)",
        "    return;",
        "  Event_Start();",
        "  Event_SetMessageId(message);",
        "  Event_ShowMessageAndWait(-1, 0);",
        "  Event_End();",
        "  *lastSeen = gVBlankCount;",
        "}",
        "",
    ]
    for m in messages:
        lines.append(f"static void Mod_Step_{m}(s32 cell) {{ (void)cell; Mod_StepMessage({m}); }}")
    return lines + [""]


def window_colour_fields(root):
    """The window colour settings' fields in the main routine's state: two
    named ones since alchemy 35909133bc, an array of two before."""
    if layout.sgl(root):  # named fields in both games since d9f01a96fb
        return "windowHue", "windowBrightness"
    for rel in ("include/system/main_routine_state.h", "include/system/main_routine_work.h",
                "include/main_routine_work.h"):
        path = os.path.join(root, layout.GAME_DIR, rel)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                if re.search(r"\bwindowHue\s*;", f.read()):
                    return "windowHue", "windowBrightness"
    return "windowColor[0]", "windowColor[1]"


# The rest of what mod.c names, in SGL's names (alchemy d9f01a96fb and later).
SGL_SPELLING = (
    (r"\bstruct SceneEntryPoints\b", "struct SCENE_ENTRY_POINTS"),
    (r"\bstruct SceneEntries\b", "struct SCENE_ENTRY_TABLE"),
    (r"\bstruct SceneEntrance\b", "struct SCENE_ENTRANCE"),
    (r"\bstruct ActorPlacement\b", "struct ACTOR_PLACE"),
    (r"\bstruct Trigger\b", "struct CUE"),
    (r"\bstruct SceneExitRegion\b", "struct SCENE_EXIT_REGION"),
    (r"\bstruct SceneRegion\b", "struct SCENE_REGION"),
    (r"entries->triggers\b", "entries->cues"),
    (r"\bSceneId_Title\b", "SceneIdTitle"),
    (r"\bWindowColor_Apply\b", "mnWindowColorApply"),
    (r"\bgVBlankCount\b", "FrameCount"),
    (r"\bEvent_Start\b", "fdScriptStart"),
    (r"\bEvent_SetMessageId\b", "fdScriptSetMessageId"),
    (r"\bEvent_ShowMessageAndWait\b", "fdScriptShowMessageAndWait"),
    (r"\bEvent_End\b", "fdScriptEnd"),
)


def engine_spelling(root, text):
    """The C above names the engine's state as alchemy did up to 0240eeebad
    (gMainRoutineWork, gFieldWork); spell it as this checkout does."""
    names = layout.engine_names(root)
    for old, key in (("MainRoutineWork_InitializeDefaults", "INIT"), ("gMainRoutineWork", "MAIN"), ("gFieldWork", "FIELD")):
        text = re.sub(rf"\b{old}\b", names[key], text)
    if layout.sgl(root):
        for old, new in SGL_SPELLING:
            text = re.sub(old, new, text)
    return text


def generate(root, scenes, overrides):
    """Write mod.c and mod_config.h (and the hook, if the checkout hasn't got
    it yet). Returns a summary dict."""
    ensure_hook(root)
    added_sprites = sprite_rows(root)
    if added_sprites:
        ensure_sprite_hook(root)
    stale = reconcile(overrides, scenes)
    tables = [t for t in overrides.data["tables"].values() if not any(t is x for x in stale)]
    # Note each table's fingerprint the first time it's seen.
    noted = getattr(overrides, "renamed", False)
    for t in tables:
        if "fingerprint" not in t:
            t["fingerprint"] = fingerprint(scenes.overlay(t["overlay"]), t["symbol"])
            noted = True
    if noted:
        overrides.save()
    by_overlay = {}
    for t in tables:
        by_overlay.setdefault(t["overlay"], []).append(t)

    lines = [
        "/* Generated by gs-mapedit from overrides.json. Do not edit by hand. */",
        '#include "mod_config.h"',
        "#ifdef GSMOD",
        *[f'#include "{name}"' for name in layout.mod_includes(root)],
        "",
        "typedef const void *(*ModGetter)(void);",
        "",
    ]
    step_messages = sorted({r["value"] for t in tables if t["kind"] == "events" for r in t["rows"] if is_step_message(r)})
    cases = []
    if by_overlay:
        lines.append(f"#ifdef {layout.EDITION_DEFINE}")
        lines += step_message_functions(step_messages)
    for ovl, ts in sorted(by_overlay.items()):
        o = scenes.overlay(ovl)
        for t in ts:
            data = encode_rows(t["kind"], t["rows"])
            words = [f"0x{w:08x}" for w in struct.unpack(f"<{len(data) // 4}I", data)]
            if t["kind"] == "events":
                for i, r in enumerate(t["rows"]):
                    if is_step_message(r):
                        words[i * 3 + 2] = f"(u32)Mod_Step_{r['value']}"
            lines.append(f"/* {t['symbol']} (overlay {ovl:#x}), {len(data)} bytes */")
            lines.append(f"static const u32 Mod_{ovl:x}_{t['symbol']}[] = {{")
            for i in range(0, len(words), 6):
                lines.append("  " + ", ".join(words[i:i + 6]) + ",")
            lines.append("};")
            lines.append("")
        assigns = []
        for kind in KINDS:
            kts = [t for t in ts if t["kind"] == kind]
            if not kts:
                continue
            getter = o.getters[kind]
            fn = f"Mod_{ovl:x}_Get_{kind}"
            lines.append(f"/* wraps {o.getter_name(kind) or hex(getter)} */")
            lines.append(f"static {header_types()[kind]}{fn}(void) {{")
            lines.append(f"  const void *t = ((ModGetter)0x{getter:08x})();")
            for t in kts:
                addr = o.tables[t["symbol"]]["addr"]
                lines.append(f"  if (t == (const void *)0x{addr:08x}) /* {t['symbol']} */")
                lines.append(f"    return ({header_types()[kind]})Mod_{ovl:x}_{t['symbol']};")
            lines.append(f"  return ({header_types()[kind]})t;")
            lines.append("}")
            lines.append("")
            assigns.append(f"    entries->{layout.ENTRY_FIELDS[kind]} = {fn};")
        ids = [s["id"] for s in scenes.scenes if s["overlay"] == ovl]
        cases.append((ovl, ids, assigns))

    playable = bool(overrides.data.get("playable"))
    from .cycles import c_code  # moving colours (gsmap/cycles.py)
    cycle_lines, cycle_cases = c_code(root, scenes, overrides)
    if cycle_cases and not by_overlay:
        lines.append(f"#ifdef {layout.EDITION_DEFINE}")
    lines += cycle_lines
    if playable:
        if not by_overlay and not cycle_cases:
            lines.append(f"#ifdef {layout.EDITION_DEFINE}")
        hue, brightness = window_colour_fields(root)
        lines += [line.replace("WINDOW_HUE", hue).replace("WINDOW_BRIGHTNESS", brightness) for line in PLAYTEST_C]
    lines.append(f"void Mod_SceneLoaded(int scene, struct {layout.ENTRY_STRUCT} *entries) {{")
    if cycle_cases:  # before Play's start, which takes the title's over
        lines.append("  switch (scene) {")
        for sid, fn in cycle_cases:
            lines += [f"  case {sid}:", f"    entries->initialize = {fn};", "    break;"]
        lines.append("  }")
    if playable:
        lines.append("  if (scene == (s32)&SceneId_Title && gModPlaytestTarget != PLAYTEST_NONE &&")
        lines.append(f"      gMainRoutineWork.entrance == {layout.TITLE_POWER_ON}) /* as at power-on */")
        lines.append("    entries->initialize = Mod_PlaytestStart;")
    if cases:
        lines.append("  switch (scene) {")
        for ovl, ids, assigns in cases:
            for i in ids:
                lines.append(f"  case {i}:")
            lines.append(f"    /* overlay {ovl:#x} */")
            lines += assigns
            lines.append("    break;")
        lines.append("  }")
    lines.append("  (void)scene;")
    lines.append("  (void)entries;")
    lines.append("}")
    if by_overlay or playable or cycle_cases:
        lines.append(f"#endif /* {layout.EDITION_DEFINE} */")
    lines.append("#endif /* GSMOD */")
    text = "\n".join(lines) + "\n"
    if by_overlay or playable or cycle_cases:
        # Mod_SceneLoaded must exist in every edition; the EN-only block above
        # holds it, so give the other editions an empty one.
        text = text.replace(
            f"#endif /* {layout.EDITION_DEFINE} */\n",
            f"#else\nvoid Mod_SceneLoaded(int scene, struct {layout.ENTRY_STRUCT} *entries) {{\n"
            f"  (void)scene;\n  (void)entries;\n}}\n#endif /* {layout.EDITION_DEFINE} */\n",
        )
    text = engine_spelling(root, text)
    mod_dir = overrides.dir
    atomic_write(os.path.join(mod_dir, "mod.c"), text)
    enabled = bool(tables) or playable or bool(added_sprites) or bool(cycle_cases)
    atomic_write(os.path.join(mod_dir, "mod_config.h"),
                 "/* Generated by gs-mapedit. Defining GSMOD builds the editor's overrides into\n"
                 "   the ROM; leave it undefined for the build that matches the original. */\n"
                 "#ifndef GSMOD_CONFIG_H\n#define GSMOD_CONFIG_H\n"
                 + ("#define GSMOD 1\n" if enabled else "/* #define GSMOD 1 */\n")
                 + (f"#define GSMOD_SPRITE_ROWS {added_sprites[1]} /* the game's {added_sprites[0]} and the mod's new ones */\n"
                    if added_sprites else "")
                 + "#endif\n")
    return {"tables": len(tables), "overlays": len(by_overlay), "enabled": enabled,
            "stale": [t["symbol"] for t in stale], "cycles": len(cycle_cases)}
