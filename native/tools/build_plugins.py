"""Create clean, offline plugin bundles in a new folder outside the source."""
import argparse
import json
import os
from pathlib import Path
import runpy
import sys


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "plugins/qcam/"
SERVER = ("server/index.js", "server/review.js", "server/summary.js", "server/review.html")
SKILL = "skills/qcam-review/SKILL.md"


def icon():
    """Draw the native mark directly into memory. No display or image files are needed."""
    sys.path.insert(0, str(ROOT))
    try:
        from qcam_native.identity import symbol
        from qcam_native.qt_compat import QtCore as C
        buf = C.QBuffer()
        # Qt defaults to a different density before a graphics application exists.
        # Fix the PNG density at 96 dpi in both command-line and desktop builds.
        image = symbol(512, tile=True)
        image.setDotsPerMeterX(3780)
        image.setDotsPerMeterY(3780)
        if not buf.open(C.QIODevice.WriteOnly) or not image.save(buf, "PNG"):
            raise OSError("Could not render the Create Mill icon.")
        return bytes(buf.data())
    finally:
        sys.path.pop(0)


def manifest(record):
    return (json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def portable(source, *, chat=False):
    record = json.loads(source[PLUGIN + "plugin.json"])
    ui = record["extensions"]["com.openai"]["interface"]
    ui["composerIcon"] = ui["logo"] = "./assets/icon.png"
    if chat:
        record["name"] = "qcam-chat"
        record["description"] = "Explain or compare Create Mill summaries you paste into chat."
        ui.update(displayName="Create Mill Chat", shortDescription=record["description"],
                  longDescription="Copy a summary from Code → Share review in Create Mill. Paste it into your "
                                  "chat to discuss feature counts, opening coverage or virtual mill results.",
                  defaultPrompt=["What should I check first in this pasted Create Mill summary?",
                                 "Compare these two pasted Create Mill summaries."])
        ui.pop("capabilities", None)
    return manifest(record)


def packages(source, archive):
    """Select specific inputs by name. Never bundle a workspace or an installed client."""
    shared = {"LICENSE": source["LICENSE"]}
    image = icon()
    server = {name: source[PLUGIN + name] for name in SERVER}
    mcpb = json.loads(source[PLUGIN + "manifest.json"])
    mcpb["icon"] = "icon.png"
    extension = {**shared, "icon.png": image, **server, "manifest.json": manifest(mcpb)}
    skill = {**shared, SKILL: source[PLUGIN + SKILL], "assets/icon.png": image}
    chat = {**skill, "plugin.json": portable(source, chat=True)}
    desktop = {**skill, "plugin.json": portable(source), "mcp.json": source[PLUGIN + "mcp.json"], **server}
    readme = source["docs/plugins.md"]
    marketplace = {**shared, "README.md": readme, **{PLUGIN + key: value for key, value in desktop.items()}}
    for name in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json",
                 PLUGIN + ".claude-plugin/plugin.json", PLUGIN + ".mcp.json", PLUGIN + "README.md"):
        marketplace[name] = source[name]

    def pack(files):
        return archive(dict(sorted(files.items())))

    return {"README.md": readme, "Create-Mill.mcpb": pack(extension), "Create-Mill-Desktop.zip": pack(desktop),
            "Create-Mill-Chat.zip": pack(chat), "Create-Mill-Marketplace.zip": pack(marketplace),
            **{"Create-Mill-Marketplace/" + key: value for key, value in marketplace.items()}}


def build(destination):
    folder = Path(destination).absolute()
    if (folder.is_symlink() or folder.exists() or not folder.parent.is_dir()
            or folder.resolve() != Path(os.path.abspath(folder)) or folder.resolve().is_relative_to(ROOT)):
        raise ValueError("Use a new folder outside the checkout with an existing, unlinked parent.")
    packager = runpy.run_path(str(ROOT / "tools/package.py"))
    outputs = packages(packager["inputs"](), packager["archive"])
    folder.mkdir(mode=0o700)
    for name, data in outputs.items():
        path = folder / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.resolve() != folder.resolve() / name:
            raise OSError("Plugin output directory changed during the build.")
        with path.open("xb") as stream:
            stream.write(data)
        if path.read_bytes() != data:
            raise OSError("Plugin readback failed.")


if __name__ == "__main__":
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise SystemExit("Use the Create Mill UI Python with -I -B.")
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        build(args.destination)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print("Create Mill plugins ready in", args.destination.name)
