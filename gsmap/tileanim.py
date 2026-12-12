"""Tile animations: the tiles a place's animations copy over others while it's
shown (water, torches, waterfalls), for the Animations panel.

A place's animation table (contents.tsv's `animation`, built from
tileset_anims.tsv or animation.tsv beside it; other places may name the same
one) has a row a command, under the header

    animation  command  value  count  destination  ticks

The game runs up to 16 animations at once (numbered 0-15). Each one's rows
are its commands, run in order:
- picture: copy `count` tiles from tile `value` to tile `destination`, then
  wait `ticks` (60ths of a second; 0 goes straight on, to the next copy of
  the same frame). Tiles are numbered
  from char block 1's first; a value from 1536 on is sheet D's tile
  value - 1536;
- jump N: carry on from the animation's N-th command;
- stop: end.

The panel shows an animation as frames: the pictures up to one that waits,
that one included, and where it starts over. An animation whose jump goes
into the middle of a frame is kept as its rows and can't be changed here
(none of the games' do), and so is one the panel couldn't write back the same
(an animation whose rows aren't together, a frame that never waits, one the
build would refuse). An animation tileset_anims.paused.tsv names waits for the
story to start it; that's shown and kept, and an animation that's gone (or
that the panel says no longer waits) is taken off that list when saving.

The build (tools/ags-graphics, `script`) refuses an animation number past
15, more than 256 commands in one, a jump past 254 pairs of halfwords from
the animation's start (a picture is 2 pairs: the frame started over from must
start at command 127 or earlier) or to a command not before it, and a picture
value past 0xfcff; these are checked before anything is written. The panel
also wants every frame to wait at least a tick: a frame that doesn't is shown
merged with the next, and an animation that starts over without waiting would
stop the game.

A place without animations (contents.tsv's "none" where the animation block
stands) can be given a table of its own, started afresh or copied from
another place's, and a place drawn with another place's table can be given
its own copy; both are data alone (see "a table of its own" below), written
in one transaction so Undo takes the table, its paused list and the contents
row back together. The map list's first place isn't: the title screen and
the world map load it too.

A preview GIF plays an animation that stops once, holding its last frame
(no loop extension). One that starts over from frame 1 loops whole (as it
looks once going: its second time round, when the tiles its last frame
copied are there). One that
starts over from a later frame can't be said exactly in a GIF (it loops all
of itself or nothing): it's the opening once, then the repeating part
repeated for about PREVIEW_SECONDS, and that whole GIF loops, so the opening
shows again only every so often.
"""

import io
import os
from collections import Counter

from PIL import Image

from . import fsio
from .fsio import atomic_write
from .i18n import tr
from .project import TABLE_EDITION

COLUMNS = ["animation", "command", "value", "count", "destination", "ticks"]
ANIMATIONS = 16  # numbered 0-15
COMMANDS = 256  # an animation's most
SHEET_D = 1536  # a value from here on is sheet D's tile value - SHEET_D
TILES = 1536  # char blocks 1-3, the destinations
TICKS_A_SECOND = 60
JUMP_REACH = 127  # a jump reaches at most 254 pairs of halfwords: command 127, a picture being 2
PREVIEW_BLOCKS = 24  # blocks shown moving in an animation's preview
PREVIEW_SECONDS = 20  # how long a preview's repeating part runs before its opening shows again
PREVIEW_PICTURES = 240  # at most this many pictures in one preview
_LOW_NIBBLE = bytes(b & 15 for b in range(256))  # a sheet's pixel to its colour in the row


def _int(v):
    v = (v or "").strip()
    return int(v) if v.isdigit() else None


def _isint(v):
    """An int from JSON, not a boolean (True is an int to Python)."""
    return isinstance(v, int) and not isinstance(v, bool)


class TileAnimations:
    """One place's tile animations. `project` is the place editor's Project."""

    def __init__(self, project):
        self.project = project

    # -- where ---------------------------------------------------------------------

    def path(self, info):
        """The place's animation table, or None (a place without animations,
        or one kept in an older form)."""
        p = info.sources.get("ANIMATION")
        return p if p and p.endswith(".tsv") and os.path.exists(p) else None

    def shared(self, info):
        """Other places drawn with the same animation table."""
        mine = self.path(info)
        return sorted(m.number for m in self.project.maps.values()
                      if m.number != info.number and mine and m.sources.get("ANIMATION") == mine)

    # -- a table of its own ----------------------------------------------------------
    #
    # contents.tsv lists, in order, the blocks the place's header points at; the
    # build (tools/ags-maps) writes each as a pointer and its packed file, and a
    # row "none" as a null pointer, which the game reads as "no animations"
    # (field_map_grid.c). So a place gets a table of its own with data alone: its
    # "none" row in the animation block's place becomes `animation FILE PAD` (as
    # the other places' rows are) and the table goes beside it; the build makes
    # FILE from the table by its usual rule (%.script.lz from %.tsv). A place
    # drawn with another place's table (FOLDER/FILE) gets its own the same way,
    # its row pointing at the copy in its own folder.

    def _contents_path(self, info):
        return os.path.join(info.folder, "contents.tsv")

    def _english(self, lines):
        """Indexes into `lines` (contents.tsv's, header first) of the rows the
        English edition reads, in order."""
        header = lines[0].split("\t") if lines else []
        ed = header.index("edition") if "edition" in header else None
        out = []
        for i, line in enumerate(lines[1:], 1):
            if not line.strip():
                continue
            cells = line.split("\t")
            if ed is None or (cells[ed] if ed < len(cells) else "") in ("", TABLE_EDITION):
                out.append(i)
        return out

    def _how(self):
        """(where the animation block stands among the rows the English
        edition reads, the file a place's own table is built into, the row's
        pad), as most places with a table of their own have them; None when
        no place has one."""
        slots, files, pads = Counter(), Counter(), Counter()
        for m in self.project.maps.values():
            p = self._contents_path(m)
            if not os.path.exists(p):
                continue
            lines, _, _ = self._lines(p)
            for k, i in enumerate(self._english(lines)):
                cells = lines[i].split("\t")
                if cells[0] == "animation" and len(cells) > 2:
                    slots[k] += 1
                    if cells[1] and "/" not in cells[1]:
                        files[cells[1]] += 1
                        pads[cells[2]] += 1
        if not slots or not files:
            return None
        return slots.most_common(1)[0][0], files.most_common(1)[0][0], pads.most_common(1)[0][0]

    def _own_target(self, info):
        """(the contents.tsv line to change, the table to write, the contents
        row to write there) for giving the place a table of its own, or
        ValueError saying why it can't have one."""
        how = self._how()
        contents = self._contents_path(info)
        if how is None or not os.path.exists(contents):
            raise ValueError(tr("The editor can't give this place animations: it doesn't know where this game "
                                "keeps them."))
        if info.number == next(iter(self.project.maps)):
            # The map list's first: the title screen, the file screen and the world map load it too.
            raise ValueError(tr("This place is also the title screen and the world map: the editor doesn't "
                                "give it animations."))
        slot, file, pad = how
        stem = file.split(".")[0]
        lines, _, _ = self._lines(contents)
        rows = self._english(lines)
        mine = self.path(info)
        if mine is not None:  # another place's table: the row naming it
            at = next((i for i in rows if lines[i].split("\t")[0] == "animation"), None)
        else:
            at = rows[slot] if slot < len(rows) and lines[rows[slot]].split("\t")[0].strip() == "none" else None
            if info.sources.get("ANIMATION"):
                at = None  # a table kept in a form the panel doesn't change
        if at is None:
            raise ValueError(tr("The editor can't give this place animations: its list of tables isn't one it "
                                "knows."))
        table = os.path.join(info.folder, stem + ".tsv")
        if mine is not None and os.path.abspath(mine) == os.path.abspath(table):
            raise ValueError(tr("This place already has animations of its own."))
        users = [m.number for m in self.project.maps.values()
                 if m.number != info.number and m.sources.get("ANIMATION") == table]
        if users:  # another place reads a table by that name in this place's folder
            raise ValueError(tr("The editor can't give this place animations: places {places} already use "
                                "a table in its folder.", places=", ".join(sorted(users))))
        edition = lines[at].split("\t")[3:4]
        return at, table, "\t".join(["animation", file, pad] + edition)

    def can_have_own(self, info):
        """Why the place can't have a table of its own, or None when it can."""
        try:
            self._own_target(info)
        except ValueError as e:
            return str(e)
        return None

    def _create(self, info, animations):
        """Write `animations` as a new table in the place's own folder and
        point its contents.tsv at it, through the editor's transaction."""
        at, table, row = self._own_target(info)
        mine = self.path(info)
        if mine is None and isinstance(animations, list) and not animations:
            raise ValueError(tr("Give the place at least one animation."))
        rows = self.check(animations)
        nl, end, head = "\n", True, "\t".join(COLUMNS)
        if mine is not None:  # the table it's drawn with now: written as that one is
            lines, nl, end = self._lines(mine)
            if lines and lines[0].split("\t")[:6] == COLUMNS:
                head = lines[0]
        text = nl.join([head] + ["\t".join(r) for r in rows]) + (nl if end else "")
        waits = set()
        for a in animations:
            if a.get("paused"):
                waits.add(str(a["id"]) if a.get("rows") is None else a["rows"][0][0].strip())
        waits &= {r[0].strip() for r in rows}
        contents = self._contents_path(info)
        with open(contents, encoding="utf-8", newline="") as f:
            old = f.read()
        lines, cnl, cend = self._lines(contents, old)
        lines[at] = row
        atomic_write(table, text)
        paused = self._paused_path(table)
        if waits:
            order = sorted(waits, key=lambda s: (_int(s) is None, _int(s) or 0, s))
            atomic_write(paused, nl.join(["animation"] + order) + nl)
        elif os.path.exists(paused):
            fsio.remove(paused)  # left from before: it would hold the new animations back
        atomic_write(contents, cnl.join(lines) + (cnl if cend else ""))
        self.project._parse_cache.pop(table, None)
        info.sources["ANIMATION"] = table  # what's drawn (render_inputs) follows it now
        return {"changed": True, "created": os.path.relpath(table, self.project.root)}

    def sources(self, info):
        """Places with an editable table the place could copy (its own
        excluded)."""
        out = []
        for m in self.project.maps.values():
            p = self.path(m)
            if m.number == info.number or p is None:
                continue
            with open(p, encoding="utf-8", newline="") as f:
                first = f.readline().rstrip("\r\n")
            if first.split("\t")[:6] == COLUMNS:
                out.append(m.number)
        return sorted(out)

    # -- reading ---------------------------------------------------------------------

    def _lines(self, path, text=None):
        """(lines, newline, whether the last line ends with one); `text`
        when already read."""
        if text is None:
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(nl)
        end = lines[-1] == ""
        if end:
            lines.pop()
        return lines, nl, end

    @staticmethod
    def _paused_path(path):
        return path[:-len(".tsv")] + ".paused.tsv"

    def _paused(self, path):
        p = self._paused_path(path)
        if not os.path.exists(p):
            return set()
        lines, _, _ = self._lines(p)
        return {line.split("\t")[0].strip() for line in lines[1:] if line.strip()}

    def read(self, info):
        """What the panel shows: {file, shared, editable, why, animations:
        [{id, paused, frames: [{copies: [[value, count, destination]], ticks}],
        loop: frame it starts over from or None (it stops), rows: [[cells]]
        for one kept as it is, else None; part: true on the later rows of an
        animation whose rows are in more than one place}]}."""
        path = self.path(info)
        out = {"file": None, "shared": [], "editable": False, "why": None, "animations": []}
        if path is None:
            out["why"] = tr("This place has no tile animations.")
            if not info.sources.get("ANIMATION"):
                # One can be started (`start`: why not, or None) or copied from another place's (`sources`).
                out["start"] = self.can_have_own(info)
                out["sources"] = self.sources(info) if out["start"] is None else []
            return out
        out["file"] = os.path.relpath(path, self.project.root)
        out["shared"] = self.shared(info)
        # Another place's table: this place can be given its own copy (`own`).
        out["own"] = os.path.dirname(os.path.abspath(path)) != os.path.abspath(info.folder) \
            and self.can_have_own(info) is None
        lines, _, _ = self._lines(path)
        if not lines or lines[0].split("\t")[:6] != COLUMNS:
            out["why"] = tr("This place's animations are kept in a form the editor can't change.")
            return out
        out["editable"] = True
        paused = self._paused(path)
        runs = []  # [(id, [cells])] in file order: an animation's rows are together
        for line in lines[1:]:
            if not line.strip():
                continue
            cells = [c.strip() for c in line.split("\t")]
            if not runs or runs[-1][0] != cells[0]:
                runs.append((cells[0], []))
            runs[-1][1].append(cells)
        # An animation whose rows are in more than one place is kept as its rows,
        # every place of it: the later ones are marked `part` (more of one above).
        split = {name for k, (name, _) in enumerate(runs) if any(o == name for o, _ in runs[:k])}
        seen = set()
        for name, rows in runs:
            anim = {"id": _int(name), "paused": name in paused, "frames": [], "loop": None, "rows": None}
            if name in seen:
                anim["part"] = True
            seen.add(name)
            frames, loop = (None, None) if name in split else self._frames(rows)
            if frames:
                anim["frames"], anim["loop"] = frames, loop
                try:
                    same = self._rows(anim, 1) == rows  # written back the same, and the build takes it
                except ValueError:
                    same = False
                if not same:
                    anim["frames"], anim["loop"] = [], None
            if not anim["frames"]:
                anim["rows"] = rows
            out["animations"].append(anim)
        return out

    @staticmethod
    def _frames(rows):
        """An animation's rows as (frames, loop), or (None, None) when they
        aren't frames the panel can show."""
        frames, starts, cur, loop, ended = [], [], None, None, False
        for i, r in enumerate(rows):
            cmd = r[1] if len(r) > 1 else ""
            if ended:
                return None, None  # rows after the end: kept as they are
            if cmd == "picture" and len(r) >= 6 and all(_int(v) is not None for v in r[2:6]):
                if cur is None:
                    cur = {"copies": [], "ticks": 0}
                    starts.append(i)
                v, n, d, t = (int(x) for x in r[2:6])
                cur["copies"].append([v, n, d])
                if t:
                    cur["ticks"] = t
                    frames.append(cur)
                    cur = None
            elif cmd == "jump" and len(r) >= 3 and _int(r[2]) is not None:
                if cur is not None:
                    return None, None  # a frame that never waits
                to = int(r[2])
                if to not in starts:
                    return None, None
                loop = starts.index(to)
                ended = True
            elif cmd == "stop":
                if cur is not None:
                    return None, None
                ended = True
            else:
                return None, None
        if cur is not None:
            return None, None
        return frames, loop

    # -- writing ---------------------------------------------------------------------

    def check(self, animations):
        """The rows the animations make, [[cells]], or ValueError naming the
        first problem."""
        if not isinstance(animations, list):
            raise ValueError(tr("Those aren't animations."))
        ids = set()
        rows = []
        for n, a in enumerate(animations, 1):
            if not isinstance(a, dict):
                raise ValueError(tr("Those aren't animations."))
            if a.get("rows") is not None:  # one kept as it was read
                kept = a["rows"]
                if not (isinstance(kept, list) and kept
                        and all(isinstance(r, list) and r and all(isinstance(c, str) for c in r) for r in kept)
                        and not any(ch in c for r in kept for c in r for ch in "\t\n\r")
                        and len({r[0] for r in kept}) == 1):
                    raise ValueError(tr("Those aren't animations."))
                name = kept[0][0].strip()
                aid = _int(name) if _int(name) is not None else name
                if not a.get("part"):  # `part`: more rows of an animation above, as read
                    if aid in ids:
                        raise ValueError(tr("Two animations are numbered {id}: each needs its own number.", id=aid))
                    ids.add(aid)
                rows += kept
                continue
            mine = self._rows(a, n)
            aid = a["id"]
            if aid in ids:
                raise ValueError(tr("Two animations are numbered {id}: each needs its own number.", id=aid))
            ids.add(aid)
            rows += mine
        return rows

    def _rows(self, a, n):
        """One animation shown as frames ({id, frames, loop}; the `n`-th) as
        its rows, or ValueError."""
        aid = a.get("id")
        if not _isint(aid) or not 0 <= aid < ANIMATIONS:
            raise ValueError(tr("Animation {n}: the game numbers its animations 0 to 15.", n=n))
        frames = a.get("frames")
        if not isinstance(frames, list) or not frames:
            raise ValueError(tr("Animation {id} has no frames.", id=aid))
        starts, mine = [], []
        for f, fr in enumerate(frames, 1):
            copies = fr.get("copies") if isinstance(fr, dict) else None
            ticks = fr.get("ticks") if isinstance(fr, dict) else None
            if not isinstance(copies, list) or not copies:
                raise ValueError(tr("Animation {id}, frame {f}: it copies no tiles.", id=aid, f=f))
            # At least a tick: a frame that doesn't wait would read back merged with the next.
            if not _isint(ticks) or not 1 <= ticks <= 0xFFFF:
                raise ValueError(tr("Animation {id}, frame {f}: its length isn't one the game can wait.",
                                    id=aid, f=f))
            starts.append(len(mine))
            for k, c in enumerate(copies):
                if not (isinstance(c, list) and len(c) == 3 and all(_isint(v) for v in c)):
                    raise ValueError(tr("Animation {id}, frame {f}: it copies no tiles.", id=aid, f=f))
                value, count, dest = c
                if not 1 <= count <= TILES:
                    raise ValueError(tr("Animation {id}, frame {f}: a copy takes at least one tile.", id=aid, f=f))
                if not 0 <= value <= 0xFCFF or (value < SHEET_D and value + count > TILES):
                    raise ValueError(tr("Animation {id}, frame {f}: tile {t} isn't one the game can copy from.",
                                        id=aid, f=f, t=value))
                if not 0 <= dest or dest + count > TILES:
                    raise ValueError(tr("Animation {id}, frame {f}: tile {t} isn't one the game can copy to.",
                                        id=aid, f=f, t=dest))
                last = k == len(copies) - 1
                mine.append([str(aid), "picture", str(value), str(count), str(dest), str(ticks if last else 0)])
                if len(mine) >= COMMANDS:  # with its stop or jump, one too many; stop counting a huge one
                    raise ValueError(tr("Animation {id} copies too many tiles: the game takes {most} copies "
                                        "in one animation.", id=aid, most=COMMANDS - 1))
        loop = a.get("loop")
        if loop is None:
            mine.append([str(aid), "stop"])
        elif _isint(loop) and 0 <= loop < len(frames):
            if starts[loop] > JUMP_REACH:
                raise ValueError(tr("Animation {id} starts over from too far in.", id=aid))
            mine.append([str(aid), "jump", str(starts[loop])])
        else:
            raise ValueError(tr("Animation {id} starts over from a frame it doesn't have.", id=aid))
        return mine

    def write(self, info, animations, own=False):
        """Write the place's animations (as read, changed), through the
        editor's transaction. An animation that's gone, or that no longer
        waits for the story (`paused` false), is taken off the paused list;
        the list is otherwise left as it is. Returns {changed: whether the
        file changed}. A place without animations, or with `own` one drawn
        with another place's, gets a table of its own (_create: its paused
        list made from `paused`), and {created: the table}."""
        path = self.path(info)
        if path is None and not info.sources.get("ANIMATION") or own and path is not None \
                and os.path.dirname(os.path.abspath(path)) != os.path.abspath(info.folder):
            return self._create(info, animations)
        if path is None:
            raise ValueError(tr("This place has no tile animations."))
        with open(path, encoding="utf-8", newline="") as f:
            old = f.read()
        lines, nl, end = self._lines(path, old)
        if not lines or lines[0].split("\t")[:6] != COLUMNS:
            raise ValueError(tr("This place's animations are kept in a form the editor can't change."))
        rows = self.check(animations)
        text = nl.join([lines[0]] + ["\t".join(r) for r in rows]) + (nl if end else "")
        paused = self._paused_kept(path, rows, animations)
        if text == old and paused is None:
            return {"changed": False}
        if text != old:
            atomic_write(path, text)
        if paused is not None:
            atomic_write(self._paused_path(path), paused)
        self.project._parse_cache.pop(path, None)  # the first frame drawn depends on both
        return {"changed": True}

    def _paused_kept(self, path, rows, animations):
        """The paused list's text without the animations that are gone or
        no longer wait, or None when it's unchanged (or there's none)."""
        p = self._paused_path(path)
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8", newline="") as f:
            old = f.read()
        written = {r[0].strip() for r in rows}
        waits = {}  # id -> whether any animation with it still waits (as the panel says)
        for a in animations:
            name = str(a["id"]) if a.get("rows") is None else a["rows"][0][0].strip()
            if "paused" in a:
                waits[name] = waits.get(name, False) or a["paused"] is not False
        lines, nl, end = self._lines(p, old)
        keep = lines[:1] + [line for line in lines[1:]
                            if not line.strip() or (line.split("\t")[0].strip() in written
                                                    and waits.get(line.split("\t")[0].strip(), True))]
        if keep == lines:
            return None
        return nl.join(keep) + (nl if end or len(keep) == 1 else "")

    # -- pictures ------------------------------------------------------------------

    def _tiles(self, info):
        """(what a tile holds before any animation runs: a -> (sheet, tile),
        sheet D's path, the place's palette rows)."""
        res = info.resources or {"blocks": [None] * 3, "sheet_d": None}
        own = [self.project.label_path(b) for b in res["blocks"]]
        sheet_d = self.project.label_path(res.get("sheet_d"))
        base = dict(self.project.animated_tiles(info))
        return own, base, sheet_d

    def _palette(self, info):
        try:
            return self.project.palette_rows(info)
        except FileNotFoundError:
            return [[(0, 0, 0)] * 16 for _ in range(16)]

    def _tile(self, where, row, palette):
        """An 8x8 RGBA tile: sheet `where` = (path, tile) in palette row `row`."""
        path, t = where
        sheet = self.project._sheet_rgba(path, row, palette)
        cols = max(1, sheet.width // 8)  # most sheets are 32 tiles wide, the blank map's 2
        x, y = (t % cols) * 8, (t // cols) * 8
        if y + 8 > sheet.height:
            return None
        return sheet.crop((x, y, x + 8, y + 8))

    def row_at(self, info, dest):
        """The palette row the place's blocks draw tile `dest` (from char
        block 1) with: the first block's that uses it, else 0."""
        a = 512 + dest
        try:
            mt = self.project.load_metatiles(info).rows
        except (OSError, ValueError):
            return 0
        for cb in sorted(set(info.char_base)):
            for entries in mt:
                for e in entries:
                    if cb * 512 + (e & 0x3FF) == a and (e >> 12) < 14:
                        return e >> 12
        return 0

    def copy_png(self, info, value, count, dest):
        """The tiles a copy takes, side by side, in the colours they're shown
        with at the destination."""
        own, base, sheet_d = self._tiles(info)
        palette = self._palette(info)
        row = self.row_at(info, dest)
        img = Image.new("RGBA", (8 * max(1, count), 8), (0, 0, 0, 0))
        for k in range(max(1, count)):
            where = self._source(value + k, own, base, sheet_d)
            tile = where and where[0] and self._tile(where, row, palette)
            if tile:
                img.paste(tile, (8 * k, 0))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()

    # -- copying another place's ------------------------------------------------------

    @staticmethod
    def _raw_tiles(path):
        """A sheet's tiles as their colour numbers (0-15), 32 to a row of the
        sheet, each tile 64 bytes; [] for none."""
        if not path:
            return []
        try:
            with Image.open(path) as img:
                img.load()
                w, h = img.size
                data = img.tobytes() if img.mode in ("P", "L") else img.convert("L").tobytes()
        except OSError:
            return []
        data = data.translate(_LOW_NIBBLE)
        out = []
        for ty in range(h // 8):
            rows = [data[(ty * 8 + y) * w:(ty * 8 + y + 1) * w] for y in range(8)]
            for tx in range(w // 8):
                out.append(b"".join(r[tx * 8:tx * 8 + 8] for r in rows))
        return out

    @staticmethod
    def sheet_tiles(path):
        """How many tiles a sheet holds (its size alone: the pixels aren't read)."""
        try:
            with Image.open(path) as img:
                w, h = img.size
        except (OSError, TypeError, AttributeError):
            return 0
        return (w // 8) * (h // 8)

    def shown(self, info):
        """The destinations (tiles from char block 1's first) the place's blocks show."""
        shown = set()
        try:
            rows = self.project.load_metatiles(info).rows
        except (OSError, ValueError):
            rows = []
        for cb in sorted(set(info.char_base)):
            for entries in rows:
                for e in entries:
                    dest = cb * 512 + (e & 0x3FF) - 512
                    if 0 <= dest < TILES and (e >> 12) < 14:
                        shown.add(dest)
        return shown

    def _tile_set(self, info):
        """What a place's copies can take or draw over, as colour numbers:
        (tile_at(value) for a copy's value, the destinations its blocks show,
        {tile: [values with it]}, sheet D's path)."""
        own, _, sheet_d = self._tiles(info)
        blocks = [self._raw_tiles(p) for p in own]
        d = self._raw_tiles(sheet_d)

        def tile_at(v):
            if v >= SHEET_D:
                return d[v - SHEET_D] if v - SHEET_D < len(d) else None
            b, t = divmod(512 + v, 512)
            sheet = blocks[b - 1] if 1 <= b <= 3 else []
            return sheet[t] if t < len(sheet) else None
        where = {}
        for v in list(range(TILES)) + [SHEET_D + i for i in range(len(d))]:
            t = tile_at(v)
            if t is not None:
                where.setdefault(t, []).append(v)
        return tile_at, self.shown(info), where, sheet_d

    def adapt(self, source_info, info, animations):
        """Another place's animations (as read) for `info`: each copy's tiles
        matched by their pixels, as the place's own tile numbers can differ.
        Where a copy takes its pictures from, any tile of `info` with the same
        colour numbers does; where it draws, it must be the one tile `info`'s
        blocks show that looks as the source place's did (tiles that look the
        same but no block shows are left out). A copy with no such match
        (or more than one place to draw) keeps its numbers. Returns
        {animations, kept: copies already right, matched: copies renumbered,
        unmatched: copies to pick again, missing: where those are, as
        [animation, frame, copy] indexes}."""
        import copy as copymod
        out = copymod.deepcopy(animations)
        if source_info.number == info.number:
            return {"animations": out, "missing": [], "kept": 0, "matched": 0, "unmatched": 0}
        src_at, _, _, src_d = self._tile_set(source_info)
        at, shown, where, d = self._tile_set(info)
        counts = {"kept": 0, "matched": 0, "unmatched": 0}
        missing = []  # [animation, frame, copy] of each unmatched copy, as the panel numbers them

        def run(v, n):
            tiles = [src_at(v + k) for k in range(n)]
            return None if None in tiles else tiles

        def fits(start, tiles):
            return all(at(start + k) == t for k, t in enumerate(tiles))

        def take(v, n):
            """A value of `info` whose n tiles look as the source's v.. did."""
            if v >= SHEET_D and d and src_d and os.path.samefile(d, src_d):
                return v
            tiles = run(v, n)
            if tiles is None:
                return None
            if fits(v, tiles):
                return v
            return next((s for s in where.get(tiles[0], []) if fits(s, tiles)
                         and (s >= SHEET_D) == (s + n - 1 >= SHEET_D) and (s >= SHEET_D or s + n <= TILES)), None)

        def draw(dest, n):
            """The one destination of `info` its blocks show whose n tiles look as the source's dest.. did."""
            tiles = run(dest, n)
            if tiles is None:
                return None
            here = fits(dest, tiles)
            if here and any(dest + k in shown for k in range(n)):
                return dest
            spots = [s for s in where.get(tiles[0], []) if s < TILES and s + n <= TILES and fits(s, tiles)
                     and any(s + k in shown for k in range(n))]
            if len(spots) == 1:
                return spots[0]
            return dest if here else None  # the same tiles where they were, though nothing shows them

        for i, a in enumerate(out):
            # One kept as its rows (the panel can't show it as frames): its
            # picture rows (id, "picture", from, count, onto) are matched alike.
            for k, r in enumerate(a.get("rows") or []):
                if len(r) < 5 or r[1].strip() != "picture" or None in (_int(r[2]), _int(r[3]), _int(r[4])):
                    continue
                v, n, dest = _int(r[2]), _int(r[3]), _int(r[4])
                v2, d2 = take(v, n), draw(dest, n)
                if v2 is None or d2 is None:
                    counts["unmatched"] += 1
                    missing.append([i, None, k])  # no frame to mark: the panel only counts it
                elif (v2, d2) == (v, dest):
                    counts["kept"] += 1
                else:
                    r[2], r[4] = str(v2), str(d2)
                    counts["matched"] += 1
            for j, f in enumerate(a.get("frames") or []):
                for k, c in enumerate(f["copies"]):
                    v, n, dest = c
                    v2, d2 = take(v, n), draw(dest, n)
                    if v2 is None or d2 is None:
                        counts["unmatched"] += 1
                        missing.append([i, j, k])
                    elif (v2, d2) == (v, dest):
                        counts["kept"] += 1
                    else:
                        c[0], c[2] = v2, d2
                        counts["matched"] += 1
        return {"animations": out, "missing": missing, **counts}

    @staticmethod
    def _source(v, own, state, sheet_d):
        if v >= SHEET_D:
            return (sheet_d, v - SHEET_D)
        a = 512 + v
        b = a // 512
        return state.get(a) or ((own[b - 1], a % 512) if 1 <= b <= 3 else None)

    def preview_gif(self, info, animation):
        """The blocks one animation (as the panel has it: {id, frames, loop})
        moves, moving at the game's speed, as a GIF; None when no block of the
        place uses its tiles. ValueError when the animation isn't one the
        build takes (checked first: a huge copy would take long to draw).
        How it plays: the module's notes."""
        if not isinstance(animation, dict):
            raise ValueError(tr("Those aren't animations."))
        aid = animation.get("id")
        self._rows({"id": aid if _isint(aid) and 0 <= aid < ANIMATIONS else 0,
                    "frames": animation.get("frames"), "loop": animation.get("loop")}, 1)
        frames, loop = animation["frames"], animation.get("loop")
        dests = {512 + d + k for fr in frames for _, n, d in fr["copies"] for k in range(n)}
        try:
            mt = self.project.load_metatiles(info).rows
        except (OSError, ValueError):
            return None
        bases = sorted(set(info.char_base))
        blocks = []  # (block number, char base) of blocks drawing a moved tile
        for i, entries in enumerate(mt):
            for cb in bases:
                if any(cb * 512 + (e & 0x3FF) in dests for e in entries):
                    blocks.append((i, cb))
                    break
            if len(blocks) >= PREVIEW_BLOCKS:
                break
        if not blocks:
            return None
        own, state, sheet_d = self._tiles(info)
        state = dict(state)
        palette = self._palette(info)
        per_row = min(8, len(blocks))
        size = (per_row * 18 - 2, ((len(blocks) + per_row - 1) // per_row) * 18 - 2)

        def draw():
            img = Image.new("RGBA", size, (0, 0, 0, 0))
            for j, (i, cb) in enumerate(blocks):
                ox, oy = (j % per_row) * 18, (j // per_row) * 18
                for k, e in enumerate(mt[i]):
                    a = cb * 512 + (e & 0x3FF)
                    b = a // 512
                    where = state.get(a) or ((own[b - 1], a % 512) if 1 <= b <= 3 else None)
                    if not where or not where[0] or (e >> 12) >= len(palette):
                        continue
                    tile = self._tile(where, e >> 12, palette)
                    if tile is None:
                        continue
                    if e & 0x400:
                        tile = tile.transpose(Image.FLIP_LEFT_RIGHT)
                    if e & 0x800:
                        tile = tile.transpose(Image.FLIP_TOP_BOTTOM)
                    img.alpha_composite(tile, (ox + (k % 2) * 8, oy + (k // 2) * 8))
            return img

        def play(part):
            """Run frames `part`, each copy then its picture: [(picture, ms)]."""
            out = []
            for fr in part:
                for value, n, dest in fr["copies"]:
                    got = [self._source(value + k, own, state, sheet_d) for k in range(n)]
                    for k, g in enumerate(got):
                        if g and g[0]:
                            state[512 + dest + k] = g
                # a long wait is a hold
                out.append((draw(), min(10000, max(20, round(fr["ticks"] * 1000 / TICKS_A_SECOND)))))
            return out

        start = len(frames) if loop is None else loop
        shown = play(frames[:start])  # the opening, shown once (all of one that stops)
        if loop is not None:
            body = play(frames[start:])
            again = play(frames[start:])  # from here on it repeats the same (tiles left over from before are gone)
            if not start:
                shown = again  # starting over from frame 1: how it looks once it's going, looped
            else:
                # A GIF loops all of itself: the opening once, the repeating part repeated a while, then
                # all again.
                shown += body
                lasts = sum(t for _, t in again)
                total = sum(t for _, t in shown)
                while total < PREVIEW_SECONDS * 1000 and len(shown) + len(again) <= PREVIEW_PICTURES:
                    shown += again
                    total += lasts
        # Transparent where no tile is drawn: the GIF keeps one see-through colour.
        made = {}  # a picture used again is made into a GIF frame once
        for p, _ in shown:
            if id(p) not in made:
                made[id(p)] = _gif_frame(p)
        frames_p = [made[id(p)] for p, _ in shown]
        extra = {} if loop is None else {"loop": 0}  # no loop: it plays once, holding its last frame
        buf = io.BytesIO()
        frames_p[0].save(buf, "GIF", save_all=True, append_images=frames_p[1:], duration=[t for _, t in shown],
                         disposal=2, transparency=255, **extra)
        return buf.getvalue()


def _gif_frame(img):
    """An RGBA picture as a GIF frame, palette index 255 see-through."""
    p = img.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    pal = p.getpalette()[:255 * 3]
    p.putpalette(pal + [0] * (768 - len(pal)))
    alpha = img.getchannel("A")
    p.paste(255, mask=alpha.point(lambda v: 255 if v < 128 else 0))
    return p
