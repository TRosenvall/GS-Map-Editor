"""Comparing sprites' animations (gsmap/sprites.py compare), read from a
checkout and changing nothing: the numbers are named from the game's code, a
sprite's numbers follow its animation list as the build does (another
sprite's animations included), numbers sharing one animation say so of each
other, holes are counted, and each number plays as a GIF.

Run: python3 tests/compare.py ALCHEMY_ROOT
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from copies import untouched  # noqa: E402

from gsmap import layout, sprites  # noqa: E402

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

check("the real game source is as it was", same_source())
print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
