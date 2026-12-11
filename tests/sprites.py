"""The Sprites page's reading and writing (gsmap/sprites.py), on a copy of a
checkout's sprite folder: a picture saved and brought back changes nothing,
art drawn bigger comes back exactly, written strips keep the game's format,
colours swap, and wrong pictures are refused.

Run: python3 tests/sprites.py ALCHEMY_ROOT
"""

import io
import os
import shutil
import struct
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PIL import Image  # noqa: E402

from gsmap import fsio, layout, modgen, sprites  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy-port")
failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def chunks(path):
    data, i, out = open(path, "rb").read(), 8, []
    while i < len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        out.append((kind.decode(), n))
        i += 12 + n
    return out


def png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


for game in layout.games(source):
    layout.select(game)
    tmp = tempfile.mkdtemp(prefix="gsmap-sprites-")
    try:
        folder = os.path.join(tmp, layout.SPRITE_PICTURE_DIR)
        os.makedirs(folder)
        here = os.path.join(source, layout.SPRITE_PICTURE_DIR)
        for name in os.listdir(here):
            if name.endswith((".tsv", ".png")):
                shutil.copy(os.path.join(here, name), folder)
        sp = sprites.Sprites(tmp)
        listed = sp.summary()
        check(f"{game}: sprites with pictures are listed", len(listed) > 200, len(listed))
        check(f"{game}: the shared palette has 224 colours", len(sp.palette()) == 224, len(sp.palette()))
        mine = next(s for s in listed if s["own"] and not s["shared"] and 4 <= s["frames"] <= 40)
        sid, path = mine["id"], sprites.strip_path(tmp, mine["strip"])
        before = open(path, "rb").read()
        original = list(Image.open(path).getdata())

        saved = sp.sheet_png(sid)
        out, report = sp.fit(sid, saved)
        check(f"{game}: a saved picture brought back is the same colour numbers",
              list(out.getdata()) == original and report["closeness"] == 0, report)
        for k in (2, 3):
            big = Image.open(io.BytesIO(saved))
            big = big.resize((big.width * k, big.height * k), Image.NEAREST)
            out, report = sp.fit(sid, png(big))
            check(f"{game}: art drawn {k} times bigger comes back exactly",
                  list(out.getdata()) == original and report["scale"] == k, report)

        with fsio.transaction(tmp):
            sp.replace(sid, saved)
        check(f"{game}: a written strip is an 8-bit PNG of 224 colours and nothing else",
              [c for c, _ in chunks(path)] == ["IHDR", "PLTE", "IDAT", "IEND"] and dict(chunks(path))["PLTE"] == 672
              and Image.open(path).mode == "P", chunks(path))
        check(f"{game}: its colour numbers are unchanged", list(Image.open(path).getdata()) == original)
        check(f"{game}: its palette is the shared one", Image.open(path).getpalette()[:672] ==
              [v for c in sp.palette() for v in c])

        used = sp.colours_used(sid)
        a = max(used, key=used.get)
        b = next(c for c in range(1, 224) if c not in used)
        with fsio.transaction(tmp):
            sp.recolour(sid, {a: b})
        after = sp.colours_used(sid)
        check(f"{game}: swapping a colour moves its pixels to the new one", a not in after and after.get(b) == used[a],
              (used.get(a), after.get(b)))
        try:
            sp.recolour(sid, {a: 0})
            check(f"{game}: transparency can't be swapped in", False)
        except ValueError:
            check(f"{game}: transparency can't be swapped in", True)

        wrong = Image.new("RGBA", (mine["width"] + 3, mine["height"]), (255, 0, 0, 255))
        try:
            sp.fit(sid, png(wrong))
            check(f"{game}: a picture of the wrong size is refused", False)
        except ValueError as e:
            check(f"{game}: a picture of the wrong size is refused, saying the size", f"{mine['width']}×" in str(e), e)
        try:
            sp.fit(sid, b"not a picture")
            check(f"{game}: something that isn't a picture is refused", False)
        except ValueError:
            check(f"{game}: something that isn't a picture is refused", True)

        clear = Image.new("RGBA", (mine["width"], mine["height"] * mine["frames"]), (0, 0, 0, 0))
        out, _ = sp.fit(sid, png(clear))
        check(f"{game}: transparent pixels are colour 0", set(out.getdata()) == {0})

        exported = sp.export(sid, os.path.join(tmp, "exports"))
        check(f"{game}: saving the pictures writes a PNG named after the strip",
              os.path.basename(exported) == mine["strip"].lower() + ".png"
              and Image.open(exported).size == Image.open(path).size)

        shared = next((s for s in listed if s["shared"]), None)
        if shared:
            check(f"{game}: a strip several sprites draw with names them all", len(sp.info(shared["id"])["users"]) > 1)

        # ---- animations: every table reads and writes back byte for byte
        tables = [n for n in os.listdir(folder) if n.endswith(".tsv") and "." not in n[:-4]]
        same, read = 0, 0
        for name in tables:
            path_ = os.path.join(folder, name)
            try:
                anims = sprites.read_animations(path_)
            except ValueError:
                continue
            read += 1
            header = tuple(open(path_).readline().rstrip("\n").split("\t"))
            same += sprites._animation_text(anims, header) == open(path_).read()
        check(f"{game}: every animation table writes back byte for byte", read > 300 and same == read, (same, read))
        owner = next(s for s in listed if s["own"] and sp.animations(s["id"]).get("users") == [s["name"]]
                     and sp.animations(s["id"]).get("animations"))
        got = sp.animations(owner["id"])
        anims = [list(a) for a in got["animations"]]
        anim_path = os.path.join(tmp, got["file"])
        before_anims = open(anim_path).read()
        anims.append([{"command": "picture", "value": "0", "ticks": "30"}, {"command": "loop", "value": "", "ticks": ""}])
        with fsio.transaction(tmp):
            sp.save_animations(owner["id"], anims)
        check(f"{game}: an added animation is saved after the others",
              sprites.read_animations(anim_path)[-1][0] == {"command": "picture", "value": "0", "ticks": "30"}
              and open(anim_path).read().startswith(before_anims))
        for bad, why in (([[{"command": "picture", "value": "999", "ticks": "8"}]], "picture"),
                         ([[{"command": "jump", "value": "0", "ticks": ""}]], "jump"),
                         ([[{"command": "play", "value": "50", "ticks": ""}]], "play"),
                         ([[{"command": "wait", "value": "", "ticks": "300"}]], "255"),
                         ([[{"command": "dance", "value": "", "ticks": ""}]], "unknown"),
                         ([], "none")):
            try:
                sp.save_animations(owner["id"], bad)
                check(f"{game}: animations the build would refuse are refused ({why})", False)
            except ValueError:
                check(f"{game}: animations the build would refuse are refused ({why})", True)
        with fsio.transaction(tmp):
            sp.save_animations(owner["id"], got["animations"])
        check(f"{game}: saving the animations as they were gives the file back", open(anim_path).read() == before_anims)

        # ---- one picture, and pictures added at the end
        info = sp.info(sid)
        w, fh, frames = info["width"], info["height"], info["frames"]
        with Image.open(path) as im:
            im.load()
            strip_before = im.copy()
        one = Image.open(io.BytesIO(sp.frame_png(sid, 0)))
        with fsio.transaction(tmp):
            sp.replace(sid, png(one.resize((w * 2, fh * 2), Image.NEAREST)), frame=1)
        now_ = Image.open(path)
        check(f"{game}: a picture brought in for picture 1 replaces only it",
              list(now_.crop((0, fh, w, 2 * fh)).getdata()) == list(strip_before.crop((0, 0, w, fh)).getdata())
              and list(now_.crop((0, 2 * fh, w, frames * fh)).getdata()) ==
              list(strip_before.crop((0, 2 * fh, w, frames * fh)).getdata())
              and now_.size == strip_before.size)
        try:
            sp.fit(sid, png(one), frame=frames)
            check(f"{game}: a picture for a number the sprite hasn't is refused", False)
        except ValueError:
            check(f"{game}: a picture for a number the sprite hasn't is refused", True)
        with fsio.transaction(tmp):
            n = sp.add_picture(sid, 0)
        check(f"{game}: a copied picture goes after the last", n == frames and sp.info(sid)["frames"] == frames + 1
              and list(Image.open(path).crop((0, frames * fh, w, (frames + 1) * fh)).getdata()) ==
              list(strip_before.crop((0, 0, w, fh)).getdata()))
        with fsio.transaction(tmp):
            sp.remove_last_picture(sid)
        check(f"{game}: the added picture can be taken away again", sp.info(sid)["frames"] == frames)
        taller = Image.open(io.BytesIO(sp.sheet_png(sid)))
        grown = Image.new("RGBA", (w, fh * (frames + 2)), (0, 0, 0, 0))
        grown.paste(taller, (0, 0))
        grown.paste(one, (0, frames * fh))
        with fsio.transaction(tmp):
            r = sp.replace(sid, png(grown))
        check(f"{game}: a strip with two more pictures under it adds them", r["added"] == 2
              and sp.info(sid)["frames"] == frames + 2, r)
        used_last = any(rw["command"] == "picture" and rw["value"] == str(frames - 1)
                        for rows in (sp.animations(sid).get("animations") or []) for rw in rows)
        with fsio.transaction(tmp):
            sp.remove_last_picture(sid)
            sp.remove_last_picture(sid)
        check(f"{game}: and they can be taken away", sp.info(sid)["frames"] == frames)
        if used_last and sp.animations(sid)["owner"] in sp.info(sid)["users"]:
            try:
                sp.remove_last_picture(sid)
                check(f"{game}: a picture an animation shows can't be taken away", False)
            except ValueError:
                check(f"{game}: a picture an animation shows can't be taken away", True)
        with fsio.transaction(tmp):
            sprites._write_strip(path, strip_before, len(sp.palette()))  # the colour numbers exactly
        check(f"{game}: the strip is back as it was", list(Image.open(path).getdata()) == list(strip_before.getdata()))

        # A sprite whose animations number its pictures through a list.
        listed = next((s for s in listed if sp.animations(s["id"]).get("pictures")
                       and sp.animations(s["id"])["owner"] == s["strip"]), None)
        if listed:
            lid = listed["id"]
            lpath = os.path.join(folder, listed["strip"].lower() + ".pictures.tsv")
            list_before = open(lpath).read()
            count = len(sp.animations(lid)["pictures"])
            with fsio.transaction(tmp):
                n = sp.add_picture(lid, 0)
            got_list = sp.animations(lid)["pictures"]
            check(f"{game}: a picture added to a listed sprite is named at the list's end",
                  n == count and got_list[-1] == str(listed["frames"]), (n, count, got_list[-3:]))
            with fsio.transaction(tmp):
                sp.remove_last_picture(lid)
            check(f"{game}: taking it away puts the list back", open(lpath).read() == list_before)

        # ---- an animation as a GIF
        gif = Image.open(io.BytesIO(sp.animation_gif(owner["id"], 0)))
        shown_, repeats = sprites.play(sp.animations(owner["id"])["animations"], 0)
        check(f"{game}: an animation saves as a GIF of its pictures, three times bigger",
              gif.format == "GIF" and gif.size == (owner["width"] * 3, owner["height"] * 3)
              and getattr(gif, "n_frames", 1) == len(shown_), (gif.size, getattr(gif, "n_frames", 1), len(shown_)))
        total = 0
        for k in range(getattr(gif, "n_frames", 1)):
            gif.seek(k)
            total += gif.info.get("duration", 0)
        ticks = sum(t for _, t in shown_)
        check(f"{game}: the GIF runs as long as the game plays it", abs(total - ticks * 1000 / 60) <= 20,
              (total, ticks))

        # ---- a new sprite, where the game has free rows (The Broken Seal)
        slots = sp.free_slots()
        if game == "tbs":
            check("tbs: the game's empty rows are free for new sprites", len(slots) > 100, len(slots))
            os.makedirs(os.path.join(tmp, layout.MOD), exist_ok=True)
            table_before = open(os.path.join(folder, "sprites.tsv")).read()
            with fsio.transaction(tmp):
                new_id = sp.new_sprite(sid, "Test Sprite")
            fresh = sprites.Sprites(tmp)
            got = fresh.info(new_id)
            check("tbs: a new sprite takes the first free row", new_id == slots[0]["id"], new_id)
            check("tbs: it has its own pictures, a copy of the template's",
                  got["users"] == [got["name"]] and list(Image.open(os.path.join(tmp, got["file"])).getdata()) ==
                  list(Image.open(path).getdata()))
            check("tbs: it has its own animations", fresh.animations(new_id)["owner"] == got["name"]
                  and fresh.animations(new_id)["animations"] == sp.animations(sid)["animations"])
            check("tbs: it carries the name it was given", fresh.labels().get(new_id) == "Test Sprite")
            check("tbs: the layout places it last", open(os.path.join(folder, "layout.tsv")).read().rstrip("\n")
                  .split("\n")[-1].split("\t")[0] == got["name"])
            lines_now = open(os.path.join(folder, "sprites.tsv")).read().split("\n")
            changed = [i for i, (a_, b_) in enumerate(zip(table_before.split("\n"), lines_now)) if a_ != b_]
            check("tbs: only its own row of the sprite table changes", changed == [new_id + 1], changed)
            try:
                sp.new_sprite(sid, "  ")
                check("tbs: a new sprite needs a name", False)
            except ValueError:
                check("tbs: a new sprite needs a name", True)
        else:
            check(f"{game}: no free rows", slots == [])
            check(f"{game}: without the game's sprite lookup to hook, no new sprites", not sp.can_add())
            if modgen.sprite_hook(source) is None:
                print('skip tla new sprites: this checkout looks sprites up another way')
            else:
                # The Lost Age: new sprites are rows after the last, read through the mod's hook.
                for rel in (layout.SPRITE_HOOK[0], layout.SPRITE_NAMES, layout.hook_file(source),
                            f"{layout.GAME_DIR}/ld_script.ld"):
                    os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
                    shutil.copy(os.path.join(source, rel), os.path.join(tmp, rel))
                sp = sprites.Sprites(tmp)
                check(f"{game}: with it, new sprites go after the last row", sp.can_add() and sp.appends())
                stock_rows = len(sp.rows)
                template = next((s for s in sp.rows if s["animations"] == s["name"] and s["pictures"] == s["name"]
                                 and os.path.exists(os.path.join(folder, s["name"].lower() + ".animations.tsv"))), None)
                table_before = open(os.path.join(folder, "sprites.tsv")).read()
                lookup = os.path.join(tmp, layout.SPRITE_HOOK[0])
                lookup_before = open(lookup).read()
                with fsio.transaction(tmp):
                    new_id = sp.new_sprite(template["id"], "Test Sprite")
                fresh = sprites.Sprites(tmp)
                got = fresh.info(new_id)
                check(f"{game}: a new sprite is the row after the last", new_id == stock_rows
                      and len(fresh.rows) == stock_rows + 1, new_id)
                table_now = open(os.path.join(folder, "sprites.tsv")).read()
                check(f"{game}: the table's rows before it are untouched", table_now.startswith(table_before)
                      and table_now.count("\n") == table_before.count("\n") + 1)
                check(f"{game}: it has its own pictures and animations, copies of the template's",
                      got["users"] == [got["name"]] and fresh.animations(new_id)["owner"] == got["name"]
                      and fresh.animations(new_id)["animations"] == sp.animations(template["id"])["animations"]
                      and open(os.path.join(tmp, got["file"]), "rb").read()
                      == open(sprites.strip_path(tmp, template["name"]), "rb").read())
                check(f"{game}: and its list of which animation each number plays",
                      fresh.animations(new_id)["numbers"] == sp.animations(template["id"])["numbers"] is not None)
                check(f"{game}: it carries the name it was given", fresh.labels().get(new_id) == "Test Sprite")
                check(f"{game}: no layout file is made", not os.path.exists(os.path.join(folder, "layout.tsv")))
                check(f"{game}: the game's code isn't touched by making it", open(lookup).read() == lookup_before)
                from gsmap import modgen  # noqa: E402

                class NoScenes:
                    scenes = []
                check(f"{game}: the mod knows it adds one row", modgen.sprite_rows(tmp) == (stock_rows, stock_rows + 1),
                      modgen.sprite_rows(tmp))
                modgen.generate(tmp, NoScenes(), modgen.Overrides(tmp))
                config = open(os.path.join(tmp, layout.MOD, "mod_config.h")).read()
                check(f"{game}: the mod is on and reads its rows", "\n#define GSMOD 1\n" in config
                      and f"\n#define GSMOD_SPRITE_ROWS {stock_rows + 1} " in config, config)
                hooked = open(lookup).read()
                check(f"{game}: the sprite lookup is hooked at its one line, with the mod's header",
                      hooked.replace(modgen.HOOK_INCLUDE, "", 1)
                      == lookup_before.replace(layout.SPRITE_HOOK[1], layout.SPRITE_HOOK[2], 1)
                      and layout.SPRITE_HOOK[1] not in hooked)
                modgen.generate(tmp, NoScenes(), modgen.Overrides(tmp))
                check(f"{game}: generating again changes nothing", open(lookup).read() == hooked)
                check(f"{game}: its header compiles the hook to the game's own count without GSMOD",
                      "#define MOD_SPRITE_COUNT(stock) (stock)" in open(os.path.join(tmp, layout.MOD, "mod_hook.h")).read())
                try:
                    sp.new_sprite(template["id"], "  ")
                    check(f"{game}: a new sprite needs a name", False)
                except ValueError:
                    check(f"{game}: a new sprite needs a name", True)
                room = sprites.Sprites(source).bank_room(template)
                if room:
                    check(f"{game}: the room a copy needs is read from the last build", 20 < room[0] < room[1], room)

        # Back as it was, byte for byte, through the same writer.
        with fsio.transaction(tmp):
            sp.recolour(sid, {b: a})
        check(f"{game}: swapping back gives the original colour numbers", list(Image.open(path).getdata()) == original)
        check(f"{game}: the strip read before any change is untouched in the checkout",
              open(os.path.join(here, os.path.basename(path)), "rb").read() == before)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
