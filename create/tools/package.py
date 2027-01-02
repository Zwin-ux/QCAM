"""Reproducible local marketplace and portable chat archives. No account changes."""

from hashlib import sha256
from pathlib import Path
import json
import os
import sys
import argparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "tools"))
import examples
import project

NAME = "create"
MARKET = "create-local"
FILE_ROOT = "plugins/" + NAME + "/"
SKILL = "skills/" + NAME + "/"
AUTHOR = {"name": "Create contributors"}
VERSION = project.VERSION
SUMMARY = "Create builds checked 3D plates, flanges and brackets and includes 100 engineering examples."
ENGINE = (
    "schema.py",
    "create.py",
    "library.py",
    "starter_recipes.py",
    "delivery_formats.py",
    "exact.py",
    "exchange.py",
    "portable.py",
    "project.py",
    "scad.py",
    "preview.py",
    "viewer.html",
    "viewer.js",
    "viewport.js",
    "compare.html",
    "compare.js",
    "viewer.py",
)
BASE = dict(name=NAME, version=VERSION, author=AUTHOR, license="MIT", description=SUMMARY)


def encoded(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()


def skills_index(rows):
    result = "# Engineering examples\n\nUse a case ID to read the exact specification and decision in the relevant JSON file.\n"
    for family in ("plate", "flange", "angle"):
        result += f"\n## {family.title()} cases in docs/{family}.json\n\n"
        for row in rows:
            if row["spec"]["kind"] == family:
                result += f"- **{row['id']}** · {row['title']} · {row['stage']} · {row['need']}\n"
    return result.encode("utf-8")


def openai(local):
    interface = dict(
        displayName="Create",
        shortDescription="Make a 3D part or draft a mechanical design brief",
        longDescription=SUMMARY
        + " Edit dimensions and export GLB, 3MF, STL or an editable part."
        + (" A verified local Open CASCADE installation also enables STEP." if local else ""),
        developerName=AUTHOR["name"],
        category="Productivity",
        brandColor="#103CF2",
        composerIcon="./assets/icon.png",
        logo="./assets/icon.png",
        defaultPrompt=[
            "Build P08 for Blender and 3MF."
            if local
            else "Build P08 for Blender and include the editable part.",
            "Turn F07 into a short interface PRD with a repeatable check.",
            "Build bracket A17 and explain its gauge clearance.",
        ],
    )
    return encoded(
        {
            "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
            **BASE,
            "keywords": ["cad", "mechanical-design", "engineering", "prd"],
            "extensions": {"com.openai": {"interface": interface}},
        }
    )


def server(token):
    return {
        "mcpServers": {
            "qcam-create": {
                "type": "stdio",
                "command": "python3",
                "args": ["-IB", token + "/engine/desktop.py"],
            }
        }
    }


def prefix(data, folder):
    return {folder + k: v for k, v in data.items()}


def marketplace(host):
    if host == "codex":
        return encoded(
            {
                "name": MARKET,
                "interface": {"displayName": "Create"},
                "plugins": [
                    {
                        "name": NAME,
                        "source": {"source": "local", "path": "./plugins/" + NAME},
                        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                        "category": "Productivity",
                    }
                ],
            }
        )
    return encoded(
        {
            "name": MARKET,
            "owner": AUTHOR,
            "metadata": {"description": SUMMARY},
            "plugins": [{"name": NAME, "source": "./plugins/" + NAME, "description": SUMMARY}],
        }
    )


def source(file):
    if file == "engine/starter_recipes.py":
        return (ROOT.parent / "connector" / "shared" / "starter_recipes.py").read_bytes()
    return (ROOT / file).read_bytes()


def packages():
    rows = examples.inspect()
    base = {name: source(name) for name in ("LICENSE", "assets/icon.png")}
    core = {
        **base,
        **{"engine/" + name: source("engine/" + name) for name in ENGINE},
        **{
            "docs/" + name + ".json": source("docs/" + name + ".json")
            for name in ("plate", "flange", "angle")
        },
    }
    portable = {
        **core,
        "SKILL.md": source("kit/chat.md"),
        "references/parameters.md": source("kit/parameters.md"),
        "references/index.md": skills_index(rows),
    }
    claude = encoded(dict(BASE, network={"hosts": []}))
    local = {
        **core,
        SKILL + "SKILL.md": source("kit/local.md"),
        "studio/__init__.py": source("studio/__init__.py"),
        "studio/language.py": source("studio/language.py"),
        SKILL + "references/parameters.md": source("kit/parameters.md"),
        **{"engine/" + name: source("engine/" + name) for name in ("desktop.py", "server.py")},
        "README.md": source("kit/desktop-readme.md"),
    }
    marketplace_plugin = {
        **local,
        "plugin.json": openai(True),
        "mcp.json": encoded(
            {"$schema": "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json", **server("${PLUGIN_ROOT}")}
        ),
        ".claude-plugin/plugin.json": claude,
        ".mcp.json": encoded(server("${CLAUDE_PLUGIN_ROOT}")),
    }
    market = {
        "LICENSE": base["LICENSE"],
        "README.md": local["README.md"],
        ".agents/plugins/marketplace.json": marketplace("codex"),
        ".claude-plugin/marketplace.json": marketplace("claude"),
        **prefix(marketplace_plugin, FILE_ROOT),
    }
    chat = {**base, "README.md": source("kit/chat-readme.md"), **prefix(portable, SKILL)}
    return {
        "Create-Marketplace": market,
        "Create-ChatGPT": {**chat, "plugin.json": openai(False)},
        "Create-Claude": {**chat, ".claude-plugin/plugin.json": claude},
        "Create-Skill": prefix(portable, NAME + "/"),
        "Create-Grok": {
            **local,
            ".cursor-plugin/plugin.json": encoded(BASE),
            "mcp.json": encoded(server("${CURSOR_PLUGIN_ROOT}")),
            ".mcp.json": encoded(server("${CLAUDE_PLUGIN_ROOT}")),
        },
    }


def release(target):
    ready = packages()
    target.mkdir(mode=0o700)
    for name, data in ready.items():
        if name in ("Create-Marketplace", "Create-Grok"):
            for rel, content in data.items():
                dest = target / name / rel
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                dest.write_bytes(content)
        archive = target / (name + ".zip")
        project._bundle(archive, data)
        print(name, len(data), archive.stat().st_size, sha256(archive.read_bytes()).hexdigest())
    hashes = [
        sha256(file.read_bytes()).hexdigest() + "  " + file.name + "\n"
        for file in sorted(target.glob("*.zip"))
    ]
    (target / "SHA256SUMS.txt").write_text("".join(hashes), encoding="ascii")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, help="New directory to write")
    release(parser.parse_args().target)
