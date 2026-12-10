"""Tile animations: the tiles a place's animations copy over others while it's
shown (water, torches, waterfalls), for the Animations panel.

A place's animation table (contents.tsv's `animation`, built from
tileset_anims.tsv or animation.tsv beside it; other places may name the same
one) has a row a command, under the header

    animation  command  value  count  destination  ticks

The game runs up to 16 animations at once (numbered 0-15). Each one's rows
are its commands, run in order:
- picture: copy `count` tiles from tile `value` to tile `destination`, then
  wait `ticks` (60ths of a second; 0 goes straight on). Tiles are numbered
  from char block 1's first; a value from 1536 on is sheet D's tile
  value - 1536;
- jump N: carry on from the animation's N-th command;
- stop: end.

The panel shows an animation as frames: the pictures up to one that waits,
that one included, and where it starts over. An animation whose jump goes
into the middle of a frame is kept as its rows and can't be changed here
(none of the games' do). An animation tileset_anims.paused.tsv names waits
for the story to start it; that's shown and kept.

The build (tools/ags-graphics, `script`) refuses an animation number past
15, more than 256 commands in one, a jump past 254 pairs of halfwords from
the animation's start or to a command not before it, and a picture value
past 0xfcff; these are checked before anything is written.
"""

import io
import os

from PIL import Image

from .fsio import atomic_write
from .i18n import tr

COLUMNS = ["animation", "command", "value", "count", "destination", "ticks"]
ANIMATIONS = 16  # numbered 0-15
COMMANDS = 256  # an animation's most
SHEET_D = 1536  # a value from here on is sheet D's tile value - SHEET_D
TILES = 1536  # char blocks 1-3, the destinations
TICKS_A_SECOND = 60
MOST_FRAMES = 128  # a jump reaches at most 254 pairs of halfwords: 127 pictures in
PREVIEW_BLOCKS = 24  # blocks shown moving in an animation's preview


def _int(v):
    v = (v or "").strip()
    return int(v) if v.isdigit() else None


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

    # -- reading ---------------------------------------------------------------------

    def _lines(self, path):
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(nl)
        end = lines[-1] == ""
        if end:
            lines.pop()
        return lines, nl, end

    def _paused(self, path):
        p = path[:-len(".tsv")] + ".paused.tsv"
        if not os.path.exists(p):
            return set()
        lines, _, _ = self._lines(p)
        return {line.split("\t")[0].strip() for line in lines[1:] if line.strip()}

    def read(self, info):
        """What the panel shows: {file, shared, editable, why, animations:
        [{id, paused, frames: [{copies: [[value, count, destination]], ticks}],
        loop: frame it starts over from or None (it stops), rows: [[cells]]
        for one kept as it is, else None}]}."""
        path = self.path(info)
        out = {"file": None, "shared": [], "editable": False, "why": None, "animations": []}
        if path is None:
            out["why"] = tr("This place has no tile animations.")
            return out
        out["file"] = os.path.relpath(path, self.project.root)
        out["shared"] = self.shared(info)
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
        for name, rows in runs:
            anim = {"id": _int(name), "paused": name in paused, "frames": [], "loop": None, "rows": None}
            frames, starts, cur, ok = [], [], None, True
            ended = False
            for i, r in enumerate(rows):
                cmd = r[1] if len(r) > 1 else ""
                if ended:
                    ok = False  # rows after the end: kept as they are
                    break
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
                        frames.append(cur)
                        cur = None
                    to = int(r[2])
                    if to not in starts:
                        ok = False
                        break
                    anim["loop"] = starts.index(to)
                    ended = True
                elif cmd == "stop":
                    if cur is not None:
                        frames.append(cur)
                        cur = None
                    ended = True
                else:
                    ok = False
                    break
            if cur is not None:
                frames.append(cur)
            if ok and anim["id"] is not None and frames:
                anim["frames"] = frames
            else:
                anim["rows"] = rows
            out["animations"].append(anim)
        return out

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
                if not isinstance(kept, list) or not all(isinstance(r, list) and all(isinstance(c, str) for c in r)
                                                         for r in kept):
                    raise ValueError(tr("Those aren't animations."))
                rows += kept
                continue
            aid = a.get("id")
            if not isinstance(aid, int) or not 0 <= aid < ANIMATIONS:
                raise ValueError(tr("Animation {n}: the game numbers its animations 0 to 15.", n=n))
            if aid in ids:
                raise ValueError(tr("Two animations are numbered {id}: each needs its own number.", id=aid))
            ids.add(aid)
            frames = a.get("frames")
            if not isinstance(frames, list) or not frames:
                raise ValueError(tr("Animation {id} has no frames.", id=aid))
            if len(frames) > MOST_FRAMES:
                raise ValueError(tr("Animation {id} has {n} frames; the game takes at most {most}.",
                                    id=aid, n=len(frames), most=MOST_FRAMES))
            starts, mine = [], []
            for f, fr in enumerate(frames, 1):
                copies = fr.get("copies") if isinstance(fr, dict) else None
                ticks = fr.get("ticks") if isinstance(fr, dict) else None
                if not isinstance(copies, list) or not copies:
                    raise ValueError(tr("Animation {id}, frame {f}: it copies no tiles.", id=aid, f=f))
                if not isinstance(ticks, int) or not 0 <= ticks <= 0xFFFF:
                    raise ValueError(tr("Animation {id}, frame {f}: its length isn't one the game can wait.",
                                        id=aid, f=f))
                starts.append(len(mine))
                for k, c in enumerate(copies):
                    if not (isinstance(c, list) and len(c) == 3 and all(isinstance(v, int) for v in c)):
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
            loop = a.get("loop")
            if loop is None:
                mine.append([str(aid), "stop"])
            elif isinstance(loop, int) and 0 <= loop < len(frames):
                mine.append([str(aid), "jump", str(starts[loop])])
            else:
                raise ValueError(tr("Animation {id} starts over from a frame it doesn't have.", id=aid))
            if len(mine) > COMMANDS:
                raise ValueError(tr("Animation {id} copies too many tiles: the game takes {most} copies "
                                    "in one animation.", id=aid, most=COMMANDS - 1))
            if starts[loop or 0] * 2 > 254:  # a picture is 4 halfwords, 2 pairs
                raise ValueError(tr("Animation {id} starts over from too far in.", id=aid))
            rows += mine
        return rows

    def write(self, info, animations):
        """Write the place's animations (as read, changed), through the
        editor's transaction. The paused list is left as it is. Returns
        {changed: whether the file changed}."""
        path = self.path(info)
        if path is None:
            raise ValueError(tr("This place has no tile animations."))
        lines, nl, end = self._lines(path)
        if not lines or lines[0].split("\t")[:6] != COLUMNS:
            raise ValueError(tr("This place's animations are kept in a form the editor can't change."))
        rows = self.check(animations)
        text = nl.join([lines[0]] + ["\t".join(r) for r in rows]) + (nl if end else "")
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() == text:
                return {"changed": False}
        atomic_write(path, text)
        self.project._parse_cache.pop(path, None)
        return {"changed": True}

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
        x, y = (t % 32) * 8, (t // 32) * 8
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

    @staticmethod
    def _source(v, own, state, sheet_d):
        if v >= SHEET_D:
            return (sheet_d, v - SHEET_D)
        a = 512 + v
        b = a // 512
        return state.get(a) or ((own[b - 1], a % 512) if 1 <= b <= 3 else None)

    def preview_gif(self, info, animation):
        """The blocks one animation (as the panel has it: {frames, loop}) moves,
        moving at the game's speed, as a GIF; None when no block of the place
        uses its tiles."""
        frames = animation.get("frames") or []
        dests = {512 + d + k for fr in frames for _, n, d in fr["copies"] for k in range(n)}
        if not dests:
            return None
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
        pictures, times = [], []
        for fr in frames:
            for value, n, dest in fr["copies"]:
                got = [self._source(value + k, own, state, sheet_d) for k in range(n)]
                for k, g in enumerate(got):
                    if g and g[0]:
                        state[512 + dest + k] = g
            if not fr["ticks"]:
                continue  # shown together with the next frame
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
            pictures.append(img)
            times.append(min(10000, max(20, round(fr["ticks"] * 1000 / TICKS_A_SECOND))))  # a long wait is a hold
        if not pictures:
            return None
        buf = io.BytesIO()
        # Transparent where no tile is drawn: the GIF keeps one see-through colour.
        frames_p = [_gif_frame(p) for p in pictures]
        frames_p[0].save(buf, "GIF", save_all=True, append_images=frames_p[1:], duration=times, loop=0,
                         disposal=2, transparency=255)
        return buf.getvalue()


def _gif_frame(img):
    """An RGBA picture as a GIF frame, palette index 255 see-through."""
    p = img.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    pal = p.getpalette()[:255 * 3]
    p.putpalette(pal + [0] * (768 - len(pal)))
    alpha = img.getchannel("A")
    p.paste(255, mask=alpha.point(lambda v: 255 if v < 128 else 0))
    return p
