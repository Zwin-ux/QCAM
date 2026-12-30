"""Local JSON snapshots for independent static reviews."""
import json
import os
from pathlib import Path
import tempfile


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
            + "\n").encode("utf-8")


def _publish(path, payload):
    """Link a complete, verified sibling file. Never replace a competing writer."""
    path = Path(path)
    if path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Save outside the application folder.")
    if not path.is_absolute() or path.suffix.lower() != ".json":
        raise ValueError("Select a new local project or report filename.")
    if os.path.lexists(path):
        raise FileExistsError("Choose a new filename. Existing files are never replaced.")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".qcam-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if tmp.read_bytes() != payload:
                raise OSError("Snapshot verification failed.")
            os.link(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)
