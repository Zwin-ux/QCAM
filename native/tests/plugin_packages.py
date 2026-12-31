#!/usr/bin/env python3
"""Verify the private plugin bundles by reading the generated files offline."""
import json
from pathlib import Path, PurePosixPath
import runpy
from shutil import copyfile
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "plugins/qcam"
BUILDER = "tools/build_plugins.py"
MARKETPLACE = "Create-Mill-Marketplace"
MARKETPLACE_MANIFESTS = {".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"}
SERVER = {"server/index.js", "server/review.js", "server/summary.js", "server/review.html"}
SKILL = "skills/qcam-review/SKILL.md"
PLUGIN_ICON = "assets/icon.png"
CHAT = {"plugin.json", SKILL, "LICENSE", PLUGIN_ICON}
DESKTOP = CHAT | SERVER | {"mcp.json"}
MCPB = SERVER | {"manifest.json", "LICENSE", "icon.png"}
CLAUDE = {".claude-plugin/plugin.json", ".mcp.json", "README.md"}
MARKETPLACE_FILES = MARKETPLACE_MANIFESTS | {"README.md", "LICENSE"} | {
    f"plugins/qcam/{name}" for name in DESKTOP | CLAUDE
}
OUTPUTS = {"Create-Mill.mcpb", "Create-Mill-Desktop.zip", "Create-Mill-Chat.zip", MARKETPLACE,
           f"{MARKETPLACE}.zip", "README.md"}
OUTPUT_FILES = (OUTPUTS - {MARKETPLACE}) | {f"{MARKETPLACE}/{name}" for name in MARKETPLACE_FILES}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def require_inventory(actual, expected, label):
    actual = set(actual)
    require(actual == expected,
            f"{label} inventory differs. Missing {sorted(expected - actual)}. "
            f"Unexpected {sorted(actual - expected)}.")


def read_archive(path, expected):
    require(path.is_file() and not path.is_symlink(), f"Missing archive {path.name}")
    with ZipFile(path) as archive:
        require_inventory(archive.namelist(), expected, path.name)
        require(len(archive.infolist()) == len(expected), f"Duplicate members in {path.name}")
        for member in archive.infolist():
            mode = stat.S_IFMT(member.external_attr >> 16)
            require(mode in (0, stat.S_IFREG), f"Non-file member {member.filename} in {path.name}")
        return {name: archive.read(name) for name in archive.namelist()}


def read_tree(path, expected):
    require(path.is_dir() and not path.is_symlink(), f"Missing directory {path.name}")
    directories = set()
    files = {}
    for entry in path.rglob("*"):
        require(not entry.is_symlink(), f"Unexpected link in {path.name}")
        name = entry.relative_to(path).as_posix()
        if entry.is_dir():
            directories.add(name)
        else:
            require(entry.is_file(), f"Unexpected entry in {path.name}")
            files[name] = entry.read_bytes()
    require_inventory(files, expected, path.name)
    parents = {parent.as_posix() for name in expected for parent in PurePosixPath(name).parents}
    require_inventory(directories, parents - {"."}, f"{path.name} directories")
    return files


def matches_source(files, root, names, label):
    for name in sorted(names):
        require(files[name] == (root / name).read_bytes(), f"{label} changed {name}")


def check_plugin_manifest(files, name):
    record = json.loads(files["plugin.json"])
    expected = json.loads((SOURCE / "plugin.json").read_bytes())
    require(record["name"] == name, f"Wrong plugin name for {name}")
    interface = record["extensions"]["com.openai"]["interface"]
    title = "Create Mill Chat" if name == "qcam-chat" else "Create Mill"
    require(interface["displayName"] == title, "Incorrect Create Mill plugin name")
    for icon_field in ("logo", "composerIcon"):
        icon_path = interface[icon_field]
        require(icon_path == f"./{PLUGIN_ICON}" and PLUGIN_ICON in files,
                f"{name} {icon_field} does not identify the packaged icon")
        expected["extensions"]["com.openai"]["interface"][icon_field] = icon_path
    if name == "qcam-chat":
        require(all(record[key] == expected[key] for key in ("$schema", "version", "license")),
                "Chat manifest changed plugin schema, version or license")
        require(not {"mcp", "mcpServers", "server", "tools"} & record.keys(),
                "Chat manifest registers server functionality")
    else:
        require(record == expected, f"Unexpected manifest fields for {name}")


def check_mcp_manifest(files, manifest_path, root_variable):
    record = json.loads(files[manifest_path])
    mcp = record["mcpServers"]["qcam"]
    require(mcp["type"] == "stdio" and mcp["command"] == "node", f"Changed {manifest_path} launch")
    require(mcp["args"] == [f"{root_variable}/server/index.js"] and "server/index.js" in files,
            f"{manifest_path} does not launch the packaged server")


def check_bundles(directory):
    require_inventory((entry.name for entry in directory.iterdir()), OUTPUTS, "Build output")
    mcpb = read_archive(directory / "Create-Mill.mcpb", MCPB)
    desktop = read_archive(directory / "Create-Mill-Desktop.zip", DESKTOP)
    chat = read_archive(directory / "Create-Mill-Chat.zip", CHAT)
    marketplace = read_tree(directory / MARKETPLACE, MARKETPLACE_FILES)
    require(read_archive(directory / f"{MARKETPLACE}.zip", MARKETPLACE_FILES) == marketplace,
            "Marketplace archive differs from the direct contents of its folder")
    require(all(marketplace[f"plugins/qcam/{name}"] == data for name, data in desktop.items()),
            "Marketplace's Create Mill plugin differs from the desktop bundle")

    for label, files in (("MCPB", mcpb), ("Desktop", desktop), ("Chat", chat),
                         ("Marketplace", marketplace)):
        matches_source(files, ROOT, {"LICENSE"}, label)
    matches_source(mcpb, SOURCE, SERVER, "MCPB")
    matches_source(desktop, SOURCE, SERVER | {SKILL, "mcp.json"}, "Desktop")
    matches_source(chat, SOURCE, {SKILL}, "Chat")
    matches_source(marketplace, ROOT, MARKETPLACE_MANIFESTS, "Marketplace")
    readme = (ROOT / "docs/plugins.md").read_bytes()
    require(marketplace["README.md"] == readme and (directory / "README.md").read_bytes() == readme,
            "Bundled README differs from the plugin documentation")

    mcpb_manifest = json.loads(mcpb["manifest.json"])
    expected = json.loads((SOURCE / "manifest.json").read_bytes())
    require(mcpb_manifest["icon"] == "icon.png" and "icon.png" in mcpb,
            "MCPB manifest does not identify the packaged icon")
    expected["icon"] = mcpb_manifest["icon"]
    require(mcpb_manifest == expected, "Unexpected MCPB manifest fields")
    server = mcpb_manifest["server"]
    require(mcpb_manifest["display_name"] == "Create Mill", "Incorrect Claude extension name")
    require(mcpb_manifest["name"] == "qcam" and server["type"] == "node"
            and server["mcp_config"]["command"] == "node", "Changed MCPB plugin identity or launch")
    require(server["entry_point"] == "server/index.js" and server["entry_point"] in mcpb,
            "MCPB entry point does not identify the packaged server")
    require(server["mcp_config"]["args"] == ["${__dirname}/server/index.js"],
            "MCPB launch does not identify the packaged server")
    check_plugin_manifest(desktop, "qcam")
    check_plugin_manifest(chat, "qcam-chat")
    check_mcp_manifest(desktop, "mcp.json", "${PLUGIN_ROOT}")
    market_plugin = {name: marketplace[f"plugins/qcam/{name}"] for name in DESKTOP | CLAUDE}
    matches_source(market_plugin, SOURCE, CLAUDE, "Marketplace's Claude plugin")
    local_manifest = json.loads(market_plugin[".claude-plugin/plugin.json"])
    require(local_manifest["name"] == "qcam", "Wrong marketplace plugin name for Claude")
    require(local_manifest["network"] == {"hosts": []}, "The local plugin declares no network hosts")
    introduction = market_plugin["README.md"].decode("utf-8")
    require(len(introduction.split()) >= 40 and all(key in introduction for key in
            ("Share review", "Stop sharing counts", "qcam_compare", "qcam_review", "Node.js", "same")),
            "Explain setup, tools, local access and revocation in the plugin directory")
    check_mcp_manifest(market_plugin, ".mcp.json", "${CLAUDE_PLUGIN_ROOT}")

    codex = json.loads(marketplace[".agents/plugins/marketplace.json"])["plugins"]
    catalog = json.loads(marketplace[".claude-plugin/marketplace.json"])
    require(catalog["name"] == "qcam-local" and catalog["metadata"]["description"].strip(),
            "Claude needs a named, described marketplace")
    claude = catalog["plugins"]
    require([(item["name"], item["source"]) for item in codex]
            == [("qcam", {"source": "local", "path": "./plugins/qcam"})],
            "Codex marketplace does not identify the packaged Create Mill plugin")
    require([(item["name"], item["source"]) for item in claude] == [("qcam", "./plugins/qcam")],
            "Claude marketplace does not identify the packaged Create Mill plugin")

    icon = mcpb["icon.png"]
    require(icon.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            and icon.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"), "Invalid plugin PNG")
    require(int.from_bytes(icon[16:20], "big") == int.from_bytes(icon[20:24], "big") == 512,
            "Expected a 512 px square mark")
    # Nominal density must also match when Qt is initialized in a desktop builder.
    # Density metadata alone can change the archive bytes without changing pixels.
    offset = 8
    while offset + 12 <= len(icon):
        length = int.from_bytes(icon[offset:offset+4], "big")
        if icon[offset+4:offset+8] == b"pHYs":
            break
        offset += 12 + length
    require(icon[offset+4:offset+8] == b"pHYs" and length == 9
            and icon[offset+8:offset+17] == (3780).to_bytes(4, "big") * 2 + b"\x01",
            "Use the same 96 dpi density as the desktop plugin")
    require(icon == desktop[PLUGIN_ICON] == chat[PLUGIN_ICON], "Packaged icons differ")


def reject(build, destination, label):
    try:
        build(destination)
    except (ValueError, OSError):
        return
    raise AssertionError(f"Builder accepted {label}")


def check_rejections(build, temporary):
    existing = temporary / "existing"
    existing.mkdir()
    sentinel = existing / "sentinel.txt"
    sentinel.write_bytes(b"keep this file\n")
    reject(build, existing, "an existing directory")
    require(list(existing.iterdir()) == [sentinel], "Existing output inventory changed")
    reject(build, sentinel, "an existing file")
    require(sentinel.read_bytes() == b"keep this file\n", "Existing file changed")

    target = temporary / "missing"
    link = temporary / "output-link"
    link.symlink_to(target, target_is_directory=True)
    reject(build, link, "a dangling destination link")
    require(link.is_symlink() and not target.exists(), "Destination link or target changed")
    parent_link = temporary / "parent-link"
    parent_link.symlink_to(existing, target_is_directory=True)
    reject(build, parent_link / "new", "a destination with a symlinked parent")
    require(list(existing.iterdir()) == [sentinel], "Symlinked parent contents changed")

    # A regression against this mirror cannot write into the checkout under test.
    mirror = temporary / "source-mirror"
    names = (ROOT / "ALLOWLIST.txt").read_text(encoding="ascii").splitlines()
    for name in names:
        target = mirror / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / name, target)
    mirrored_build = runpy.run_path(str((mirror / BUILDER).resolve()))["build"]
    child = mirror / "unexpected-bundle"
    reject(mirrored_build, child, "a fresh destination inside the source tree")
    require(not child.exists() and not child.is_symlink(), "Rejected source path was created")


def main():
    build = runpy.run_path(str((ROOT / BUILDER).resolve()))["build"]
    with TemporaryDirectory(prefix="qcam-plugin-packages-") as folder:
        temporary = Path(folder).resolve()
        first = temporary / "first"
        second = temporary / "second"
        build(first)
        build(second)
        check_bundles(first)
        require(read_tree(first, OUTPUT_FILES) == read_tree(second, OUTPUT_FILES),
                "Plugin builds differ across output destinations")
        check_rejections(build, temporary)
    print("Plugin packages verified")


if __name__ == "__main__":
    main()
