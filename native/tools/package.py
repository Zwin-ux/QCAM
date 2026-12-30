"""Make an offline, allowlisted source archive. Never collect private example files."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import runpy
import stat
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SPECIAL = {
    ".gitattributes", ".gitignore", "ALLOWLIST.txt", "Launch QCAM.command", "README.md",
    "REDISTRIBUTION.md", "requirements.txt", "requirements-reader.txt", "resources.json",
    "macos/host.m", "CONTRIBUTING.md", "SECURITY.md", "AGENTS.md", "GOAL.md", "LICENSE", "docs/requirements.md",
    ".github/ISSUE_TEMPLATE/engineering-review.md", "scripts/loop.py",
    "DESIGN.md", "Design/Screen-template.md",
    ".agents/plugins/marketplace.json",
    ".claude-plugin/marketplace.json",
    "docs/plugins.md",
    "plugins/qcam/.claude-plugin/plugin.json",
    "plugins/qcam/.mcp.json",
    "plugins/qcam/README.md",
    "plugins/qcam/manifest.json",
    "plugins/qcam/mcp.json",
    "plugins/qcam/plugin.json",
    "plugins/qcam/server/index.js",
    "plugins/qcam/server/review.html",
    "plugins/qcam/server/review.js",
    "plugins/qcam/server/summary.js",
    "plugins/qcam/skills/qcam-review/SKILL.md",
}
FOLDERS = {"macos", "qcam_core", "qcam_geometry", "qcam_native", "tests", "tools"}
PRIVATE_CONTENT = re.compile(
    r"(?i)(/(?:Users|home)/[^/\s]+/|[a-z]:\\users\\|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:gh[pousr]_|sk-)[A-Za-z0-9_-]{24,}|AKIA[A-Z0-9]{16}|"
    r"(?:access_token|api[_-]?key|secret|password)\s*[:=]\s*['\"][^'\"]{6,}|"
    r"data:[^,]{1,80};base64,|[A-Za-z0-9+/]{900,})"
)


def require(value, message):
    if not value:
        raise SystemExit(message)


def inputs():
    source = ROOT / "ALLOWLIST.txt"
    require(not source.is_symlink() and source.is_file(), "Missing allowlist.")
    names = source.read_text(encoding="ascii").splitlines()
    require(names == sorted(names) and len(names) == len({name.lower() for name in names})
            and SPECIAL <= set(names), "Incomplete or ambiguous allowlist.")
    files = {}
    for name in names:
        item = PurePosixPath(name)
        require(name in SPECIAL or (
            (name == "launch.py" or (len(item.parts) == 2 and item.parts[0] in FOLDERS))
            and re.fullmatch(r"[a-z_][a-z0-9_]*\.py", item.name)
            and item.as_posix() == name
        ), "Unapproved file type or path.")
        require(PureWindowsPath(name).as_posix() == name, "Inconsistent archive key.")
        path = ROOT / name
        require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1,
                f"Missing or linked source {name}")
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        require("\x00" not in text and "\r" not in text and not PRIVATE_CONTENT.search(text),
                f"Inspect unexpected content in {name}")
        if item.suffix == ".py":
            compile(raw, name, "exec")
        files[name] = raw
    launch = runpy.run_path(str(ROOT / "launch.py"))
    launch["verify"]()
    for name, digest in json.loads(files["resources.json"])["files"].items():
        require(name in files and sha256(files[name]).hexdigest() == digest,
                f"Missing or stale runtime {name}")
    return files


def archive(files):
    stream = BytesIO()
    with zipfile.ZipFile(stream, mode="w") as output:
        for name, data in files.items():
            entry = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            mode = 0o755 if name == "Launch QCAM.command" else 0o644
            entry.external_attr = (stat.S_IFREG | mode) << 16
            output.writestr(entry, data, zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(stream) as source:
        require(source.testzip() is None and source.namelist() == list(files), "Invalid ZIP.")
        require(all(source.read(k) == v for k, v in files.items()), "Source changed.")
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New .zip path outside this checkout")
    path = parser.parse_args().output.absolute()
    if path.suffix != ".zip" or path.resolve().is_relative_to(ROOT) or path.is_symlink():
        parser.error("Use a new ZIP outside the checkout.")
    files = inputs()
    data = archive(files)
    with path.open("xb") as stream:
        stream.write(data)
    require(path.read_bytes() == data, "ZIP readback mismatch.")
    print(len(files), "source files", sha256(data).hexdigest(), path.name)


if __name__ == "__main__":
    os.umask(0o077)
    main()
