"""Battle sprites' and portraits' colours (gsmap/battlepal.py, the "battle:" and
"portrait:" targets of gsmap/palettes.py), on copies: monsters are named by
their enemies and drawn with the sprites' shared colours, which are what a
change writes; a portrait's own 16 colours are its PNG's; an animation's
pictures keep their first picture's colours; pictures whose colours the game
keeps elsewhere are said so; unchanged files stay byte for byte; Undo puts
them back; and the checkout's own ags-graphics builds what was written.

Run: python3 tests/battlepal.py ALCHEMY_ROOT
"""

import io
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402

from copies import mirror, untouched  # noqa: E402
from gsmap import battlepal, fsio, images, layout, palettes  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-test")
failed = 0
same_source = untouched(source)
TOOL = os.path.join(source, "tools", "out", "ags-graphics")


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


def read(path):
    with open(path, "rb") as f:
        return f.read()


def png_meta(path):
    return [(k, v) for k, v in images._chunks(read(path)) if k != b"PLTE"]


def build(src, out_name, folder):
    """The checkout's ags-graphics run on src, its output in folder; the output's bytes, or None."""
    if not os.access(TOOL, os.X_OK):
        return None
    out = os.path.join(folder, out_name)
    r = subprocess.run([TOOL, src, out], capture_output=True, text=True)
    if r.returncode:
        print("     ags-graphics:", r.stderr.strip())
        return None
    return read(out)


def slots_match(game, what, P, target):
    sl = Image.open(io.BytesIO(P.slots(target))).convert("RGB")
    shown = Image.open(io.BytesIO(P.preview(target))).convert("RGBA")
    pal = [tuple(c) for c in P.colours(target)]
    if sl.size != shown.size:
        return check(f"{game}: {what}: the colour numbers are the preview's size", False, (sl.size, shown.size))
    pairs = list(zip(sl.getdata(), shown.getdata()))
    numbered = [(n, px) for (n, _g, none), px in pairs if not none]
    check(f"{game}: {what}: each pixel's colour number is the colour it shows",
          numbered and all(px[3] == 255 and px[:3] == pal[n] for n, px in numbered), len(numbered))
    check(f"{game}: {what}: see-through pixels have none", all(none for (_n, _g, none), px in pairs if px[3] == 0))


for game in layout.games(source):
    layout.select(game)
    gfx = os.path.dirname(layout.SPRITE_PICTURE_DIR)
    keep = [f"{gfx}/palettes", f"{gfx}/ui/icons", f"{gfx}/battle_effects"]
    tmp = tempfile.mkdtemp(prefix="gsmap-battlepal-")
    try:
        mirror(source, tmp, keep)
        P = palettes.Palettes(tmp)
        pics = battlepal.battle_pictures(tmp)
        monsters = [k for k in pics if k.startswith("monster/")]
        party = [k for k in pics if "battle_" in k and not k.startswith("monster/")]
        check(f"{game}: monsters' and the party's battle sprites are found ({len(monsters)}, {len(party)})",
              len(monsters) > 20 and len(party) >= 5)
        named = [k for k in monsters if pics[k]["enemies"]]
        check(f"{game}: most monster pictures are named by their enemies ({len(named)} of {len(monsters)})",
              len(named) >= len(monsters) * 0.8)
        im = images.Images(tmp)
        listed = {e["path"]: e for e in im.list()}  # the copy's linked folders aren't walked: its portraits are
        check(f"{game}: the Images page names monsters and portraits",
              im.info(named[0])["label"] == battlepal.label_text(pics[named[0]]["label"])
              and listed.get("ui/icons/isaac.png", {}).get("label", "").endswith("Isaac"))

        # A monster: the sprites' colours, its own marked, named, swapped variants said so.
        varied = next((k for k in named if any(v for _e, v in pics[k]["enemies"])), named[0])
        t = "battle:" + varied
        d = P.describe(t)
        basic = os.path.join(tmp, gfx, "palettes", "basic.pal")
        check(f"{game} {t}: its colours are the sprites' (basic.pal)", os.path.join(tmp, d["file"]) == basic
              and len(d["colours"]) == 224)
        check(f"{game} {t}: says which colours it uses and what else does",
              d["uses"] and set(map(int, d["users"])) == set(d["uses"]) and any(d["users"].values()))
        check(f"{game} {t}: names its enemies and its other-coloured ones", d["names"] and any(
            "picked by a fixed table" in n for n in d["notes"]), d["notes"])
        check(f"{game}: the Images page sends a monster to battle:", im.info(varied)["colours_target"] == t)
        slots_match(game, "a monster", P, t)
        party_t = "battle:" + party[0]
        slots_match(game, "a party member in battle", P, party_t)
        check(f"{game} {party_t}: its colours are the sprites' too", P.file(party_t) == basic)

        before = read(basic)
        monster_file = os.path.join(tmp, gfx, varied)
        monster_before = read(monster_file)
        cols = [tuple(c) for c in d["colours"]]
        k = d["uses"][0]
        new = [list(c) for c in cols]
        new[k] = [cols[k][0] ^ 0x88, 3, 130]
        hist = os.path.join(tmp, "history")
        with fsio.transaction(tmp, hist, "colours"):
            r = P.set_colours(t, new)
        got = [tuple(c) for c in P.colours(t)]
        check(f"{game} {t}: one colour changes, put to one the game can show",
              r["changed"] == 1 and got[k] == palettes.snap(new[k]) and got[:k] + got[k + 1:] == cols[:k] + cols[k + 1:])
        check(f"{game} {t}: the sprites' colours are the same palette", [tuple(c) for c in P.colours("sprites")] == got)
        check(f"{game} {t}: the monster's own file is left alone", read(monster_file) == monster_before)
        shown = Image.open(io.BytesIO(im.png(varied))).convert("RGB")
        idx = list(Image.open(monster_file).getdata())
        check(f"{game}: the Images page draws the monster in the new colours",
              any(v == k for v in idx) and all(px == got[v] for px, v in zip(shown.getdata(), idx) if v == k))
        gb = build(basic, "basic.gbapal", tmp)
        if gb is None:
            print(f"skip {game}: ags-graphics isn't built")
        else:
            stock = build(os.path.join(source, gfx, "palettes", "basic.pal"), "stock.gbapal", tmp)
            c = palettes.snap(new[k])
            want = (c[0] >> 3) | (c[1] >> 3) << 5 | (c[2] >> 3) << 10
            diff = [i for i in range(0, len(gb), 2) if gb[i:i + 2] != stock[i:i + 2]]
            check(f"{game}: the build reads the new colour (ags-graphics, basic.gbapal)",
                  diff == [2 * k] and int.from_bytes(gb[2 * k:2 * k + 2], "little") == want, diff)
        fsio.undo_last(hist, tmp)
        check(f"{game} {t}: Undo puts the file back byte for byte", read(basic) == before)
        with fsio.transaction(tmp):
            r = P.set_colours(t, [list(c) for c in cols])
        check(f"{game} {t}: unchanged colours write nothing", r["changed"] == 0 and read(basic) == before)
        refused(f"{game}: a battle sprite that isn't one is refused", lambda: P.describe("battle:title/golden_sun.png"))
        refused(f"{game}: a battle picture outside graphics is refused", lambda: P.describe("battle:../Makefile"))

        # A portrait: its own 16 colours, its PNG's palette chunk alone.
        ports = battlepal.portraits(tmp)
        check(f"{game}: portraits are found ({len(ports)})", len(ports) > 30 and "isaac" in ports)
        twice = next((n for n, p in ports.items() if len(p["slots"]) > 1), None)
        if twice:
            check(f"{game}: a portrait shown in two places says so ({twice})",
                  any("2 places" in n for n in P.describe(f"portrait:{twice}")["notes"]))
        t = "portrait:isaac"
        d = P.describe(t)
        path = os.path.join(tmp, d["file"])
        check(f"{game} {t}: 16 colours from its own picture", len(d["colours"]) == 16
              and path.endswith(os.path.join("ui", "icons", "isaac.png")))
        check(f"{game}: the Images page sends a portrait to portrait:", im.info("ui/icons/isaac.png")["colours_target"] == t)
        slots_match(game, "a portrait", P, t)
        before, meta = read(path), png_meta(path)
        cols = [tuple(c) for c in d["colours"]]
        new = [list(c) for c in cols]
        new[3] = [17, 33, 250]
        with fsio.transaction(tmp, hist, "colours"):
            P.set_colours(t, new)
        got = [tuple(c) for c in P.colours(t)]
        check(f"{game} {t}: the new colour is written, the rest exactly", got[3] == palettes.snap((17, 33, 250))
              and got[:3] + got[4:] == cols[:3] + cols[4:])
        check(f"{game} {t}: only the palette chunk changed", png_meta(path) == meta)
        icons = os.path.join(tmp, "icons-build")
        shutil.copytree(os.path.dirname(path), icons)
        bank = next((n for n in sorted(os.listdir(icons)) if n == "icons.tsv"), None)
        ours = build(os.path.join(icons, bank), "icons.icons4", icons) if bank else None
        if ours is None:
            print(f"skip {game}: ags-graphics isn't built, or the bank wasn't")
        else:
            stock_dir = os.path.join(tmp, "icons-stock")
            shutil.copytree(os.path.join(source, gfx, "ui", "icons"), stock_dir,
                            ignore=shutil.ignore_patterns("*.icons4", "*.d"))
            stock = build(os.path.join(stock_dir, bank), "icons.icons4", stock_dir)
            c = palettes.snap((17, 33, 250))
            want = ((c[0] >> 3) | (c[1] >> 3) << 5 | (c[2] >> 3) << 10).to_bytes(2, "little")
            diff = [i for i in range(len(ours)) if ours[i] != stock[i]] if len(ours) == len(stock) else None
            check(f"{game}: the build packs the portrait's new colour (ags-graphics, icons.icons4)",
                  diff and len(diff) <= 2 and ours[diff[0] & ~1:(diff[0] & ~1) + 2] == want, diff)
            check(f"{game}: the stock portraits build as the checkout has them",
                  stock == read(os.path.join(source, gfx, "ui", "icons", "icons.icons4")))
        fsio.undo_last(hist, tmp)
        check(f"{game} {t}: Undo puts the portrait back byte for byte", read(path) == before)
        refused(f"{game}: a portrait that isn't one is refused", lambda: P.describe("portrait:nobody"))

        # An animation's pictures: their colours are the first's, and kept alike.
        run = None
        for name in sorted(os.listdir(os.path.join(tmp, gfx, "battle_effects"))):
            if name.endswith("_01.png"):
                first = name[:-7] + "_00.png"
                if battlepal.colours_target(tmp, "battle_effects/" + name)[0] == "image:battle_effects/" + first:
                    run = first
                    break
        check(f"{game}: an animation's later pictures go to its first picture's colours", run, run)
        if run:
            t = "image:battle_effects/" + run
            first = os.path.join(tmp, gfx, "battle_effects", run)
            others = battlepal.run_siblings(first)
            before = {p: read(p) for p in [first] + others}
            d = P.describe(t)
            check(f"{game} {t}: says the animation's pictures share them", any("first of" in n for n in d["notes"]))
            new = [list(c) for c in d["colours"]]
            new[1] = [248, 0, 248] if new[1] != [248, 0, 248] else [0, 248, 0]
            with fsio.transaction(tmp, hist, "colours"):
                P.set_colours(t, new)
            pal = [tuple(c) for c in P.colours(t)]
            check(f"{game} {t}: the other pictures keep the same colours",
                  all([tuple(x) for x in zip(*[iter(Image.open(p).getpalette())] * 3)] == pal for p in others))
            check(f"{game} {t}: and only their palette chunks changed",
                  all(png_meta(p) == [(k, v) for k, v in images._chunks(before[p]) if k != b"PLTE"] for p in others))
            gb = build(first, "run.gbapal", tmp)
            if gb is not None:
                c = palettes.snap(new[1])
                want = (c[0] >> 3) | (c[1] >> 3) << 5 | (c[2] >> 3) << 10
                check(f"{game}: the build reads the animation's new colour (ags-graphics, {run[:-4]}.gbapal)",
                      int.from_bytes(gb[2:4], "little") == want)
            fsio.undo_last(hist, tmp)
            check(f"{game} {t}: Undo puts every picture back byte for byte", all(read(p) == b for p, b in before.items()))
        nopal = next((n for n in sorted(os.listdir(os.path.join(tmp, gfx, "battle_effects")))
                      if n.endswith(".png") and battlepal.colours_target(tmp, "battle_effects/" + n)[0] is None), None)
        check(f"{game}: a picture built without colours of its own says they're kept elsewhere ({nopal})",
              nopal and im.info("battle_effects/" + nopal)["colours_why"])
        bgs = os.path.join(tmp, gfx, "battle_backgrounds")
        bg = next(("battle_backgrounds/" + n for n in sorted(os.listdir(bgs)) if n.endswith(".png")), None)
        check(f"{game}: a battle background keeps its own colours ({bg})",
              bg and im.info(bg)["colours_target"] == "image:" + bg)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


check("the real source is untouched", same_source())
print("all ok" if not failed else f"{failed} failed")
sys.exit(1 if failed else 0)
