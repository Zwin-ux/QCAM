"""Rerun local checks and emit one aggregate decision record and next brief."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import study


def check(cmd, pattern):
    result = subprocess.run(cmd, cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    print(result.stdout, end="")
    found = re.search(pattern, result.stdout)
    if result.returncode or not found:
        raise RuntimeError("Check failed")
    return found.group()


def run(geometry=False):
    folder = ROOT / "private/pilot"
    build = ROOT / "build/loop"
    (build / "runs").mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    summary = dict(utc=stamp, checks={}, pilot=None, targets=study.TARGET)
    ok = False
    try:
        cmd = [sys.executable, "-B", "scripts/check.py", "--step"]
        if geometry:
            cmd.append("--geometry")
        summary["checks"]["suite"] = check(cmd, r"Desktop checks: \d+ / failures: 0")
        summary["checks"]["blender"] = "passed" if geometry else "skipped"
        if (ROOT / "private/bench").exists():
            python = Path.home()/".qcam/ocp-7.7.2"/("Scripts/python.exe" if sys.platform=="win32" else "bin/python")
            summary["checks"]["public"] = check([python, "-B", "scripts/check_parts.py"],
                                                  r"\d+ of \d+ public parts passed")
        else:
            summary["checks"]["public"] = "skipped"
    except (OSError, RuntimeError):
        stage, task = "Regression", "Reproduce the failing check on a minimal fixture. Add a regression test and rerun."
    else:
        try:
            study.init(folder)
            summary["pilot"] = study.score(folder)
            stage, task = study.decision(summary["pilot"])
            ok = not summary["pilot"]["errors"]
        except (OSError, ValueError):
            stage, task = "Invalid evidence", "Check local consent, headers, labels, job codes and records before scoring again."
    summary.update(stage=stage, task=task, ok=ok)
    record = json.dumps(summary, indent=2, sort_keys=True, allow_nan=False)+"\n"
    (build/"runs"/(stamp+".json")).write_text(record, encoding="utf-8")
    (build/"latest.json").write_text(record, encoding="utf-8")
    brief = f"""# {stage}

Read GOAL.md, docs/suite.md and docs/requirements.md. Test the whole part review, then B1–B4.
Verify B5 on extracted packages separately. For B6 use only consented field evidence.
Keep the public release and customer study separate from demonstration results.

**Next task** — {task}

Work on one testable discrepancy. Use public or synthetic examples for software changes.
If field access is missing, record the gap and prepare a reproducible comparison without
inventing interviews, sending messages or treating a demo as a shop outcome. Change the
requirement only when evidence changes. Finish by running python3 -B scripts/loop.py.

```json
{record}```
"""
    (build/"NEXT.md").write_text(brief, encoding="utf-8")
    print(stage, task)
    return ok


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", action="store_true")
    sys.exit(0 if run(parser.parse_args().geometry) else 1)
