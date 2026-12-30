"""Session-local suggestions for native panels. A suggestion never authorizes a write."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def outside_app(path):
    try:
        return path.is_absolute() and not path.resolve().is_relative_to(ROOT)
    except (OSError, RuntimeError, ValueError):
        return False


def directory(source=None, *, writing=False):
    if source is not None:
        try:
            folder = Path(source).absolute().parent
            mode = os.X_OK | (os.W_OK if writing else os.R_OK)
            if (not folder.resolve().is_relative_to(ROOT) and folder.is_dir()
                    and os.access(folder, mode)):
                return folder
        except (OSError, RuntimeError):
            pass
    return Path.home()


def suggestion(stem, extension, source=None):
    """Keep compound suffixes intact when proposing a new copy."""
    parent = directory(source, writing=True)
    # Only a filename belongs here, even for a project opened from another source.
    if not stem or Path(stem).name != stem or stem.startswith("."):
        stem = "Project"
    # Limit lookups on external volumes. The writer still refuses occupied names.
    for suffix in ("", " copy", " copy 2", " copy 3"):
        name = parent / (stem + suffix + extension)
        if not os.path.lexists(name):
            break
    return str(name)
