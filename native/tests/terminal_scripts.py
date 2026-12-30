"""Exercise generated macOS handoffs against inert executables in a private home."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from qcam_native import terminal


def main():
    if sys.platform != "darwin":
        print("SKIP macOS Terminal scripts")
        return
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        home = root / "Engineer $review (local) & 'notes'"
        home.mkdir(mode=0o700)
        folder = home / ".local/bin"
        folder.mkdir(parents=True)
        resources = root / "Preview.app/Contents/Resources"
        resources.mkdir(parents=True)
        terminal.install(resources)
        env = {"HOME":str(home), "PATH":"/usr/bin:/bin", "LC_ALL":"C"}
        session = home / ".qcam-assistant"
        # Stub every client before anything can start. No login, open or user session.
        for name in ("codex","claude"):
            client = folder / name
            client.write_text('#!/bin/zsh -f\nprint -rl -- "$PWD" "${0:t}" "$@"\n')
            client.chmod(0o700)
        for (name, intent), text in terminal.COMMANDS.items():
            script = resources / "Terminal" / f"{name}-{intent}.command"
            data = script.read_text()
            assert data.startswith("#!/bin/zsh -f\n") and 'for directory in "$HOME/.local/bin" ' in data
            assert 'program="$candidate"' in data and 'exec "$program"' in data
            assert (folder / name).is_file() and os.access(folder / name, os.X_OK)
            result = subprocess.run([script], cwd=root, env=env, timeout=4, capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            assert result.stdout.splitlines() == [str(session), *text.split()], (name, intent, result.stdout)
            assert not result.stderr and not any(session.iterdir())
        session.rmdir()
        other = root / "other"
        other.mkdir(mode=0o700)
        session.symlink_to(other)
        for unsafe in ("link","wide"):
            if unsafe == "wide":
                session.unlink()
                session.mkdir(mode=0o700)
                session.chmod(0o755)
            result = subprocess.run([script], cwd=root, env=env, timeout=4, capture_output=True)
            assert result.returncode == 1 and not result.stdout and b"workspace" in result.stderr
        assert not any(other.iterdir())
    print("PASS four fixed Terminal scripts using inert clients, private workspace and two refusals")


if __name__ == "__main__":
    main()
