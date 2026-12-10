"""First-run setup for the desktop app: what's needed to build the game, in
plain words, and jobs that put each piece in place.

Steps, in order (each is checked, never assumed):
  1. Apple's command line tools: clang, make, git (macOS only).
  2. Homebrew and the packages alchemy's INSTALL.md lists for macOS, or on
     Linux and WSL the apt packages it lists (which need sudo, so the page
     gives the command rather than running it).
  3. The game source: an existing alchemy checkout, or a fresh download at
     the commit this editor was tested with.
  4. alchemy's compilers, once, a few minutes: `make bootstrap` builds them
     from the alchemy-gcc submodule, or since alchemy 3a55647bcc alchemy-gcc,
     cloned into the copy's alchemy-gcc folder, installs them into
     tools/alchemy-gcc (`make -C alchemy-gcc install`).
  5. A first build of the English Broken Seal (`make tbs-en`).

Long steps run as background jobs whose output the setup page shows live.
"""

import atexit
import contextlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading

from . import host, layout, preflight
from .fsio import atomic_write
from .i18n import tr

APP_NAME = host.APP_NAME
SUPPORT = host.SUPPORT
SETTINGS = os.path.join(SUPPORT, "settings.json")
# Build folders have no spaces: alchemy's compiler Makefile (like most
# Makefiles) breaks on paths with spaces.
DEFAULT_WORKSPACE = host.WORKSPACE
# Exports and patched games go where the person's own file browser shows them
# (on Windows, Documents rather than inside Ubuntu).
EXPORTS = os.path.join(host.SHARED, "Exports")
CACHE = host.CACHE
if " " in CACHE:  # builds run from here too; macOS's per-user temporary folder has no spaces
    CACHE = os.path.join(tempfile.gettempdir(), "GSMapEditorCache")
ALCHEMY_URL = "https://github.com/PascalPixel/alchemy"
# The alchemy commit this editor was last tested against (round trip,
# render-all, build). Newer commits usually work; this one is known to.
ALCHEMY_PIN = "d2b512611d2aeab7a6ab097ba8372799513cb9f7"
# On 2026-12-02 alchemy's history was written anew: its commits before then
# have new names (3a55647bcc, f967342698 and the rest are no longer upstream;
# 3a55647bcc's code is 5d3778e7e5's). A copy on the old history shares no
# commit with the new one; update.py's _older says which is older.
# Since alchemy 3a55647bcc its compilers are a repository of their own, which
# no alchemy commit names: this is the one tested with ALCHEMY_PIN.
ALCHEMY_GCC_URL = "https://github.com/PascalPixel/alchemy-gcc"
ALCHEMY_GCC_PIN = "f695ecc2b8e06139f59c2e4d76f576a7a2e9b2f4"
# Earlier pins whose compilers are ALCHEMY_GCC_PIN's (alchemy-gcc's history
# was written anew too; only its CONTRIBUTING.md differs): compilers built
# from them are up to date, so a copy on one isn't made to rebuild them.
ALCHEMY_GCC_SAME = ("6af71849055c751b427ddc81e008a741162df3d9", "8b8037b88fd7fd626bbc58602a127dc034caa2bc")
BREW_PACKAGES = ["arm-none-eabi-binutils", "libpng"]
BREW_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]
# alchemy's INSTALL.md for Debian and Ubuntu (WSL included).
APT_PACKAGES = ["build-essential", "binutils-arm-none-eabi", "git", "libpng-dev"]
APT_COMMAND = "sudo apt install " + " ".join(APT_PACKAGES)
# Give up on a stalled download rather than wait forever.
GIT_LIMITS = ["git", "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=120"]


def GIT_PATIENT_ARGS(folder):
    return GIT_LIMITS + ["-C", folder]


_settings_cache = {}


def load_settings():
    """The settings, a fresh copy each call (callers change and save it). Kept
    while the file stays the same: every translated message in a background job
    asks which language was chosen, which once meant thousands of reads."""
    import copy
    try:
        st = os.stat(SETTINGS)
        key = (SETTINGS, st.st_mtime_ns, st.st_size)
        if _settings_cache.get("key") != key:
            with open(SETTINGS, encoding="utf-8") as f:
                settings = json.load(f)
            _settings_cache.update(key=key, value=settings if isinstance(settings, dict) else {})
    except (OSError, ValueError):
        _settings_cache.clear()
        return {}
    return copy.deepcopy(_settings_cache["value"])


def save_settings(s):
    os.makedirs(SUPPORT, exist_ok=True)
    atomic_write(SETTINGS, json.dumps(s, indent=1))


def bundled_toolchain():
    """The toolchain the app carries (packaging/build_toolchain.py), if any:
    inside the app bundle, or packaging/toolchain when running from source."""
    import sys
    for base in (getattr(sys, "_MEIPASS", None), os.path.join(os.path.dirname(__file__), "..", "packaging")):
        if base:
            tc = os.path.abspath(os.path.join(base, "toolchain"))
            if os.path.exists(os.path.join(tc, "bin", "arm-none-eabi-as")):
                return _no_spaces(tc)
    return None


def _no_spaces(path):
    """The build can't take a path with spaces, and the app is "GS Map Editor.app":
    reach the toolchain through a link in the cache folder."""
    if " " not in path:
        return path
    link = os.path.join(CACHE, "toolchain")
    os.makedirs(CACHE, exist_ok=True)
    if os.path.realpath(link) != os.path.realpath(path):
        try:
            if os.path.islink(link):
                os.remove(link)
            os.symlink(path, link)
        except OSError:  # something else is in the way: this copy of the link is only ours
            link = tempfile.mkdtemp(prefix="gsmapedit-") + "/toolchain"
            os.symlink(path, link)
    return link


def _brew_dirs():
    return [] if os.environ.get("GSMAP_NO_BREW") or host.KIND != "mac" else BREW_DIRS


def build_env():
    """The bundled toolchain first, then Homebrew: a libpng-config earlier on
    PATH (devkitPro's, say) may answer for a libpng the tools can't link.
    GSMAP_NO_BREW=1 leaves Homebrew out (to test the bundle)."""
    env = dict(os.environ)
    tc = bundled_toolchain()
    dirs = ([os.path.join(tc, "bin")] if tc else []) + _brew_dirs()
    rest = env.get("PATH", "") if not os.environ.get("GSMAP_NO_BREW") else ""
    env["PATH"] = ":".join(dirs + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"] + ([rest] if rest else []))
    env.pop("LIBPNG_CONFIG", None)
    return env


def _run(cmd, cwd=None, timeout=60):
    try:
        p = subprocess.run(cmd, cwd=cwd, env=build_env(), capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def brew():
    return next((os.path.join(d, "brew") for d in _brew_dirs() if os.path.exists(os.path.join(d, "brew"))), None)


def path_problem(root):
    """Why a checkout path can't be built, in words, or None."""
    if " " in root:
        return tr("{folder} has a space in its path, which the game's build can't handle. "
                  "Choose or move a copy of the game source to a folder with no spaces in its path.", folder=root)
    return None


def is_alchemy(root):
    """A checkout in the layout this editor reads (its map table, map/maps.c
    or later map/resources.c, arrived with it)."""
    return bool(root) and os.path.exists(os.path.join(root, "Makefile")) and \
        any(os.path.exists(os.path.join(root, rel)) for rel in layout.MAP_TABLES)


def has_compiler_source(root):
    """The submodule or clone step finished: a dropped connection can leave it empty."""
    return os.path.exists(os.path.join(root, "alchemy-gcc", "Makefile"))


def standalone_compilers(root):
    """Whether this checkout takes its compilers from alchemy-gcc's own
    `make install` (alchemy 3a55647bcc and later) rather than a submodule."""
    return not os.path.exists(os.path.join(root, ".gitmodules"))


def compiler_files(root):
    """What a finished compiler build leaves, by checkout."""
    if standalone_compilers(root):
        return ("tools/alchemy-gcc/xgcc", "tools/alchemy-gcc/as", "tools/alchemy-gcc/libgcc.a")
    return ("tools/out/compilers/xgcc", "tools/out/compilers/as", "tools/out/compiler-runtime/libgcc.a")


def compilers_built(root):
    return all(os.path.exists(os.path.join(root, p)) for p in compiler_files(root))


def exclude_compiler_source(root):
    """alchemy-gcc sits inside the copy, where alchemy's own .gitignore doesn't
    name it: listed in the copy's own excludes, git leaves it out of saves and
    cleans (gsmap/update.py)."""
    try:
        path = subprocess.run(["git", "-C", root, "rev-parse", "--git-path", "info/exclude"],
                              capture_output=True, text=True, timeout=30).stdout.strip()
        if not path:
            return
        path = os.path.join(root, path)
        text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        if "/alchemy-gcc/" not in text.split("\n"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(("" if not text or text.endswith("\n") else "\n") + "/alchemy-gcc/\n")
    except (OSError, subprocess.SubprocessError):
        pass


def fetch_if_missing(folder, url, sha):
    """A command that fetches commit `sha` by name when the copy in `folder`
    hasn't got it. A clone only brings commits its branches reach, and a pin
    a rewritten history left behind (as alchemy's of 2026-12-02 did to
    a87775874b) is reached by none, while GitHub still hands it out by name.
    A plain command, so setup's jobs and update.py's runner both take it."""
    return ["sh", "-c", 'git -C "$1" cat-file -e "$2^{commit}" 2>/dev/null || '
            'git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=120 -C "$1" fetch -q "$3" "$2"',
            "fetch-if-missing", folder, sha, url]


def compiler_source_steps(root):
    """Commands that put alchemy-gcc at ALCHEMY_GCC_PIN in the copy's
    alchemy-gcc folder, for a checkout without the submodule: a clone, or for
    a folder left by an older version's submodule, a fetch."""
    gcc = os.path.join(root, "alchemy-gcc")
    if has_compiler_source(root):
        return [GIT_PATIENT_ARGS(gcc) + ["fetch", "-q", ALCHEMY_GCC_URL, "main"],
                fetch_if_missing(gcc, ALCHEMY_GCC_URL, ALCHEMY_GCC_PIN),
                GIT_PATIENT_ARGS(gcc) + ["checkout", "-q", "--detach", ALCHEMY_GCC_PIN]]
    return [["rm", "-rf", gcc], GIT_LIMITS + ["clone", ALCHEMY_GCC_URL, gcc],
            fetch_if_missing(gcc, ALCHEMY_GCC_URL, ALCHEMY_GCC_PIN),
            GIT_PATIENT_ARGS(gcc) + ["checkout", "-q", "--detach", ALCHEMY_GCC_PIN]]


def compiler_build_steps(root):
    """Commands that build the compilers from scratch."""
    jobs = layout.build_jobs()
    if standalone_compilers(root):
        return [["make", "-C", os.path.join(root, "alchemy-gcc"), f"-j{jobs}", "install",
                 f"ALCHEMY={os.path.abspath(root)}"]]
    # From scratch: alchemy's compiler rule never rebuilds compilers that exist.
    return [["rm", "-rf", os.path.join(root, "tools/out/compilers"), os.path.join(root, "tools/out/compiler-runtime")],
            ["make", "-C", root, f"JOBS={jobs}", "bootstrap"]]


def linux_missing():
    """The apt packages whose job isn't done, judged by the commands and
    library the build uses."""
    env = build_env()
    missing = []
    for cmd, pkg in (("cc", "build-essential"), ("make", "build-essential"),
                     ("arm-none-eabi-as", "binutils-arm-none-eabi"), ("git", "git")):
        if not shutil.which(cmd, path=env["PATH"]) and pkg not in missing:
            missing.append(pkg)
    lc = shutil.which("libpng-config", path=env["PATH"])
    if not lc or _run([lc, "--cflags"])[0] != 0:
        missing.append("libpng-dev")
    return missing


def checks(root):
    """[{id, title, ok, detail, action}] in setup order."""
    if host.KIND != "mac":
        missing = linux_missing()
        return [{"id": "packages", "title": tr("The tools for building the game"), "ok": not missing,
                 "detail": tr("Installed.") if not missing else
                 tr("Missing: {packages}. Open a terminal (on Windows, the Ubuntu app), run "
                    "`{command}`, then press Check again.", packages=", ".join(missing), command=APT_COMMAND),
                 "action": None}] + _source_steps(root)
    out = []
    clt = _run(["xcode-select", "-p"])[0] == 0 and _run(["/usr/bin/clang", "--version"])[0] == 0
    out.append({"id": "clt", "title": tr("Apple's developer tools"), "ok": clt,
                "detail": tr("Installed.") if clt else tr("Needed to build the game. Apple installs them for free."),
                "action": None if clt else tr("Install")})
    tc = bundled_toolchain()
    if tc and not missing_packages():
        out.append({"id": "packages", "title": tr("The tools for building the game"), "ok": True,
                    "detail": tr("Included with the app."), "action": None})
        return out + _source_steps(root)
    b = brew()
    out.append({"id": "brew", "title": "Homebrew", "ok": bool(b),
                "detail": tr("Installed.") if b else tr("A free package manager for the remaining tools. Install it "
                                                        "from brew.sh (paste its one line into Terminal), then come "
                                                        "back and press Check again."),
                "action": None if b else tr("Open brew.sh")})
    missing = []
    if b:
        missing = missing_packages()
    out.append({"id": "packages", "title": tr("The tools for building the game"),
                "ok": bool(b) and not missing,
                "detail": tr("Installed.") if b and not missing else
                          (tr("Needs Homebrew first.") if not b else tr("Missing: {packages}.", packages=", ".join(missing))),
                "action": tr("Install") if b and missing else None})
    return out + _source_steps(root)


def _source_steps(root):
    out = []
    src = is_alchemy(root) and has_compiler_source(root)
    problems = preflight.check(root) if src else []
    if not problems and (not src or " " in (root or "")):
        spaced = path_problem(root or DEFAULT_WORKSPACE)
        problems = [spaced] if spaced else []
    if problems:
        damaged = isinstance(problems[0], preflight.Damage)
        out.append({"id": "source", "title": tr("The game's source"), "ok": False,
                    "detail": problems[0] if " " in (root or DEFAULT_WORKSPACE) or damaged else
                    tr("{folder} is a version this editor can't read yet: {problem} "
                       "Move this folder aside, then use a fresh download.", folder=root, problem=problems[0]),
                    "action": None})
        return out + [{"id": "bootstrap", "title": tr("Preparing the build"), "ok": False,
                       "detail": tr("Needs the game source first."), "action": None},
                      {"id": "build", "title": tr("A first build of the game"), "ok": False,
                       "detail": tr("Needs the compilers first."), "action": None}]
    out.append({"id": "source", "title": tr("The game's source"), "ok": src,
                "detail": tr("Using {folder}.", folder=root) if src else
                tr("Downloads about 1 GB. If you already have a copy, choose its folder instead."),
                "action": None if src else tr("Download")})
    boot = src and compilers_built(root) and not compilers_stale(root)
    out.append({"id": "bootstrap", "title": tr("Preparing the build"), "ok": bool(boot),
                "detail": tr("Built.") if boot else
                tr("Done once. Takes several minutes and shows a lot of scrolling text; that's normal."),
                "action": None if boot or not src else tr("Build")})
    rom = src and all(os.path.exists(os.path.join(root, f"out/{e}/{e}.gba")) for e in layout.editions(root))
    out.append({"id": "build", "title": tr("A first build of the game"), "ok": bool(rom),
                "detail": tr("Done: the editor is ready.") if rom else tr("Makes the game once, to check everything works."),
                "action": None if rom or not boot else tr("Build")})
    return out


def compilers_stale(root):
    """Whether the built compilers are older than their source's commit:
    alchemy's compiler rule has no prerequisites, so a copy whose compiler
    source moved on (an update before 0.6.0) kept compilers too old for The
    Lost Age. Installed ones (alchemy-gcc's `make install`) are stale when
    their source isn't the tested commit (or one with the same compilers,
    ALCHEMY_GCC_SAME), or was checked out after they were built: after the
    earliest commit here with the same compilers, as the same compilers
    built from an older name of it are just as new."""
    standalone = standalone_compilers(root)
    gcc = os.path.join(root, "alchemy-gcc")
    since = ["HEAD"]
    if standalone:
        head = subprocess.run(["git", "-C", gcc, "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30).stdout.strip()
        if head != ALCHEMY_GCC_PIN and head not in ALCHEMY_GCC_SAME:
            return True
        since = [ALCHEMY_GCC_PIN, *ALCHEMY_GCC_SAME]
    elif "tla" not in layout.games(root):
        return False  # The Broken Seal builds with them
    try:
        built = os.path.getmtime(os.path.join(root, compiler_files(root)[0]))
        times = []
        for commit in since:  # a commit this copy doesn't have answers nothing
            p = subprocess.run(["git", "-C", gcc, "log", "-1", "--format=%ct", commit],
                               capture_output=True, text=True, timeout=30)
            if p.returncode == 0 and p.stdout.strip().isdigit():
                times.append(int(p.stdout.strip()))
        return bool(times) and built < min(times)
    except (OSError, subprocess.SubprocessError):
        return False


def missing_packages():
    """Homebrew packages whose job isn't done: checked by what the build uses
    (the GBA assembler, and libpng-config answering for libpng), not by
    formula names, which Homebrew renames."""
    env = build_env()
    missing = []
    if not shutil.which("arm-none-eabi-as", path=env["PATH"]):
        missing.append("arm-none-eabi-binutils")
    lc = shutil.which("libpng-config", path=env["PATH"])
    if not lc or _run([lc, "--cflags"])[0] != 0:
        missing.append("libpng")
    return missing


RUNNING = set()  # builds and downloads in progress


def stop_running():
    """Quitting the app takes its builds and downloads with it."""
    for p in list(RUNNING):
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGTERM)
    RUNNING.clear()


atexit.register(stop_running)


class Job:
    """One background command sequence with a live log."""

    def __init__(self, name, steps, cwd=None, on_done=None):
        self.name, self.steps, self.cwd, self.on_done = name, steps, cwd, on_done
        self.log, self.done, self.ok = [], False, None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        ok = True
        for cmd in self.steps:
            if callable(cmd):  # a step done here, not by a command
                try:
                    cmd()
                except Exception as e:  # noqa: BLE001
                    self.log.append(str(e))
                    ok = False
                    break
                continue
            self.log.append("$ " + " ".join(cmd))
            try:
                p = subprocess.Popen(cmd, cwd=self.cwd, env=build_env(), stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1,
                                     start_new_session=True)
                RUNNING.add(p)
                for line in p.stdout:
                    self.log.append(line.rstrip("\n"))
                    if len(self.log) > 4000:
                        del self.log[:1000]
                ok = p.wait() == 0
                RUNNING.discard(p)
            except Exception as e:  # noqa: BLE001  the page is waiting on this job: it must end
                self.log.append(str(e))
                ok = False
            if not ok:
                break
        self.ok, self.done = ok, True
        if ok and self.on_done:
            self.on_done()

    def status(self, since=0):
        return {"name": self.name, "done": self.done, "ok": self.ok,
                "log": self.log[since:], "next": len(self.log)}


def start(action, root, workspace=None):
    """Start the job for a setup step; returns (job, new root or None)."""
    b = brew()
    if action == "clt":
        # Apple's own installer dialog; the page asks to press Check when it's done.
        return Job(tr("Apple developer tools"), [["xcode-select", "--install"]]), None
    if action == "packages" and host.KIND != "mac":
        raise ValueError(tr("Installing these needs your password: in a terminal, run {command}", command=APT_COMMAND))
    if action == "packages":
        if not b:
            raise ValueError(tr("Install Homebrew first"))
        return Job(tr("Build tools"), [[b, "install"] + (missing_packages() or BREW_PACKAGES)]), None
    if action == "source":
        dest = os.path.join(workspace or DEFAULT_WORKSPACE, "alchemy")
        if os.path.exists(dest) and not [n for n in os.listdir(dest) if n != ".DS_Store"]:
            shutil.rmtree(dest)  # an empty folder: the download below couldn't land on it
        if os.path.exists(dest) and os.listdir(dest):
            if is_alchemy(dest):
                if standalone_compilers(dest):
                    return Job(tr("Game source"), [lambda: exclude_compiler_source(dest)]
                               + compiler_source_steps(dest)), dest
                return Job(tr("Game source"), [GIT_PATIENT_ARGS(dest) + ["submodule", "update", "--init", "--recursive",
                                                                      "alchemy-gcc"]], on_done=None), dest
            raise ValueError(tr("{folder} already exists, but it isn't a version of alchemy this editor can read. "
                                "Move it aside (your mod's changes are in it) and press Download again.", folder=dest))
        spaced = path_problem(dest)
        if spaced:
            raise ValueError(spaced)
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
        except OSError as e:
            raise ValueError(tr("Couldn't create {folder} ({error}). If macOS asked about your "
                                "Documents folder, allow it in System Settings, Privacy & Security, Files and "
                                "Folders, then try again.", folder=os.path.dirname(dest), error=e.strerror)) from e
        # Everything happens in a folder that's only named as the game once it's
        # whole, so a dropped connection just means pressing the button again.
        partial = dest + ".partial"
        return Job(tr("Game source"), [
            ["rm", "-rf", partial],
            GIT_LIMITS + ["clone", ALCHEMY_URL, partial],
            fetch_if_missing(partial, ALCHEMY_URL, ALCHEMY_PIN),
            GIT_PATIENT_ARGS(partial) + ["checkout", "-q", ALCHEMY_PIN],
            lambda: exclude_compiler_source(partial),
            *compiler_source_steps(partial),  # the pin takes its compilers from alchemy-gcc's own repository
            ["mv", partial, dest],
        ]), dest
    if action == "bootstrap":
        steps = []
        if standalone_compilers(root):
            steps = [lambda: exclude_compiler_source(root)]
            if not has_compiler_source(root) or compilers_stale(root):
                steps += compiler_source_steps(root)
        return Job(tr("Compilers"), steps + compiler_build_steps(root) + [["make", f"-j{layout.build_jobs()}", "tools"]],
                   cwd=root), None
    if action == "build":
        return Job(tr("First build"), [["make", f"-j{layout.build_jobs()}", *layout.editions(root)]], cwd=root), None
    raise ValueError(f"unknown step {action}")


def which(cmd):
    return shutil.which(cmd, path=build_env()["PATH"])
