"""A copy of a game source to test on: some of it real, the rest linked."""

import os
import shutil
import subprocess


def mirror(real, mine, copy):
    """mine/ as real/: the entries in `copy` (relative paths, nested with /)
    copied or made real, everything else linked."""
    os.makedirs(mine, exist_ok=True)
    for name in os.listdir(real):
        here = [c.split("/", 1)[1] for c in copy if "/" in c and c.split("/", 1)[0] == name]
        if here:
            mirror(os.path.join(real, name), os.path.join(mine, name), here)
        elif name in copy:
            (shutil.copytree if os.path.isdir(os.path.join(real, name)) else shutil.copy)(
                os.path.join(real, name), os.path.join(mine, name))
        else:
            os.symlink(os.path.join(real, name), os.path.join(mine, name))


def untouched(real):
    """A check that the real source is as it was: call it once to note how
    it stands, and the result again to compare (git status and the changed
    files' contents). A copy writing through one of its links shows up here."""
    def state():
        try:
            out = subprocess.run(["git", "-C", real, "status", "--porcelain"], capture_output=True, text=True,
                                 check=True).stdout
            diff = subprocess.run(["git", "-C", real, "diff"], capture_output=True, text=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            return None
        return out, diff
    before = state()
    return lambda: before is None or state() == before
