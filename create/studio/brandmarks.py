"""Optional, externally supplied artwork for a private desktop build.

The open-source tree ships no third-party marks. Only reviewed assets with
their original bytes can be used. Selection and history work without them.
"""

from hashlib import sha256
from pathlib import Path
import stat

FILES = {
    "codex": ("codex.png", "fffe9aa55f1c95d653d4ce8d3a75b203444eb7794e98cc3403c8745de468fcb3"),
    "grok": ("grok.svg", "4727ffb9e2e6c5616e8892cdbfdc6b1c413cdf481070c34fcf71923b930c8bdd"),
}
ROOT = Path(__file__).resolve().parents[1] / "assets" / "providers"


def read(key, folder=ROOT):
    filename, digest = FILES[key]
    path = folder / filename
    if not stat.S_ISDIR(folder.lstat().st_mode) or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Use the original regular provider files.")
    with path.open("rb") as source:
        data = source.read(65537)
    if sha256(data).hexdigest() != digest:
        raise ValueError("Provider artwork differs from the reviewed file.")
    return data
