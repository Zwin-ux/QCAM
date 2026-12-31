"""Bounded, explicit document I/O shared by Create workspaces."""

import os
from pathlib import Path
import stat
import tempfile
from hashlib import sha256
from PySide6 import QtWidgets as W
from studio import transport


def read_document(filename, limit):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(filename, flags), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("Choose a regular, nonempty file within the size limit.")
        data = file.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("Couldn’t read an unchanged file.")
        return data


def new_document(parent, description, filename, data, *, before_write=None):
    """Publish only complete files. Never replace another writer's destination."""
    suffix = Path(filename).suffix.lower()
    selected, _ = W.QFileDialog.getSaveFileName(
        parent,
        description,
        str(Path.home() / filename),
        f"{description} (*{suffix})",
        options=W.QFileDialog.DontConfirmOverwrite,
    )
    if not selected:
        return False
    dest = Path(selected)
    if dest.suffix.lower() != suffix:
        dest = dest.with_name(dest.name + suffix)
    try:
        publish(dest, data, before_write=before_write)
    except FileExistsError:
        raise ValueError("There is already a file with that name. Choose a new name.") from None
    except OSError as exc:
        raise ValueError("Save failed. Check free space and choose a writable local folder.") from exc
    return True


def publish(dest, data, *, before_write=None):
    """Publish a complete new file only after a final check of the source."""
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".create-") as stage:
        tmp = Path(stage) / "snapshot"
        with tmp.open("xb") as file:
            if file.write(data) != len(data):
                raise OSError("Incomplete document write.")
            file.flush()
            os.fsync(file.fileno())
        if before_write is not None:
            before_write()
        os.link(tmp, dest)


def pick_document(parent, description, suffix, limit):
    selected, _ = W.QFileDialog.getOpenFileName(
        parent, description, str(Path.home()), f"{description} (*{suffix})"
    )
    return read_document(selected, limit) if selected else None


def checked_file(base, revision, key):
    # Only the fixed, previously validated inventory is eligible for export.
    parent = base / revision["folder"]
    if (
        not transport.FOLDER.fullmatch(revision["folder"])
        or not transport.check_private(base)
        or not transport.check_private(parent)
        or key not in revision["sha256"]
        or Path(key).name != key
    ):
        raise ValueError("Couldn’t verify the model folder.")
    data = transport.checked_bytes(parent, key)
    if sha256(data).hexdigest() != revision["sha256"][key]:
        raise ValueError("The files changed since this revision was checked.")
    return parent / key, data


def checked_set(base, revision):
    return {name: checked_file(base, revision, name)[1] for name in revision["sha256"]}
