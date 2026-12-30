"""Refresh the checked-in source hashes after reviewing intentional code changes."""
import json
from pathlib import Path
import runpy
import sys

root=Path(__file__).resolve().parents[1]
if __name__=="__main__":
    if not sys.flags.isolated:
        raise SystemExit("Use -I -B tools/seal.py")
    launch=runpy.run_path(str(root/"launch.py"))
    data=dict(build=launch["BUILD"],files=launch["runtime_files"]())
    dest=root/"resources.json"
    if dest.is_symlink() or (dest.exists() and (not dest.is_file() or dest.stat().st_nlink!=1)):
        raise SystemExit("Refusing linked or non-regular manifest.")
    dest.write_text(json.dumps(data,indent=2,sort_keys=True)+"\n",encoding="utf-8")
