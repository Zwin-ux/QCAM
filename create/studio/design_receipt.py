"""One explicitly selected comparison design and its portable identity receipt."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import zipfile

from PySide6 import QtWidgets as W

from studio import design_build, documents


def export(view):
    key, pair, report = view.current, view.request, view.report
    if key not in ("before", "after") or not report or not view.bundle.isEnabled():
        return
    binding, frame = view.asset, view.canvas.meta
    side = "A" if key == "before" else "B"

    def source():
        view.ensure(pair)
        if (
            view.job
            or view.current != key
            or view.request is not pair
            or view.report is not report
            or view.asset is not binding
            or view.canvas.meta is not frame
            or not view.canvas.ready
            or view.canvas.problem
        ):
            raise ValueError
        entry = getattr(pair, key)
        raw, _, _ = design_build.export_inputs(
            "qdesign", entry.design(), Path(binding.name) / key, report[key]
        )
        if raw != entry.plan:
            raise ValueError
        return raw

    def recheck():
        if source() != raw:
            raise ValueError

    try:
        raw = source()
        digest = sha256(raw).hexdigest()
        choice = W.QMessageBox.question(
            view,
            "Export selected design?",
            f"Save side {side} ({key}) in mm, SHA-256 {digest[:16]}…? "
            "The ZIP contains its editable geometry and a receipt with side, units and full design hash. "
            "The other design and local names stay private.",
            W.QMessageBox.Yes | W.QMessageBox.Cancel,
            W.QMessageBox.Cancel,
        )
        if choice != W.QMessageBox.Yes:
            return
        recheck()
        name = f"Design-{side}-{digest[:12]}"
        receipt = dict(
            format="create.design.receipt/1",
            side=side,
            role=key,
            units="mm",
            file=name + ".qdesign",
            design_sha256=digest,
        )
        stream = BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr(receipt["file"], raw)
            archive.writestr("receipt.json", json.dumps(receipt, sort_keys=True, indent=2) + "\n")
        if documents.new_document(
            view, f"Save {side} with receipt", name + ".zip", stream.getvalue(), before_write=recheck
        ):
            view.message(f"Saved side {side} · {digest[:16]}… · Unzip to open the .qdesign file.")
    except (ValueError, OSError, AttributeError, KeyError, TypeError, RuntimeError):
        if not view.host._closing and view.page.review is view:
            view.message("Couldn’t save. Recheck the selected side and choose a new filename.", True)
