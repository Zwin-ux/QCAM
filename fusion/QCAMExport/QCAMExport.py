"""Read the current Fusion document's tool library. Never change the CAM document."""
import json
from pathlib import Path

DIMS = ("DC", "SFDM", "LCF", "LB", "OAL", "RE", "TA", "shoulder-diameter")
SEGMENT = ("height", "lower-diameter", "upper-diameter")


def holder_copy(holder):
    """Keep segment dimensions without supplier metadata or assumed units."""
    if not isinstance(holder, dict):
        return {}
    segments = holder.get("segments")
    if not isinstance(segments, list) or len(segments) > 128:
        return {}
    unit = holder.get("unit")
    return {"unit": unit if unit in ("inches", "millimeters") else None,
            "segments": [{k: s[k] for k in SEGMENT if type(s.get(k)) in (int, float)}
                         if isinstance(s, dict) else {} for s in segments]}


def snapshot(raw):
    """Minimize exported fields. Omit names, paths, feeds, metadata and identifiers."""
    doc = json.loads(raw)
    rows = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 5000:
        raise ValueError("Expected a library of 1 to 5,000 rows.")
    data = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Unexpected tool row.")
        dims = row.get("geometry") or {}
        post = row.get("post-process") or {}
        if not isinstance(dims, dict) or not isinstance(post, dict):
            raise ValueError("Unexpected tool geometry or numbering.")
        tool = {
            "type": row.get("type") if row.get("type") == "flat end mill" else "unsupported",
            "unit": row.get("unit") if row.get("unit") in ("inches", "millimeters") else None,
            "geometry": {k: dims[k] for k in DIMS if type(dims.get(k)) in (int, float)},
        }
        # A malformed supplied value must never look like an omitted optional field.
        if any(k in dims and type(dims[k]) not in (int, float) for k in DIMS):
            tool["type"] = "unsupported"
        number = post.get("number")
        if type(number) in (int, float) and 0 < number < 100000 and int(number) == number:
            tool["post-process"] = {"number": int(number)}
        if "shaft" in row:
            shaft = row["shaft"]
            if not isinstance(shaft, dict) or shaft.get("segments", []) != []:
                tool["type"] = "unsupported"
        if "holder" in row:
            tool["holder"] = holder_copy(row["holder"])
        if row.get("type") == "holder":
            tool.update(holder_copy(row))
            tool["type"] = "holder"
        data.append(tool)
    return json.dumps({"qcam": 1, "data": data}, allow_nan=False, indent=2)


def document_snapshot(cam):
    """Pair document-local operation IDs with the exact enumerated tool object."""
    library = cam.documentToolLibrary
    if not 1 <= library.count <= 5000:
        raise ValueError("Unexpected document library size.")
    rows, links = [], {}
    for i in range(library.count):
        tool = library.item(i)
        rows.append(json.loads(tool.toJson()))
        for op in library.operationsByTool(tool):
            links.setdefault(op.operationId, set()).add(i+1)
    operations = []
    seen = set()
    for op in cam.allOperations:
        key = op.operationId
        if key in seen or len(seen) >= 10000:
            raise ValueError("Unexpected operation list.")
        seen.add(key)
        matches = links.get(key, set())
        state = ("suppressed" if op.isSuppressed else "missing path" if not op.hasToolpath
                 else "path present" if op.isToolpathValid else "invalid path")
        operations.append(dict(id=key, setup=op.parentSetup.operationId,
                               row=next(iter(matches)) if len(matches) == 1 else None, state=state))
    if links.keys() - seen:
        raise ValueError("Document operations changed during export.")
    data = json.loads(snapshot(json.dumps({"data": rows})))
    data.update(qcam=2, operations=operations)
    return json.dumps(data, allow_nan=False, indent=2)


def save_new(path, content):
    target = Path(path)
    if target.suffix.lower() != ".json":
        target = Path(str(target) + ".json")
    with target.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return target


def run(context):
    import adsk.core
    import adsk.cam  # Registers the CAM types in Fusion.

    app = adsk.core.Application.get()
    ui = app.userInterface
    try:
        doc = app.activeDocument
        cam = doc.products.itemByProductType("CAMProductType") if doc else None
        if not cam:
            ui.messageBox("Open a document with CAM tools in Manufacture first.")
            return
        content = document_snapshot(cam)
        dialog = ui.createFileDialog()
        dialog.title = "Save QCAM copy (tool geometry, holder segments and local operation IDs)"
        dialog.filter = "JSON files (*.json)"
        if dialog.showSave() != adsk.core.DialogResults.DialogOK:
            return
        save_new(dialog.filename, content)
        ui.messageBox("Review copy saved. Choose Open file… in QCAM to inspect the JSON.")
    except FileExistsError:
        ui.messageBox("That file exists. Run again with a new filename.")
    except (ValueError, TypeError, AttributeError, RuntimeError, OSError) as exc:
        ui.messageBox("QCAM could not export the document library. Check the tools and destination. "
                      + type(exc).__name__)
