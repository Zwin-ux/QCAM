"""Score consented, independently labeled local trials. Never output row contents."""
import csv
from datetime import datetime
import json
import math
import re
from statistics import median

from desktop.geometry import impact, reference

SHOPS = ("shop", "interviewees", "recurring", "accepted_price_and_scope", "permission")
JOBS = ("shop", "job", "revision", "labeled_utc", "expected_state", "expected_ops",
        "usual_seconds", "alternative_seconds", "qcam_seconds", "baselines_correct")
TARGET = dict(people=5, shops=3, recurring=2, jobs=10, usable=8, savings=30, commitments=2)
TABLES = {"shops.csv": SHOPS, "jobs.csv": JOBS}


class BadEvidence(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise BadEvidence(reason)


def init(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, header in TABLES.items():
        path = folder/name
        if not path.exists():
            with path.open("x", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(header)


def rows(folder, name):
    path = folder/name
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 200000,
            "Missing or oversized " + name)
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(tuple(reader.fieldnames or ()) == TABLES[name], "Header mismatch in " + name)
        for i, row in enumerate(reader, 2):
            require(None not in row and None not in row.values(), f"Wrong column count in {name} row {i}")
            for k in ("shop", "job", "revision"):
                if k in row:
                    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", row[k]), f"Invalid {k} in {name} row {i}")
            yield i, row


def ids(text):
    if text == "-":
        return set()
    pieces = text.split()
    require(pieces and all(re.fullmatch("[0-9]{1,10}", x) for x in pieces), "Expected IDs or a dash")
    result = set(map(int, pieces))
    require(len(result) == len(pieces), "Duplicate expected operation")
    return result


def matched_record(folder, job):
    # Only these fixed filenames are accepted. No paths supplied by an export.
    case = folder/job["shop"]/job["job"]
    path, record = case/"document.json", case/"review.qimpact"
    require(not any(p.is_symlink() for p in (case.parent, case, path, record)), "Unexpected link")
    if not path.is_file() or not record.is_file():
        return None
    require(record.stat().st_size <= reference.LIMIT, "Oversized record")
    doc = json.loads(record.read_text(encoding="utf-8"), object_pairs_hook=reference.unique)
    require(isinstance(doc, dict) and doc.get("schema") == impact.SCHEMA and doc.get("practice") is False,
            "Practice or invalid record")
    observed = doc["inputs"]
    require(observed["job"] == job["job"] and observed["revision"] == job["revision"], "Wrong job or revision")
    fmt = "%Y-%m-%d %H:%M:%S"
    require(datetime.strptime(job["labeled_utc"], fmt) < datetime.strptime(doc["saved"], fmt),
            "Independent labels must predate saved results")
    replay = reference.read(path, dict(observed, row=doc["row"], digest=doc["digest"]))
    require(all(doc.get(k) == v for k, v in replay.items()), "Stale record or changed result")
    return replay


def score(folder):
    metrics = dict.fromkeys(TARGET, 0)
    metrics.update(savings=None, errors=0, missed=0, extra=0, changed=0, within=0, unresolved=0,
                   incomplete=0, timed_shops=0)
    shops, jobs, timed, times = set(), set(), set(), []
    for line, row in rows(folder, "shops.csv"):
        key = row["shop"].casefold()
        require(key not in shops and row["permission"] == "yes" and
                all(row[n] in ("yes", "no") for n in SHOPS[2:4]) and
                re.fullmatch(r"[1-9][0-9]?", row["interviewees"]), f"Check consent or entries in shops.csv row {line}")
        shops.add(key)
        metrics["people"] += int(row["interviewees"])
        metrics["recurring"] += row["recurring"] == "yes"
        metrics["commitments"] += row["accepted_price_and_scope"] == "yes"
    metrics["shops"] = len(shops)
    for line, row in rows(folder, "jobs.csv"):
        shop, job = row["shop"].casefold(), row["job"].casefold()
        require(shop in shops and (shop, job) not in jobs, f"Unknown shop or repeated job in jobs.csv row {line}")
        jobs.add((shop, job))
        metrics["jobs"] += 1
        try:
            expected, assigned = row["expected_state"], ids(row["expected_ops"])
            require(expected in ("within", "changed", "unresolved") and
                    bool(assigned) == (expected == "changed"), "Invalid expectation")
            observed = matched_record(folder, row)
            if observed is None:
                metrics["incomplete"] += 1
                continue
            actual = set(observed["affected"])
            metrics["missed"] += len(assigned - actual)
            metrics["extra"] += len(actual - assigned)
            if observed["state"] != expected or assigned != actual:
                metrics["errors"] += 1
                continue
            if expected == "unresolved" or observed["unlinked"]:
                metrics["unresolved"] += 1
                continue
            require(row["baselines_correct"] in ("yes", "no", ""), "Invalid baseline flag")
            seconds = [float(row[k] or 0) for k in JOBS[6:9]]
            require(all(math.isfinite(t) and 0 <= t <= 86400 for t in seconds), "Invalid time")
            if row["baselines_correct"] != "yes" or min(seconds) <= 0:
                metrics["incomplete"] += 1
                continue
            times.append(100 * (1 - seconds[2]/min(seconds[:2])))
            timed.add(shop)
            metrics[expected] += 1
        except (KeyError, TypeError, ValueError, OverflowError, OSError, RecursionError) as exc:
            raise BadEvidence(f"Check jobs.csv row {line} and its original export, labels and record.") from exc
    metrics.update(usable=len(times), timed_shops=len(timed), savings=median(times) if times else None)
    return metrics


def decision(m):
    if m["errors"]:
        return "Investigate", "Replay each incorrect operation list before any further pilot work."
    if m["people"] < TARGET["people"] or m["shops"] < TARGET["shops"]:
        return "Discovery", "Document the last repeat-job interruption before mentioning tooling. Ask what changed and who found it."
    if m["recurring"] < TARGET["recurring"]:
        return "Redirect", "Stop this hypothesis. Review the most frequent independently reported cause."
    if m["jobs"] < TARGET["jobs"]:
        return "Replay", "Collect independently labeled completed jobs, including an unchanged control."
    if (m["usable"] < max(TARGET["usable"], math.ceil(0.8*m["jobs"])) or
            not m["changed"] or not m["within"] or m["timed_shops"] < 2):
        return "Evidence gap", "Resolve missing measurements or timings. Require both changed and unchanged cases from at least two shops overall."
    if m["savings"] < TARGET["savings"]:
        return "Reconsider", "Compare review steps with the faster baseline. Do not expand the product on this evidence."
    if m["commitments"] < TARGET["commitments"]:
        return "Commercial test", "Confirm a specific price and scope with two independent decision makers."
    return "Pilot review", "Have a person verify the original evidence and scope before deciding on a limited paid trial."
