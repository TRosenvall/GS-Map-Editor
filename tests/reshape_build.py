"""Vale made bigger on the left and at the top, built: the scene code the
editor rewrote compiles, and a table edit pointing at a script still points
at that script after the rebuild moved it (modgen.reconcile).

Slow (several builds of The Broken Seal); needs the game's tools built.
Works on a copy: the output folder, the tools, the scene sources, Vale and
the files the mod writes are real copies, the rest linked.

Run: python3 tests/reshape_build.py ALCHEMY_ROOT
"""

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from copies import mirror, untouched  # noqa: E402

from gsmap import fsio, layout, modgen, reshape  # noqa: E402
from gsmap import setup as setupmod  # noqa: E402
from gsmap.project import Project  # noqa: E402
from gsmap.scenes import Scenes  # noqa: E402

source = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/gs_project/alchemy")
failed = 0
same_source = untouched(source)


def check(what, ok, info=""):
    global failed
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info and not ok else ""))
    failed += not ok


layout.select("tbs")
env = setupmod.build_env()
root = tempfile.mkdtemp(prefix="gsmap-reshape-build-")


def make():
    p = subprocess.run(["make", f"-j{layout.build_jobs()}", "tbs-en"], cwd=root, env=env, capture_output=True,
                       text=True)
    if p.returncode:
        print("\n".join(line for line in (p.stdout + p.stderr).split("\n") if "error" in line.lower())[:3000])
    return p.returncode


def build():
    """As the editor's Build: mod.c, make, mod.c from what was built, make again if it changed."""
    modgen.generate(root, Scenes(root), modgen.Overrides(root))
    if make():
        return 1
    path = os.path.join(root, layout.MOD, "mod.c")
    before = open(path, encoding="utf-8").read()
    modgen.generate(root, Scenes(root), modgen.Overrides(root))
    return make() if open(path, encoding="utf-8").read() != before else 0


try:
    keep = ["games/tbs/src/scene", "games/tbs/src/map/vale", "games/tbs/src/system", "games/tbs/src/game", "games/tbs/src/mod",
            "games/tbs/ld_script.ld", "tools"]
    mirror(source, root, [k for k in keep if os.path.exists(os.path.join(source, k))])
    os.makedirs(os.path.join(root, layout.MOD), exist_ok=True)
    os.unlink(os.path.join(root, "out"))
    os.makedirs(os.path.join(root, "out"))
    subprocess.run(["cp", "-Rp", os.path.join(source, "out", "tbs-en"), os.path.join(root, "out", "tbs-en")],
                   check=True)
    with fsio.transaction(root):
        pass
    for sides, what in (((4, 0, 0, 0), "4 on the left"), ((0, 2, 0, 0), "2 at the top")):
        sc = Scenes(root)
        p = Project(root)
        ovl = sc.for_rows(p.maps["Vale"].gmaps_rows())[0]["overlay"]
        o = sc.overlay(ovl)
        # The row pointing furthest into the code, in a table not edited yet.
        pick, best = None, -1
        for name, t in o.tables.items():
            if t["kind"] in ("placements", "events") and t["editable"] and not modgen.Overrides(root).get(o.id, name):
                for i, r in enumerate(o.rows(name)):
                    for k, v in r.items():
                        if isinstance(v, int) and modgen._name_of(o, v & 0xFFFFFFFF) and (v & 0xFFFFFFFF) > best:
                            pick, best = (name, i, k), v & 0xFFFFFFFF
        name, i, field = pick
        rows = [dict(r) for r in o.rows(name)]
        rows[i]["condition"] = -1 if rows[i]["condition"] != -1 else 0
        script = modgen._name_of(o, rows[i][field] & 0xFFFFFFFF)
        ov = modgen.Overrides(root)
        ov.set(o.id, name, o.tables[name]["kind"], rows)
        ov.save()
        check(f"Vale builds with an edit to {name}", build() == 0)
        with fsio.transaction(root):
            plan = reshape.resize(Project(root), Scenes(root), Project(root).maps["Vale"], *sides)
        n = sum(len(v) for v in plan["code"].values())
        check(f"Vale grown {what} rewrites its scene code", n > 100, n)
        check("and builds", build() == 0)
        sc = Scenes(root)
        o = sc.overlay(ovl)
        ov = modgen.Overrides(root)
        check("the edit still applies", not modgen.reconcile(ov, sc))
        now = ov.get(o.id, name)["rows"][i][field] & 0xFFFFFFFF
        check(f"and still points at {script}", modgen._name_of(o, now) == script, (hex(best), hex(now)))
finally:
    shutil.rmtree(root, ignore_errors=True)

check("the real game source is as it was", same_source())
print("all ok" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
