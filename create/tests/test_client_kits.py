"""Check the actual portable client files without installing or contacting a provider."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import library
from studio import language


class ClientKits(unittest.TestCase):
    def test_chatgpt_and_claude_hand_off_the_same_part(self):
        with TemporaryDirectory() as base:
            home = Path(base).resolve()
            env = dict(os.environ, HOME=base, USERPROFILE=base)
            kits = home / "clients"
            builder = Path(__file__).resolve().parents[1] / "tools/package.py"
            subprocess.run(
                [sys.executable, "-IB", str(builder), str(kits)],
                env=env,
                cwd=home,
                check=True,
                capture_output=True,
                timeout=30,
            )
            for line in (kits / "SHA256SUMS.txt").read_text().splitlines():
                digest, name = line.split()
                self.assertTrue(name.startswith("Create-"))
                self.assertEqual(sha256((kits / name).read_bytes()).hexdigest(), digest)

            spec = dict(library.find("P08")["example"]["spec"], slot_length=66, units="mm")
            outputs = []
            for client in ("ChatGPT", "Claude"):
                dest = home / client
                with ZipFile(kits / f"Create-{client}.zip") as archive:
                    archive.extractall(dest)
                manifest = "plugin.json" if client == "ChatGPT" else ".claude-plugin/plugin.json"
                plugin = json.loads((dest / manifest).read_bytes())
                self.assertEqual(plugin["name"], "create")
                if client == "ChatGPT":
                    self.assertEqual(plugin["extensions"]["com.openai"]["interface"]["displayName"], "Create")
                skill = dest / "skills/create"
                self.assertIn("name: create\n", (skill / "SKILL.md").read_text())
                entry = skill / "engine/create.py"
                example = subprocess.run(
                    [sys.executable, "-IB", str(entry), "--chat", "--portable", "--example", "P08"],
                    stdin=subprocess.DEVNULL,
                    cwd=dest,
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=45,
                )
                original = Path(json.loads(example.stdout)["folder"]) / "parameters.json"
                self.assertEqual(language.part_file(original.read_bytes()), dict(spec, slot_length=62))
                result = subprocess.run(
                    [
                        sys.executable,
                        "-IB",
                        str(entry),
                        "--chat",
                        "--portable",
                        "--export",
                        "all",
                        "--compare",
                    ],
                    input=original.read_bytes().replace(b"\n", b"") + b"\n" + json.dumps(spec).encode(),
                    cwd=dest,
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=45,
                )
                files = json.loads(result.stdout)["exports"]
                output = Path(files["folder"])
                self.assertEqual(output.parent, dest / "Create Models")
                self.assertEqual(language.part_file((output / "model.qpart").read_bytes()), spec)
                page = (output / "compare.html").read_bytes()
                self.assertIn(b"rev-01.qpart", page)
                self.assertIn(b"rev-02.qpart", page)
                self.assertNotIn(b"rev-01.step", page)
                outputs.append((output / "exports.zip").read_bytes())
            self.assertEqual(outputs[0], outputs[1])
