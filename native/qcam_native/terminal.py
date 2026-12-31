"""Fixed Terminal handoffs for a locally built macOS bundle."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess


_ARGUMENTS = {
    ("codex", "login"): ("codex", "login"),
    ("claude", "login"): ("claude", "auth", "login"),
    ("codex", "open"): ("codex",),
    ("claude", "open"): ("claude",),
}
COMMANDS = {action: " ".join(arguments) for action, arguments in _ARGUMENTS.items()}

_SYSTEM_CLIENT_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
_TERMINAL = "/System/Applications/Utilities/Terminal.app"
_SCRIPT_MODE = 0o700


def executable(client: str) -> Path | None:
    """Find an installed client at one of the supported locations."""
    if client not in ("codex", "claude"):
        return None
    try:
        home = Path.home()
    except (OSError, RuntimeError):
        home = None
    directories = [Path(path) for path in _SYSTEM_CLIENT_DIRS]
    if home is not None and home.is_absolute() and home != Path("/"):
        directories.insert(0, home / ".local" / "bin")
    for directory in directories:
        candidate = directory / client
        try:
            if stat.S_ISREG(candidate.stat().st_mode) and os.access(candidate, os.X_OK):
                return candidate
        except (OSError, ValueError):
            continue
    return None


def script(*, client: str, intent: str) -> bytes:
    """Render one launcher from the fixed command table."""
    program, *arguments = _ARGUMENTS[client, intent]
    invocation = " ".join(('exec "$program"', *arguments))
    system_directories = " ".join(_SYSTEM_CLIENT_DIRS)
    search_path = ":".join((*_SYSTEM_CLIENT_DIRS, "/usr/bin", "/bin", "/usr/sbin", "/sbin"))
    return rf"""#!/bin/zsh -f
umask 077

fail() {{
    print -ru2 -- "$1"
    exit 1
}}

if (( UID == 0 || UID != EUID )) || [[ $HOME != /* || $HOME == / || $HOME == *:* ]]; then
    fail 'Create Mill could not verify the local account.'
fi
/usr/bin/id -un >/dev/null 2>&1 || fail 'Create Mill could not verify the local account.'

zmodload -F zsh/stat b:zstat || fail 'Create Mill could not inspect the assistant workspace.'
typeset -A home_info workspace_info current_info
zstat -L -H home_info -- "$HOME" 2>/dev/null ||
    fail 'Create Mill could not verify the home directory.'
if (( home_info[uid] != UID || (home_info[mode] & 8#170022) != 8#040000 )); then
    fail 'Create Mill could not verify the home directory.'
fi

export PATH="$HOME/.local/bin:{search_path}"
program=''
for directory in "$HOME/.local/bin" {system_directories}; do
    candidate="$directory/{program}"
    if [[ -f "$candidate" && -x "$candidate" ]]; then
        program="$candidate"
        break
    fi
done
[[ -n "$program" ]] || fail 'The selected assistant CLI was not found.'

workspace="$HOME/.qcam-assistant"
if [[ ! -e "$workspace" && ! -L "$workspace" ]]; then
    /bin/mkdir -m 700 "$workspace" 2>/dev/null
fi
zstat -L -H workspace_info -- "$workspace" 2>/dev/null ||
    fail 'Create Mill could not inspect the assistant workspace.'
if (( workspace_info[uid] != UID || workspace_info[mode] != 8#040700 )); then
    fail 'Create Mill requires a private assistant workspace owned by the local account.'
fi

cd -P -- "$workspace" 2>/dev/null || fail 'Create Mill could not enter the assistant workspace.'
[[ "$PWD" == "$workspace" ]] || fail 'Create Mill could not verify the assistant workspace.'
zstat -L -H current_info -- . 2>/dev/null ||
    fail 'Create Mill could not verify the assistant workspace.'
if (( current_info[device] != workspace_info[device] ||
      current_info[inode] != workspace_info[inode] ||
      current_info[mode] != workspace_info[mode] ||
      current_info[uid] != UID )); then
    fail 'The assistant workspace changed.'
fi

listing=$(/bin/ls -led . 2>/dev/null) || fail 'Create Mill could not verify workspace permissions.'
[[ "$listing" != *$'\n'* ]] || fail 'Create Mill requires an assistant workspace without an ACL.'
{invocation}
""".encode("ascii")


def install(resources: Path) -> None:
    """Create only the four launcher files in a new Terminal resource directory."""
    if (
        resources.name != "Resources"
        or resources.parent.name != "Contents"
        or ".." in resources.parts
    ):
        raise ValueError("Choose the bundle's Contents/Resources directory.")
    for directory in (resources.parent.parent, resources.parent, resources):
        if not _trusted(directory.lstat(), stat.S_ISDIR):
            raise ValueError("Choose real, owner-controlled bundle directories.")
    folder = resources / "Terminal"
    folder.mkdir(mode=0o700)
    for client, intent in _ARGUMENTS:
        with (folder / f"{client}-{intent}.command").open("xb") as launcher:
            launcher.write(script(client=client, intent=intent))
            os.fchmod(launcher.fileno(), _SCRIPT_MODE)


def _trusted(details: os.stat_result, expected_type) -> bool:
    return (
        expected_type(details.st_mode)
        and details.st_uid in (0, os.getuid())
        and not details.st_mode & 0o022
    )


def _terminal_folder() -> Path | None:
    module = Path(__file__)
    if not module.is_absolute() or ".." in module.parts or module.parts[-5:] != (
        "Contents", "Resources", "App", "qcam_native", "terminal.py"
    ):
        return None
    package, app, resources, contents, bundle, *_ = module.parents
    if bundle.suffix != ".app":
        return None
    folder = resources / "Terminal"
    for directory in (bundle, contents, resources, app, package, folder):
        if not _trusted(directory.lstat(), stat.S_ISDIR):
            return None
    if not _trusted(module.lstat(), stat.S_ISREG):
        return None
    return folder


def _script_identity(details: os.stat_result) -> tuple[int, ...]:
    return (
        details.st_dev, details.st_ino, details.st_mode, details.st_nlink, details.st_uid,
        details.st_size, details.st_mtime_ns, details.st_ctime_ns,
    )


def _matches(path: Path, expected: bytes) -> bool:
    entry = path.lstat()
    if (
        not _trusted(entry, stat.S_ISREG)
        or stat.S_IMODE(entry.st_mode) != _SCRIPT_MODE
        or entry.st_nlink != 1
        or entry.st_size != len(expected)
    ):
        return False
    identity = _script_identity(entry)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
    with os.fdopen(os.open(path, flags), "rb") as launcher:
        if _script_identity(os.fstat(launcher.fileno())) != identity:
            return False
        return (
            launcher.read(len(expected) + 1) == expected
            and _script_identity(os.fstat(launcher.fileno())) == identity
            and _script_identity(path.lstat()) == identity
        )


def request(client: str, intent: str, platform: str) -> bool:
    """Return whether macOS accepted the request to open the fixed launcher."""
    if platform != "cocoa" or (client, intent) not in _ARGUMENTS or executable(client) is None:
        return False
    try:
        folder = _terminal_folder()
        if folder is None:
            return False
        launcher = folder / f"{client}-{intent}.command"
        if not _matches(launcher, script(client=client, intent=intent)):
            return False
        result = subprocess.run(
            ["/usr/bin/open", "-a", _TERMINAL, str(launcher)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return result.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
