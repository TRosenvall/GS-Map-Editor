"""Sharing a mod's source and bringing it in (gsmap/modshare.py), on small git
repositories made for the test: a round trip gives the same files, another game
or another version of the game source is refused, a hostile file writes
nothing, files both modders changed wait for agreement, and Undo puts
everything back. Needs only git; no game source is read or written.

Run: python3 tests/modshare.py
"""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from gsmap import fsio, layout, modshare  # noqa: E402

failed = 0


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


def refused(what, fn, words=None):
    try:
        fn()
        check(what, False, "not refused")
    except modshare.Refused as e:
        check(what, words is None or words in str(e), str(e))


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, check=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def write(root, rel, data):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data.encode() if isinstance(data, str) else data)


def tree(root, under="games"):
    """{path: sha1} of the regular files under `under`."""
    out = {}
    for folder, dirs, names in os.walk(os.path.join(root, under)):
        for n in names:
            p = os.path.join(folder, n)
            if os.path.isfile(p) and not os.path.islink(p):
                out[os.path.relpath(p, root)] = hashlib.sha1(open(p, "rb").read()).hexdigest()
    return out


def zip_of(manifest, files, links=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(modshare.MANIFEST, json.dumps(manifest))
        for name, data in files.items():
            z.writestr(name, data)
        for name in links:
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            z.writestr(info, "/etc/hosts")
    return buf.getvalue()


def entry(rel, data):
    return {"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


layout.select("tbs")
work = tempfile.mkdtemp(prefix="gsmap-modshare-")
try:
    # The original game source: two games, files outside them, a picture.
    origin = os.path.join(work, "origin")
    os.makedirs(origin)
    git(origin, "init", "-q", "-b", "main")
    write(origin, "Makefile", "all:\n")
    write(origin, "games/tbs/src/a.tsv", "x\ty\n1\t2\n")
    write(origin, "games/tbs/src/c.tsv", "to be deleted\n")
    write(origin, "games/tbs/src/d.tsv", "both change this\n")
    write(origin, "games/tbs/src/game/main_routine.c", "void f(void) {}\n")
    write(origin, "games/tbs/src/graphics/pic.png", bytes(range(256)) * 4)
    write(origin, "games/tla/src/x.tsv", "other game\n")
    write(origin, ".gitignore", "out/\n")
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "base")
    base = git(origin, "rev-parse", "HEAD")

    # The sharer: a branch with a commit of their own, then uncommitted work.
    sharer = os.path.join(work, "sharer")
    git(work, "clone", "-q", origin, sharer)
    write(sharer, "games/tbs/src/graphics/pic.png", bytes(range(255, -1, -1)) * 4)
    git(sharer, "commit", "-q", "-am", "a picture")
    write(sharer, "games/tbs/src/a.tsv", "x\ty\n1\t3\n")
    write(sharer, "games/tbs/src/game/main_routine.c", "#include \"../mod/mod_hook.h\"\nvoid f(void) {}\n")
    write(sharer, "games/tbs/src/new/place/e.tsv", "a new place\n")
    write(sharer, "games/tbs/src/mod/overrides.json", '{"version": 1, "tables": {}}\n')
    write(sharer, "games/tbs/src/mod/mod.c", "/* generated */\n")
    write(sharer, "games/tbs/src/d.tsv", "the sharer's version\n")
    os.remove(os.path.join(sharer, "games/tbs/src/c.tsv"))
    write(sharer, "Makefile", "all: changed\n")                       # outside the game: left out
    write(sharer, "games/tla/src/x.tsv", "changed too\n")              # the other game: left out
    write(sharer, "games/tbs/game.gba", b"\0" * 64)                    # a ROM: left out
    write(sharer, "out/tbs-en/tbs-en.gba", b"\0" * 64)                 # a build: ignored
    os.symlink("/etc/hosts", os.path.join(sharer, "games/tbs/src/link.tsv"))  # a link: left out

    found = modshare.changes(sharer, base)
    want = ["games/tbs/src/a.tsv", "games/tbs/src/d.tsv", "games/tbs/src/game/main_routine.c",
            "games/tbs/src/graphics/pic.png", "games/tbs/src/mod/mod.c", "games/tbs/src/mod/overrides.json",
            "games/tbs/src/new/place/e.tsv"]
    check("what the mod changed: committed and uncommitted, the mod folder, new folders", found["files"] == want,
          found["files"])
    check("a deleted file is listed as deleted", found["removed"] == ["games/tbs/src/c.tsv"], found["removed"])
    left = {e["path"]: e["why"] for e in found["left_out"]}
    check("outside the game's folder, the other game, a ROM and a link are left out",
          left == {"Makefile": "elsewhere", "games/tla/src/x.tsv": "elsewhere", "games/tbs/game.gba": "build",
                   "games/tbs/src/link.tsv": "link"}, left)

    out = os.path.join(work, "Exports", "my-mod-source.zip")
    r = modshare.export(sharer, base, out, "My mod", "Someone", "Changes things")
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
    check("the shared file holds the manifest and the changed files, nothing else",
          names == {modshare.MANIFEST} | {modshare.PREFIX + p for p in want}, sorted(names))
    data = open(out, "rb").read()
    manifest, files = modshare.read(data)
    check("the manifest names the game, the base commit and the editor",
          (manifest["game"], manifest["base"], manifest["editor"], manifest["format"]) == ("tbs", base, modshare.EDITOR, 1))

    # ---- round trip: a fresh copy at the same base, brought in, then undone
    fresh = os.path.join(work, "fresh")
    git(work, "clone", "-q", origin, fresh)
    history = os.path.join(work, "history-fresh")
    before = tree(fresh)
    p = modshare.plan(fresh, base, manifest, files)
    kinds = {c["path"]: c["change"] for c in p["changes"]}
    check("the plan: new files added, unchanged ones updated, the deleted one removed",
          kinds == {"games/tbs/src/a.tsv": "update", "games/tbs/src/d.tsv": "update",
                    "games/tbs/src/game/main_routine.c": "update", "games/tbs/src/graphics/pic.png": "update",
                    "games/tbs/src/mod/mod.c": "add", "games/tbs/src/mod/overrides.json": "add",
                    "games/tbs/src/new/place/e.tsv": "add", "games/tbs/src/c.tsv": "remove"}, kinds)
    check("the plan carries the mod's name and author", (p["name"], p["author"]) == ("My mod", "Someone"))
    with fsio.transaction(fresh, history, "bringing in a mod"):
        modshare.apply(fresh, base, manifest, files)
    shared = {k: v for k, v in tree(sharer).items() if k.startswith("games/tbs/") and k not in left}
    got = {k: v for k, v in tree(fresh).items() if k.startswith("games/tbs/")}
    check("round trip: the fresh copy's game folder is the sharer's, file for file", got == shared,
          sorted(set(got.items()) ^ set(shared.items())))
    check("round trip: the other game and files outside it are untouched",
          tree(fresh, "games/tla") == {k: v for k, v in before.items() if k.startswith("games/tla")}
          and open(os.path.join(fresh, "Makefile")).read() == "all:\n")
    again = modshare.plan(fresh, base, manifest, files)
    check("brought in twice: everything is already the same",
          all(c["change"] == "same" for c in again["changes"]), again["changes"])
    label = fsio.undo_last(history, fresh)
    check("Undo takes the whole mod back in one step", label == "bringing in a mod" and tree(fresh) == before,
          sorted(set(tree(fresh).items()) ^ set(before.items())))
    check("after Undo, git sees the copy as it was", git(fresh, "status", "--porcelain") == "",
          git(fresh, "status", "--porcelain"))
    check("after Undo, no empty folder is left where it made new ones",
          not os.path.exists(os.path.join(fresh, "games/tbs/src/new"))
          and not os.path.exists(os.path.join(fresh, "games/tbs/src/mod"))
          and os.path.isdir(os.path.join(fresh, "games/tbs/src/game")))
    fsio.redo_last(history, fresh)
    check("Redo brings it back", {k: v for k, v in tree(fresh).items() if k.startswith("games/tbs/")} == shared)

    # ---- files both modders changed
    mine = os.path.join(work, "mine")
    git(work, "clone", "-q", origin, mine)
    write(mine, "games/tbs/src/d.tsv", "my own version\n")
    hist_mine = os.path.join(work, "history-mine")
    p = modshare.plan(mine, base, manifest, files)
    check("a file both changed is marked, not silently replaced",
          {c["path"]: c["change"] for c in p["changes"]}["games/tbs/src/d.tsv"] == "replace")
    snapshot = tree(mine)

    def without_agreement():
        with fsio.transaction(mine, hist_mine, "bringing in a mod"):
            modshare.apply(mine, base, manifest, files)
    refused("without agreement, it's refused", without_agreement, "same files")
    check("a refused bring-in writes nothing", tree(mine) == snapshot)
    with fsio.transaction(mine, hist_mine, "bringing in a mod"):
        modshare.apply(mine, base, manifest, files, replace=True)
    check("with agreement, theirs replaces mine",
          open(os.path.join(mine, "games/tbs/src/d.tsv")).read() == "the sharer's version\n")
    fsio.undo_last(hist_mine, mine)
    check("and Undo brings mine back", tree(mine) == snapshot)

    # ---- another game, another version of the game source
    refused("a mod for the other game is refused, with what to do",
            lambda: modshare.plan(fresh, base, dict(manifest, game="tla"), {}), "Switch games")
    newer = os.path.join(work, "newer")
    git(work, "clone", "-q", origin, newer)
    write(newer, "games/tbs/src/a.tsv", "upstream moved on\n")
    git(newer, "commit", "-q", "-am", "upstream")
    newer_base = git(newer, "rev-parse", "HEAD")
    refused("made on an older version than yours: refused, saying so",
            lambda: modshare.plan(newer, newer_base, manifest, files), "older version")
    refused("made on a version you don't have: refused, saying to update",
            lambda: modshare.plan(fresh, base, dict(manifest, base="1" * 40), files), "newer version")
    refused("no base commit known: refused", lambda: modshare.plan(fresh, None, manifest, files))
    refused("the sharer's own base must be known to share", lambda: modshare.changes(sharer, "2" * 40))

    # ---- hostile or damaged files write nothing
    hostile = os.path.join(work, "hostile")
    git(work, "clone", "-q", origin, hostile)
    clean = tree(hostile)
    good = b"fine\n"

    def bad(what, rel, extra=None, links=(), words=None, manifest_extra=None):
        m = {"format": 1, "game": "tbs", "base": base, "files": [entry(rel, good)], "removed": [],
             **(manifest_extra or {})}
        blob = zip_of(m, {modshare.PREFIX + rel: good, **(extra or {})}, links)

        def go():
            mm, ff = modshare.read(blob)
            with fsio.transaction(hostile, None):
                modshare.apply(hostile, base, mm, ff)
        refused(what, go, words)

    bad("a path with .. is refused", "games/tbs/../../evil.txt")
    bad("an absolute path is refused", "/tmp/evil.txt")
    bad("a path outside the game's folder is refused", "Makefile")
    bad("another game's files under this game's name are refused", "games/tla/src/x.tsv", words="isn't allowed")
    bad("a whole mod for the other game is refused while this one is open", "games/tla/src/x.tsv",
        manifest_extra={"game": "tla"}, words="Switch games")
    bad("a ROM is refused", "games/tbs/mod.gba")
    bad("the git folder is refused", "games/tbs/.git/config")
    bad("the editor's journal is refused", f"games/tbs/{fsio.JOURNAL}/list.json")
    bad("a backslash path is refused", "games/tbs\\..\\..\\evil.txt")
    bad("a link inside the zip is refused", "games/tbs/src/ok.tsv", links=["files/games/tbs/src/l.tsv"])
    bad("a file the manifest doesn't list is refused", "games/tbs/src/ok.tsv",
        extra={"files/games/tbs/src/extra.tsv": b"x"})
    bad("a file whose contents don't match the manifest is refused", "games/tbs/src/ok.tsv",
        manifest_extra={"files": [entry("games/tbs/src/ok.tsv", b"other")]})
    bad("a manifest from a newer editor is refused", "games/tbs/src/ok.tsv", manifest_extra={"format": 99},
        words="newer version of the editor")
    bad("a deletion outside the game's folder is refused", "games/tbs/src/ok.tsv",
        manifest_extra={"removed": ["../outside.txt"]})
    refused("not a zip at all is refused", lambda: modshare.read(b"PK\x03\x04 not really"))
    refused("a file that's too big is refused", lambda: modshare.read(b"\0" * (modshare.MAX_ZIP + 1)), "too big")
    # Two names that are one file on a Mac.
    m = {"format": 1, "game": "tbs", "base": base, "removed": [],
         "files": [entry("games/tbs/src/A.tsv", good), entry("games/tbs/src/a.tsv", good)]}
    refused("two names for one file are refused",
            lambda: modshare.read(zip_of(m, {"files/games/tbs/src/A.tsv": good, "files/games/tbs/src/a.tsv": good})))
    # A folder in the copy that's a link to elsewhere: writing through it would leave the copy.
    outside = os.path.join(work, "outside")
    os.makedirs(outside)
    os.symlink(outside, os.path.join(hostile, "games/tbs/src/linked"))
    bad("writing through a linked folder is refused", "games/tbs/src/linked/evil.tsv")
    os.symlink("/etc/hosts", os.path.join(hostile, "games/tbs/src/hosts.tsv"))
    bad("writing over a link is refused", "games/tbs/src/hosts.tsv")
    os.remove(os.path.join(hostile, "games/tbs/src/linked"))
    os.remove(os.path.join(hostile, "games/tbs/src/hosts.tsv"))
    check("nothing hostile wrote anything, inside the copy or out",
          tree(hostile) == clean and os.listdir(outside) == [] and not os.path.exists(os.path.join(work, "evil.txt"))
          and not os.path.exists("/tmp/evil.txt"))
    check("no journal was left behind", not os.path.exists(os.path.join(hostile, fsio.JOURNAL)))

    # ---- nothing to share
    plain = os.path.join(work, "plain")
    git(work, "clone", "-q", origin, plain)
    refused("a mod that changes nothing has nothing to share",
            lambda: modshare.export(plain, base, os.path.join(work, "x.zip")), "nothing to share")
finally:
    shutil.rmtree(work, ignore_errors=True)

print("\nall passed" if not failed else f"\n{failed} failed")
sys.exit(1 if failed else 0)
