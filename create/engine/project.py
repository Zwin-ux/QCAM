"""Create one new, local model directory from a strictly validated parameter set."""

import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import zipfile

import exchange
import portable
import preview
import scad
import schema
import viewer

VERSION = "0.1.3"
# The report schema stays stable. Beta replay restores the old file headers and hashes.
REPORT_VERSION = "0.1.0"
OCP = "7.7.2"
FOLDER = "QCAM Models"


def _json(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode(
        "utf-8"
    )


def _root(parent):
    if parent is None:
        parent = Path.home() / FOLDER
    parent = Path(parent)
    parent.mkdir(mode=0o700, exist_ok=True)
    mode = parent.lstat()
    if not stat.S_ISDIR(mode.st_mode) or (
        hasattr(os, "getuid") and (mode.st_uid != os.getuid() or mode.st_mode & 0o022)
    ):
        raise PermissionError("The model folder needs a private, writable location.")
    return parent


def _write(path, data):
    with path.open("xb") as dest:
        dest.write(data)


def _bundle(path, data):
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(data):
            entry = zipfile.ZipInfo(name)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, data[name])


def has_step():
    try:
        return importlib.metadata.version("cadquery-ocp") == OCP
    except importlib.metadata.PackageNotFoundError:
        return False


def _export(spec, path, step, bundle, beta):
    files = {}
    solid = None
    if step:
        import exact

        solid = exact.build(spec, path, beta=beta)
        files["model.step"] = (path / "model.step").read_bytes()
    faces = portable.triangles(spec)
    _write(path / "model.stl", exchange.stl(faces, beta=beta))
    files["model.stl"] = (path / "model.stl").read_bytes()
    mesh = exchange.check_stl(files["model.stl"], spec)
    files["parameters.json"] = _json(dict(spec, units="mm"))
    files["model.scad"] = scad.source(spec, beta=beta).encode("utf-8")
    files["preview.png"] = preview.png(spec, faces)
    report = {
        "version": REPORT_VERSION,
        "kind": spec["kind"],
        "units": "mm",
        "nominal": schema.expected(spec),
        "step": solid,
        "stl": mesh,
        "step_kernel": "cadquery-ocp " + OCP if solid else None,
        "scope": "Nominal geometry only. No tolerance, fit, load, process or machine verification.",
        "sha256": {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
    }
    files["report.json"] = _json(report)
    files["model.html"] = viewer.assemble(spec, report, files, beta=beta)
    for name, data in files.items():
        if name not in ("model.step", "model.stl"):
            _write(path / name, data)
    if bundle:
        _bundle(path / "part.zip", files)
    return report


def generate(request, parent=None, *, mode="auto", bundle=True, beta=False):
    """Pass a trusted parent from the host only. No request can choose a path."""
    spec = schema.validate(request)
    if mode not in {"auto", "portable", "step"}:
        raise ValueError("Invalid output mode.")
    step = mode != "portable" and has_step()
    if mode == "step" and not step:
        raise RuntimeError("The exact geometry environment is unavailable.")
    path = Path(tempfile.mkdtemp(prefix=spec["kind"] + "-", dir=_root(parent)))
    try:
        report = _export(spec, path, step, bundle, beta)
        return path, report
    except BaseException:
        shutil.rmtree(path, ignore_errors=True)
        raise


def summary(path, report, desktop=False):
    where = "~/" + FOLDER + "/" + path.name if desktop else str(path)
    names = ["model.html", "preview.png", "model.stl", "model.scad", "parameters.json", "report.json"]
    if report["step"]:
        names.insert(1, "model.step")
    if (path / "part.zip").is_file():
        names.append("part.zip")
    return {
        "folder": where,
        "files": names,
        "size_mm": viewer.size_text(report["nominal"]["bounds_mm"]),
        "nominal_volume_mm3": round(report["nominal"]["volume_mm3"], 6),
        "stl_closed": report["stl"]["closed_edges"],
        "through_features": report["stl"]["through_features"],
        "step_reopened": bool(report["step"]),
        "scope": report["scope"],
    }
