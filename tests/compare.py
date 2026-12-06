"""Comparing sprites' animations (gsmap/sprites.py compare), read from a
checkout and changing nothing: the numbers are named from the game's code, a
sprite's numbers follow its animation list as the build does (another
sprite's animations included), numbers sharing one animation say so of each
other, holes are counted, and each number plays as a GIF.

Then, on a copy of the sprites: a hole filled with another sprite's animation
plays it, with that sprite's pictures (every facing's) added after the last,
and every other number plays as before; a number past the last is added with
a list; names given in the editor show over the game's.

Run: python3 tests/compare.py ALCHEMY_ROOT
"""

import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from copies import mirror, untouched  # noqa: E402
from PIL import Image  # noqa: E402

from gsmap import fsio, layout, sprites  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0
same_source = untouched(source)


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def refused(what, fn):
    try:
        fn()
        check(what, False, "accepted")
    except ValueError:
        check(what, True)


for game in layout.games(source):
    layout.select(game)
    names = sprites.animation_names(source)
    check(f"{game}: the game's code names a person's animations", len(names) >= 20 and 0 in names and 2 in names,
          len(names))
    check(f"{game}: most of them say what they are", sum(bool(v["about"]) for v in names.values()) > len(names) // 2)
    abouts = [names[n]["about"] for n in sorted(names)]
    check(f"{game}: a comment over a group is each of the group's",
          any(a and a == b for a, b in zip(abouts, abouts[1:])))
    check(f"{game}: no comment is cut off mid-sentence",
          all(not v["about"] or v["about"][0].isupper() or v["about"][0] in "(" or v["about"].startswith("ANIM_")
              for v in names.values()), [v["about"][:30] for v in names.values() if v["about"] and v["about"][0].islower()][:2])

    sp = sprites.Sprites(source)
    listed = {f[:-len(".animations.tsv")].upper() for f in os.listdir(os.path.join(source, layout.SPRITE_PICTURE_DIR))
              if f.endswith(".animations.tsv")}
    party = [s["id"] for s in sp.summary() if s["id"] < 8]
    with_list = [s["id"] for s in sp.rows if s["name"] in listed and s["animations"] == s["name"]]
    got = sp.compare(party + with_list[:3])
    cols = got["columns"]
    check(f"{game}: a row for every number any of them has", len(got["rows"]) >= max(c["count"] for c in cols))
    check(f"{game}: rows carry the game's names", got["rows"][2].get("name") == names[2]["name"])
    shared = [(c, n, x) for c in cols for n, x in enumerate(c["cells"]) if x["state"] == "shared"]
    check(f"{game}: a sprite with an animation list has numbers sharing one animation", bool(shared))
    check(f"{game}: and each of those numbers names the others",
          all(n in c["cells"][m]["same_as"] for c, n, x in shared for m in x["same_as"]))
    for c in cols:
        groups = {}
        for n, x in enumerate(c["cells"]):
            if x["state"] == "shared":
                groups.setdefault(min([n] + x["same_as"]), 0)
                groups[min([n] + x["same_as"])] += 1
        if sum(groups.values()) - len(groups) > c["holes"]:
            check(f"{game}: {c['name']}'s holes count its shared numbers but one", False, (groups, c["holes"]))
    most = max(cols, key=lambda c: c["count"])
    check(f"{game}: the sprite with the most animations has every number up to its last",
          all(x["state"] != "missing" for x in most["cells"]))

    # A number naming another sprite's animation (OTHER:n in the list).
    for s in sp.rows:
        if s["name"] in listed and s["animations"] == s["name"]:
            slots = sp.slots(s["id"])
            other = [x for x in slots if x["owner"] != s["name"]]
            if other:
                check(f"{game}: {s['name']} plays another sprite's animation, as its list says",
                      other[0]["steps"] is not None and other[0]["steps"] == sp._scripts(other[0]["owner"])[other[0]["script"]])
                break

    sid = party[0]
    gifs = [sp.slot_gif(sid, n)[:6] for n, x in enumerate(sp.compare([sid])["columns"][0]["cells"])
            if x["state"] != "missing"]
    check(f"{game}: each of the first sprite's numbers plays as a GIF", gifs and all(g == b"GIF89a" for g in gifs), len(gifs))
    refused(f"{game}: a number past the last is refused", lambda: sp.slot_gif(sid, 250))


# ---- filling holes, on a copy
def strip_rows(sp, sid):
    info = sp.info(sid)
    with Image.open(sprites.strip_path(sp.root, info["strip"])) as img:
        h = info["height"]
        return [img.crop((0, i * h, info["width"], i * h + h)).tobytes() for i in range(info["frames"])]


for game in layout.games(source):
    layout.select(game)
    tmp = tempfile.mkdtemp(prefix="gsmap-compare-")
    try:
        mirror(source, tmp, [layout.SPRITE_PICTURE_DIR, layout.MOD])
        os.makedirs(os.path.join(tmp, layout.MOD), exist_ok=True)
        with fsio.transaction(tmp):
            pass
        sp = sprites.Sprites(tmp)
        party = [s["id"] for s in sp.summary() if s["id"] < 8]
        cols = sp.compare(party)["columns"]
        most = max(cols, key=lambda c: c["count"])
        # A hole: a number shared with others, on a sprite the size of the one with the most animations.
        size = lambda sid: (sp.get(sid)["width"], sp.get(sid)["height"])  # noqa: E731
        hole = next(((c, n) for c in cols if c["id"] != most["id"] and size(c["id"]) == size(most["id"])
                     for n, x in enumerate(c["cells"]) if x["state"] == "shared"
                     and most["cells"][n]["state"] == "own" and most["cells"][n]["pictures"] > 1), None)
        if hole is None:
            check(f"{game}: some party sprite has a shared number to fill", False)
            continue
        col, n = hole
        tid = col["id"]
        plays_before = [sprites.play([x["steps"] or [] for x in sp.slots(tid)], i)[0] for i in range(col["count"])]
        rows_before = strip_rows(sp, tid)
        with fsio.transaction(tmp):
            got = sp.copy_animation(tid, n, most["id"])
        sp = sprites.Sprites(tmp)
        after = sp.compare([tid, most["id"]])["columns"][0]
        check(f"{game}: {col['name']}'s number {n} filled from {most['name']} is its own now",
              after["cells"][n]["state"] == "own", after["cells"][n])
        plays = [sprites.play([x["steps"] or [] for x in sp.slots(tid)], i)[0] for i in range(after["count"])]
        check(f"{game}: and every other number plays as before",
              all(plays[i] == plays_before[i] for i in range(col["count"]) if i != n))
        rows = strip_rows(sp, tid)
        first_row, count = got["rows"]
        check(f"{game}: its old pictures are untouched and {count} are added", rows[:first_row] == rows_before
              and len(rows) == first_row + count)
        src_rows = strip_rows(sp, most["id"])
        check(f"{game}: the added pictures are {most['name']}'s", all(r in src_rows for r in rows[first_row:]))
        shown = {p for p, _ in plays[n] if p >= 0}
        listed = sprites._picture_list(tmp, sp.get(tid)["animations"])
        to_row = (lambda p: int(listed[p])) if listed else (lambda p: p)  # noqa: E731
        check(f"{game}: and the copy shows them", shown and all(to_row(p) >= first_row for p in shown), shown)
        # Its timing is the source's.
        src_play = sprites.play([x["steps"] or [] for x in sp.slots(most["id"])], n)[0]
        check(f"{game}: the copy keeps the source's timing", [t for _, t in plays[n]] == [t for _, t in src_play])
        gif = sp.slot_gif(tid, n)
        check(f"{game}: and plays as a GIF", gif[:6] == b"GIF89a")

        # A number past the last: the list grows to it.
        far = after["count"] + 2
        big = next((x for x in range(len(most["cells"])) if most["cells"][x]["state"] == "own"), 0)
        with fsio.transaction(tmp):
            sp.copy_animation(tid, far, most["id"], big)
        sp = sprites.Sprites(tmp)
        slots = sp.slots(tid)
        check(f"{game}: a number past the last is added, with the ones before it", len(slots) == far + 1, len(slots))
        check(f"{game}: and the ones between stand in with number 0's",
              all((x["owner"], x["script"]) == (slots[0]["owner"], slots[0]["script"]) for x in slots[after["count"]:far]))

        # Saving the editor's animations keeps the list.
        a = sp.animations(tid)
        with fsio.transaction(tmp):
            sp.save_animations(tid, a["animations"], a["numbers"])
        check(f"{game}: saving the animations as read changes nothing", sprites.Sprites(tmp).slots(tid) == slots)
        refused(f"{game}: a list naming an animation that isn't there is refused",
                lambda: sp.save_animations(tid, a["animations"], (a["numbers"] or ["0"]) + [str(len(a["animations"]) + 5)]))
        refused(f"{game}: copying between sprites of different sizes is refused",
                lambda: sp.copy_animation(tid, n, next(s["id"] for s in sp.summary()
                                                       if (s["width"], s["height"]) != size(tid) and s["frames"] > 1
                                                       and sp.slots(s["id"]))))

        # Names given in the editor.
        with fsio.transaction(tmp):
            sprites.set_animation_name(tmp, 2, "Stroll")
            sprites.set_animation_name(tmp, 2, "March", sp.get(tid)["animations"])
        check(f"{game}: a name for every sprite shows over the game's", sprites.animation_labels(tmp)[2]["name"] == "Stroll")
        check(f"{game}: and one sprite's own name over that",
              sprites.animation_labels(tmp, sp.get(tid)["animations"])[2]["name"] == "March")
        with fsio.transaction(tmp):
            sprites.set_animation_name(tmp, 2, "")
        check(f"{game}: an empty name gives the game's back",
              sprites.animation_labels(tmp)[2]["name"] == sprites.animation_names(tmp)[2]["name"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

check("the real game source is as it was", same_source())
print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
