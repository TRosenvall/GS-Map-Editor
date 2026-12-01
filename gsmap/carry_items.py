"""Carrying The Lost Age's chest list (field/scene_items.s) to a new version
row by row, for gsmap/update.py.

Git merges the file as text, and refuses when upstream changed a line next to
one the player changed: a renamed scene, a flag spelt another way. Yet both
versions build the same game, so the list has the same blocks, in the same
order, with the same rows. Each row is compared as numbers (its kind, point,
flag and contents, each worked out in its own version), so a row the player
left alone matches upstream's however either spells it. The new version's
rows are kept, less the ones the player removed, plus the ones they added;
an added row is written with the new version's names where they mean the same
number, and plain numbers where they don't.
"""

from . import layout
from .i18n import tr
from .scenes import read_scene_table
from .treasure import AREA_TEMP_FIRST, COINS, HEADER, ROW, ItemsFile, Symbols


class Side:
    """One version of the file, worked out in the checkout as it is then."""

    def __init__(self, root, text):
        self.file = ItemsFile(text)
        self.sym = Symbols(root, text)
        self.scene_names = [s.get("name") for s in read_scene_table(root)]
        self.scene_rows = {n: i for i, n in enumerate(self.scene_names) if n}

    def number(self, token):
        v = self.sym.eval(token.strip())
        return v if v is not None else token.strip()

    def blocks(self):
        """[((scene row, flag), [(kind, point, flag, contents) as numbers, line text])]."""
        out = []
        for b in self.file.blocks:
            key = (self.scene_rows.get(b["scene"], b["scene"]), self.number(b["flag"]))
            rows = [(tuple(self.number(r[k]) for k in ("kind", "point", "flag", "contents")),
                     self.file.lines[r["line"]]) for r in b["rows"]]
            out.append((key, rows))
        return out


def read(root, text):
    """What carry() needs from the version the player changed (the checkout
    as it is before the update)."""
    return Side(root, text)


def _align(base, mine):
    """mine's blocks against base's: {base index: mine index}, and mine's blocks
    base has no match for (added by the player). The editor only adds blocks
    and, emptying one, removes its header; it never reorders them."""
    pairs, added, j = {}, [], 0
    for i, (key, _) in enumerate(base):
        k = j
        while k < len(mine) and mine[k][0] != key:
            k += 1
        if k < len(mine) and not any(mine[x][0] in [b[0] for b in base[i + 1:]] for x in range(j, k)):
            added += range(j, k)
            pairs[i] = k
            j = k + 1
    added += range(j, len(mine))
    return pairs, added


def _respell(token, value, new, part):
    """A token of an added row as the new version can read it: unchanged when
    it means the same number there, else a spelling the new version has."""
    if new.number(token) == value or not isinstance(value, int):
        return token.strip()
    if part == "flag" and AREA_TEMP_FIRST <= value < AREA_TEMP_FIRST + 0x100 \
            and new.sym.eval("FLAG_AREA_TEMP_FIRST") == AREA_TEMP_FIRST:
        return f"FLAG_AREA_TEMP_FIRST + {value - AREA_TEMP_FIRST:#04x}"
    if part == "contents" and value >= COINS and new.sym.eval("CONTAINER_COINS") == COINS:
        return f"CONTAINER_COINS + {value - COINS}"
    return f"{value:#x}" if value > 9 else str(value)


def _row_line(numbers, line, new):
    m = ROW.match(line)
    parts = [m.group(k) for k in (2, 3, 4, 5)]
    names = ("kind", "point", "flag", "contents")
    spelled = [_respell(t, v, new, n) for t, v, n in zip(parts, numbers, names)]
    return f"{m.group(1)}{', '.join(spelled)}{m.group(6)}"


def carry(old, mine_text, new_root, new_text):
    """The new version's file with the player's changes: (text, changed?)."""
    mine = Side.__new__(Side)
    mine.file, mine.sym, mine.scene_names, mine.scene_rows = (ItemsFile(mine_text), old.sym, old.scene_names,
                                                             old.scene_rows)
    new = Side(new_root, new_text)
    base_b, mine_b, new_b = old.blocks(), mine.blocks(), new.blocks()
    if [k for k, _ in base_b] != [k for k, _ in new_b]:
        raise ValueError(tr("the new version keeps its chests in a different order, so your chest changes can't "
                            "be carried over automatically."))
    pairs, added = _align(base_b, mine_b)
    lines = new.file.lines[:]
    changed = False
    # From the end up, so earlier line numbers stay right. Only row lines
    # change: the comments between them stay where upstream has them.
    for i in range(len(new_b) - 1, -1, -1):
        base_rows = [n for n, _ in base_b[i][1]]
        mine_rows = mine_b[pairs[i]][1] if i in pairs else []
        mine_nums = [n for n, _ in mine_rows]
        block = new.file.blocks[i]
        theirs = [(n, t, r["line"]) for (n, t), r in zip(new_b[i][1], block["rows"])]
        kept_nums = [n for n, _, _ in theirs if n in mine_nums or n not in base_rows]
        extra = [_row_line(n, t, new) for n, t in mine_rows if n not in base_rows and n not in kept_nums]
        at = (block["rows"][-1]["line"] if block["rows"] else block["line"]) + 1
        if extra:
            lines[at:at] = extra
            changed = True
        for n, _, line in reversed(theirs):
            if n not in kept_nums:
                del lines[line]
                changed = True
    end = ItemsFile("\n".join(lines)).end  # added scenes go before the list's end, as the editor adds them
    insert = []
    for j in added:
        (scene, flag), rows = mine_b[j]
        b = mine.file.blocks[j]
        name = new.scene_names[scene] if isinstance(scene, int) and scene < len(new.scene_names) else None
        if not name:
            raise ValueError(tr("a scene your chests are in isn't in the new version."))
        h = HEADER.match(mine.file.lines[b["line"]])
        insert.append(f"{h.group(1)}{name}{h.group(3)}{_respell(b['flag'], flag, new, 'flag')}{h.group(5)}")
        insert += [_row_line(n, t, new) for n, t in rows]
    if insert:
        lines[end:end] = insert
        changed = True
    return "\n".join(lines), changed


def items_path():
    return layout.SCENE_ITEMS
