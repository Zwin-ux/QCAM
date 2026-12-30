"""Run one trusted QCAM check offscreen across all local checkouts for this user."""
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def command(args):
    if not args:
        raise SystemExit("Choose tests/<file>.py, scripts/loop.py or launch.py --smoke / --check.")
    target, *options = args
    relative = Path(target)
    path = ROOT / relative
    if (relative.is_absolute() or ".." in relative.parts or relative.suffix != ".py"
            or not (relative.parts[0] == "tests" or target in ("scripts/loop.py", "launch.py"))
            or not path.is_file() or path.resolve() != path):
        raise SystemExit("Choose a regular check script in this checkout.")
    for option in options:
        key = option.split("=", 1)[0]
        # argparse also accepts abbreviations of the loop's visible-window switch.
        if (key.startswith("--") and "--native".startswith(key)) or key in ("-platform", "--platform"):
            raise SystemExit("Only offscreen checks are supported.")
    if target == "launch.py" and options.count("--smoke") + options.count("--check") != 1:
        raise SystemExit("Use launch.py with --smoke or --check.")
    return [sys.executable, "-IB", str(path), *options]


def lock_directory():
    if sys.platform == "darwin":
        # Ignore shell-specific TMPDIR overrides so separate checkouts contend.
        root = Path(subprocess.check_output(
            ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], text=True).strip())
        info = root.lstat()
        if (root.is_absolute() and stat.S_ISDIR(info.st_mode)
                and info.st_uid == os.geteuid() and not info.st_mode & 0o077):
            return root
    elif sys.platform == "linux":
        info = Path("/tmp").lstat()
        if stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and info.st_mode & stat.S_ISVTX:
            return Path("/tmp")
    raise SystemExit("No supported temporary directory for exclusive checks.")


def main():
    cmd = command(sys.argv[1:])
    root = lock_directory()
    import fcntl
    path = root / f".qcam-quiet-{os.geteuid()}.lock"
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    # Never unlink the lock file. Closing the last descriptor releases the lock.
    with os.fdopen(os.open(path, flags, 0o600), "rb") as lock:
        fd = lock.fileno()
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise SystemExit("Unsafe check lock. No check started.")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another QCAM check is running.") from None
        if not os.path.samestat(path.lstat(), info):
            raise SystemExit("Check lock changed. No check started.")
        with TemporaryDirectory(dir=root, prefix="qcam-check-") as home:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QCAM_PYTHON=sys.executable,
                       HOME=home, TMPDIR=home, XDG_DATA_HOME=home, XDG_CACHE_HOME=home,
                       XDG_CONFIG_HOME=home)
            with subprocess.Popen(cmd, env=env, start_new_session=True, pass_fds=(fd,)) as child:
                try:
                    return child.wait()
                except KeyboardInterrupt:
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                    return 130


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, subprocess.SubprocessError):
        sys.exit("Cannot safely lock or run this QCAM check.")
