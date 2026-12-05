"""A copy of a game source to test on: some of it real, the rest linked."""

import os
import shutil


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
