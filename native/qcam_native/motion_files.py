"""Private motion settings files. The desktop excludes its draft shelf first."""
from pathlib import Path

from qcam_core import motion_record, setup_project
from .picker import outside_app


def _destination(path):
    path = Path(path)
    if not path.is_absolute() or path.suffix.lower() != ".qmotion":
        raise ValueError("Choose a local .qmotion file.")
    return path


def read(path):
    """Read one bounded snapshot. Restore validates it against the open study."""
    return setup_project.read_bounded(_destination(path), motion_record.MAX_BYTES)


def write(path, payload):
    """Exclusively publish packed settings, then confirm the bytes on disk."""
    path = _destination(path)
    if not outside_app(path):
        raise ValueError("Save outside the application folder.")
    if type(payload) is not bytes or not 0 < len(payload) <= motion_record.MAX_BYTES:
        raise ValueError("Invalid motion settings size.")
    setup_project._write_snapshot(path, payload, None, motion_record.MAX_BYTES)
    if read(path) != payload:
        raise ValueError("Motion settings could not be confirmed. Check the destination.")
