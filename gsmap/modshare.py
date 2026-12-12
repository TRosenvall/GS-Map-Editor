"""Share a mod's source with another modder, and bring one in.

A patch (gsmap/patch.py) is for players: it changes a built game. Another
modder needs the mod's editable files instead, to keep working on it. A shared
mod is one .zip:

    gsmod.json      what it is: the format, the editor, the game, the commit
                    the mod starts from (patch.base_commit), its files with
                    their SHA-256, and the files it deletes
    files/<path>    each file the mod changed, at its path in the game source

"What the mod changed" is what git says differs from the base commit (as
Reset and Update see it): files changed or added since then, committed or not,
plus everything in the mod's folder. Only the open game's folder (games/<game>/)
is shared, since that is all the editor writes; anything else that differs is
listed as left out. Never a ROM, a build, the compilers or the git folder.

Bringing one in checks the game and the base commit, then compares each file
with the base and with what is there now: new, an update to an unchanged
file, already the same, or a file both changed (replaced only when the modder
agrees). It all happens in the caller's fsio transaction, so it is one Undo.
Every path is checked before anything is written: inside the game's folder,
no "..", no absolute paths, no links, nothing a build makes, and size limits.
"""

import hashlib
import io
import json
import os
import re
import stat
import subprocess
import time
import zipfile

from . import fsio, layout
from .i18n import tr

FORMAT = 1
EDITOR = "GS Map Editor"
EDITOR_VERSION = "0.7.0"
MANIFEST = "gsmod.json"
PREFIX = "files/"

MAX_ZIP = 64 * 1024 * 1024        # the shared file itself
MAX_FILE = 32 * 1024 * 1024       # one file inside it
MAX_TOTAL = 128 * 1024 * 1024     # everything inside it, unpacked
MAX_FILES = 5000
MAX_PATH = 400

# What a build, an emulator or a patcher makes, and what the editor keeps for
# itself: never part of a mod's source.
DENIED_EXT = {".gba", ".agb", ".elf", ".o", ".d", ".map", ".sav", ".srm", ".sgm", ".bps", ".ips",
              ".ups", ".zip", ".gz", ".7z", ".rar", ".ss0", ".ss1", ".ss2", ".ss3", ".ss4", ".ss5", ".ss6",
              ".ss7", ".ss8", ".ss9", ".pyc"}
# Compared in lower case: a Mac's disk doesn't tell OUT from out.
DENIED_PARTS = {p.lower() for p in (".git", fsio.JOURNAL, "out", "__pycache__", ".DS_Store")}

# The base commit as git writes it.
SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")


class Refused(ValueError):
    """The shared mod can't be brought in; the message says why, in plain words."""


def _git(root, *args):
    p = subprocess.run(["git", "-C", root, *args], capture_output=True)
    return p.stdout if p.returncode == 0 else None


def _z(out):
    return [p for p in (out or b"").decode("utf-8", "surrogateescape").split("\0") if p]


def _game_dir():
    return layout.GAME_DIR + "/"


def _denied(rel):
    """Why `rel` (a path in the game source, with /) can't be in a shared mod, or None."""
    parts = rel.split("/")
    name = parts[-1].lower()
    if any(p.lower() in DENIED_PARTS for p in parts):
        return "build"
    if name.startswith((".tmp-", "._")) or any(name.endswith(e) for e in DENIED_EXT):
        return "build"
    return None


def safe_path(rel):
    """`rel` if it's a path a shared mod may hold for the open game, else Refused."""
    bad = Refused(tr("The shared mod has a file at a place it isn't allowed to write: {file}", file=str(rel)[:200]))
    if not isinstance(rel, str) or not rel or len(rel) > MAX_PATH or "\\" in rel or "\0" in rel or ":" in rel:
        raise bad
    if rel.startswith("/") or any(p in ("", ".", "..") for p in rel.split("/")):
        raise bad
    if not rel.startswith(_game_dir()) or _denied(rel):
        raise bad
    return rel


def _blob_ids(root, base):
    """{path: git blob id} of the game's folder at `base`."""
    out = _git(root, "ls-tree", "-r", "-z", base, "--", layout.GAME_DIR)
    ids = {}
    for line in _z(out):
        meta, _, path = line.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == "blob":
            ids[path] = parts[2]
    return ids


def _blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _read_local(root, rel):
    """A regular file's bytes, or None when it isn't there. A link is refused:
    writing through it would write somewhere else."""
    path = os.path.join(root, rel)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:  # a file where the path needs a folder, say
        raise Refused(tr("{file} in your game source isn't a plain file, so the mod can't change it.", file=rel))
    if not stat.S_ISREG(st.st_mode):
        raise Refused(tr("{file} in your game source isn't a plain file, so the mod can't change it.", file=rel))
    with open(path, "rb") as f:
        return f.read()


def changes(root, base):
    """What the mod changed since `base`, for the open game:
    {"files": [paths to share], "removed": [paths it deletes],
     "left_out": [{"path", "why"}]}, why one of "elsewhere" (outside the
    game's folder), "build" (a build's or the editor's own), "link", "size"."""
    if not base or _git(root, "cat-file", "-e", f"{base}^{{commit}}") is None:
        raise Refused(tr("The editor's copy of the game has no record of the original, so it can't tell what your mod changed."))
    files, removed, left_out = set(), set(), []
    status = _z(_git(root, "diff", "--no-renames", "--name-status", "-z", base, "--"))
    it = iter(status)
    found = []
    for kind in it:
        path = next(it, None)
        if path is not None:
            found.append((kind[:1], path))
    for path in _z(_git(root, "ls-files", "--others", "--exclude-standard", "-z")):
        found.append(("A", path))
    # The mod's folder whole, even where a .gitignore hides it.
    mod = os.path.join(root, layout.MOD)
    for folder, dirs, names in os.walk(mod):
        dirs[:] = [d for d in dirs if d not in DENIED_PARTS]
        for n in names:
            found.append(("A", os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/")))
    seen = set()
    for kind, path in found:
        if path in seen:
            continue
        seen.add(path)
        if not path.startswith(_game_dir()):
            left_out.append({"path": path, "why": "elsewhere"})
            continue
        if _denied(path) or path.split("/")[-1].startswith("."):
            if kind != "D":
                left_out.append({"path": path, "why": "build"})
            continue
        full = os.path.join(root, path)
        if kind == "D" and not os.path.lexists(full):
            removed.add(path)
            continue
        if os.path.islink(full) or (os.path.lexists(full) and not os.path.isfile(full)):
            left_out.append({"path": path, "why": "link"})
            continue
        if not os.path.exists(full):
            continue
        if os.path.getsize(full) > MAX_FILE:
            left_out.append({"path": path, "why": "size"})
            continue
        files.add(path)
    return {"files": sorted(files), "removed": sorted(removed), "left_out": sorted(left_out, key=lambda e: e["path"])}


def export(root, base, out_path, name="", author="", description=""):
    """Write the mod's source to `out_path` (a .zip). What was shared, as changes() says, with "path" and "size"."""
    found = changes(root, base)
    if not found["files"] and not found["removed"]:
        raise Refused(tr("Your mod doesn't change anything yet, so there's nothing to share."))
    manifest = {"format": FORMAT, "editor": EDITOR, "editor_version": EDITOR_VERSION, "game": layout.GAME,
                "base": base, "name": name, "author": author, "description": description,
                "made": time.strftime("%Y-%m-%d %H:%M:%S"), "files": [], "removed": found["removed"]}
    total = 0
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in found["files"]:
            data = _read_local(root, rel)
            if data is None:  # gone since the list was made
                raise Refused(tr("{file} changed while sharing: try again.", file=rel))
            total += len(data)
            if total > MAX_TOTAL or len(manifest["files"]) >= MAX_FILES:
                raise Refused(tr("Your mod's files are too big to share in one file."))
            manifest["files"].append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            z.writestr(zipfile.ZipInfo(PREFIX + rel, date_time=(2000, 1, 1, 0, 0, 0)), data,
                       compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(MANIFEST, json.dumps(manifest, indent=1, ensure_ascii=False))
    data = buf.getvalue()
    if len(data) > MAX_ZIP:
        raise Refused(tr("Your mod's files are too big to share in one file."))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    part = out_path + ".part"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, out_path)
    return {**found, "path": out_path, "size": len(data)}


def read(data):
    """(manifest, {path: bytes}) of a shared mod, every part of it checked. Refused if anything is off."""
    damaged = Refused(tr("This file isn't a shared mod, or it's damaged."))
    if len(data) > MAX_ZIP:
        raise Refused(tr("That file is too big to be a shared mod."))
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        raise damaged from None
    if len(infos) > MAX_FILES + 1:
        raise Refused(tr("That file is too big to be a shared mod."))
    names = [i.filename for i in infos]
    if MANIFEST not in names:
        raise damaged
    if len(set(n.lower() for n in names)) != len(names):
        raise damaged  # one name twice: which one would win depends on the system
    total = 0
    for info in infos:
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise Refused(tr("The shared mod holds a link ({file}), which could point anywhere, so it can't be brought in.",
                             file=info.filename[:200]))
        if info.flag_bits & 0x1:  # encrypted
            raise damaged
        if info.file_size > MAX_FILE:
            raise Refused(tr("That file is too big to be a shared mod."))
        total += info.file_size
    if total > MAX_TOTAL:
        raise Refused(tr("That file is too big to be a shared mod."))

    def get(info):
        try:
            with z.open(info) as f:
                body = f.read(MAX_FILE + 1)  # the header's size may lie
        except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError, EOFError):
            raise damaged from None
        if len(body) > MAX_FILE:
            raise Refused(tr("That file is too big to be a shared mod."))
        return body

    try:
        manifest = json.loads(get(z.getinfo(MANIFEST)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise damaged from None
    if not isinstance(manifest, dict):
        raise damaged
    if not isinstance(manifest.get("format"), int) or manifest["format"] > FORMAT:
        raise Refused(tr("This mod was shared by a newer version of the editor. Update GS Map Editor, then bring it in again."))
    listed = manifest.get("files")
    removed = manifest.get("removed", [])
    if not isinstance(listed, list) or not isinstance(removed, list) or not isinstance(manifest.get("game"), str) \
            or not isinstance(manifest.get("base"), str) or not SHA.fullmatch(manifest["base"]):
        raise damaged
    if not all(isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("sha256"), str)
               for e in listed):
        raise damaged
    # Checked against the game it says it's for: a mod for the other game is
    # reported as that (plan()), not as an unsafe path.
    game_dir = f"games/{manifest['game']}/"
    for rel in [e["path"] for e in listed] + removed:
        if not isinstance(rel, str) or not rel.startswith(game_dir):
            raise Refused(tr("The shared mod has a file at a place it isn't allowed to write: {file}", file=str(rel)[:200]))
        _check_shape(rel)
    paths = [e["path"] for e in listed]
    every = [p.lower() for p in paths + removed]
    if len(set(every)) != len(every):
        raise damaged
    entries = {n for n in names if n != MANIFEST and not n.endswith("/")}
    if entries != {PREFIX + p for p in paths}:
        raise damaged  # a file not in the list, or one listed and missing
    files = {}
    for e in listed:
        body = get(z.getinfo(PREFIX + e["path"]))
        if hashlib.sha256(body).hexdigest() != e["sha256"]:
            raise damaged
        files[e["path"]] = body
    return manifest, files


def _check_shape(rel):
    """The checks of safe_path that don't depend on the open game."""
    if len(rel) > MAX_PATH or "\\" in rel or "\0" in rel or ":" in rel or rel.startswith("/") \
            or any(p in ("", ".", "..") for p in rel.split("/")) or _denied(rel):
        raise Refused(tr("The shared mod has a file at a place it isn't allowed to write: {file}", file=rel[:200]))


def _inside(root, rel):
    """The real place `rel` would be written, refused unless it's inside the game source."""
    real_root = os.path.realpath(root)
    target = os.path.join(real_root, *rel.split("/"))
    # The deepest folder that exists already decides where it really goes.
    folder = os.path.dirname(target)
    while not os.path.lexists(folder):
        folder = os.path.dirname(folder)
    if not (os.path.realpath(folder) + os.sep).startswith(real_root + os.sep) or os.path.islink(target):
        raise Refused(tr("The shared mod has a file at a place it isn't allowed to write: {file}", file=rel[:200]))
    return target


def plan(root, base, manifest, files, game_names=None):
    """What bringing the mod in would do here. Refused when it's for another
    game or another version of the game source. Otherwise {"name", "author",
    "description", "editor_version", "changes": [{"path", "change"}]}, change one of
      "add"      a file you don't have
      "update"   a file you haven't changed: becomes theirs
      "same"     already as theirs (nothing to do)
      "remove"   a file they deleted and you haven't changed
      "replace"  a file you changed too (or deleted): theirs wins only if you agree
      "remove-yours"  a file they deleted that you changed: deleted only if you agree
    """
    game = manifest["game"]
    if game != layout.GAME:
        titles = game_names or {}
        raise Refused(tr("This mod is for {game}, and the editor has {open} open. Switch games with the game menu, then bring it in again.",
                         game=titles.get(game, game), open=titles.get(layout.GAME, layout.GAME)))
    theirs = manifest["base"]
    if not base:
        raise Refused(tr("The editor's copy of the game has no record of the original, so it can't bring a mod in."))
    if theirs != base:
        raise Refused(_base_mismatch(root, theirs, base))
    for rel in files:
        safe_path(rel)
    for rel in manifest.get("removed", []):
        safe_path(rel)
    at_base = _blob_ids(root, base)
    out = []
    for rel in sorted(files):
        _inside(root, rel)
        mine = _read_local(root, rel)
        if mine == files[rel]:
            change = "same"
        elif mine is None:
            change = "add" if rel not in at_base else "replace"  # deleted here, changed there
        elif at_base.get(rel) == _blob_id(mine):
            change = "update"
        else:
            change = "replace"
        out.append({"path": rel, "change": change})
    for rel in sorted(manifest.get("removed", [])):
        _inside(root, rel)
        mine = _read_local(root, rel)
        if mine is None:
            change = "same"
        elif at_base.get(rel) == _blob_id(mine):
            change = "remove"
        else:
            change = "remove-yours"
        out.append({"path": rel, "change": change})
    return {"name": str(manifest.get("name") or ""), "author": str(manifest.get("author") or ""),
            "description": str(manifest.get("description") or ""),
            "editor_version": str(manifest.get("editor_version") or ""), "changes": out}


def _base_mismatch(root, theirs, mine):
    """Why a mod made on another version of the game source can't come in, in plain words."""
    known = _git(root, "cat-file", "-e", f"{theirs}^{{commit}}") is not None
    if known and subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", theirs, mine],
                                capture_output=True).returncode == 0:
        return tr("This mod was made on an older version of the game source ({theirs}) than yours ({mine}). "
                  "Its files would undo what changed since, so it can't be brought in. Ask its author to "
                  "update their game source (Update game source…) and share it again.", theirs=theirs[:10], mine=mine[:10])
    if not known or subprocess.run(["git", "-C", root, "merge-base", "--is-ancestor", mine, theirs],
                                   capture_output=True).returncode == 0:
        return tr("This mod was made on a newer version of the game source ({theirs}) than yours ({mine}). "
                  "Update your game source when the editor offers it (Update game source…), or ask its author "
                  "which version they use, then bring it in again.", theirs=theirs[:10], mine=mine[:10])
    return tr("This mod was made on a different version of the game source ({theirs}) than yours ({mine}), "
              "so its files may not fit yours and it can't be brought in.", theirs=theirs[:10], mine=mine[:10])


def apply(root, base, manifest, files, replace=False, game_names=None):
    """Bring the mod in: run inside an fsio transaction (server.py's writing()),
    so it lands whole and Undo takes it back. Files you changed too are only
    replaced with `replace`. The plan it carried out."""
    p = plan(root, base, manifest, files, game_names)
    yours = [c["path"] for c in p["changes"] if c["change"] in ("replace", "remove-yours")]
    if yours and not replace:
        raise Refused(tr("You changed {n} of the same files yourself. Bring it in again and agree to replace them, or Cancel.",
                         n=len(yours)))
    for c in p["changes"]:
        rel, change = c["path"], c["change"]
        if change == "same":
            continue
        target = _inside(root, rel)
        if change in ("remove", "remove-yours"):
            fsio.remove(target)
        else:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            fsio.atomic_write(target, files[rel])
    return p
