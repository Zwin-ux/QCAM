"""Stop during replacement of a genuine public STEP draft, then retry by owner."""
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qcam_core import catalog, inspection, setup_project as core
from qcam_native.qt_compat import QtCore
from qcam_native.recovery import DraftShelf


def stop(shelf,phase):
    path=Path(os.environ["QCAM_CHECK_STEP"])
    project,_=core.load(path,Path(os.environ["QCAM_READER_PYTHON"]),Event())
    doc=replace(project,inspection=inspection.Inspection(note=path.name))
    book,_=catalog.load(Path(os.environ["QCAM_CHECK_CATALOG"]))
    pin=next(e.current for e in book.entries().values() if not e.archived)
    record=shelf.new()
    if phase not in ("first", "install"):
        record.edit(doc,None,None)
    write=core._write_snapshot

    def halt(path,*args):
        result=write(path,*args)
        if (phase=="reserve" and path==record.marker or
                phase in ("first","input") and path.suffix==".qdraft" or
                phase=="journal" and path==record.path):
            os._exit(81)
        return result

    install=core._install_private_record

    def halt_after_install(source,destination):
        install(source,destination)
        if phase=="install" and destination==record.path:
            os._exit(81)  # Inside the staging context, before directory cleanup.

    with patch.object(core,"_install_private_record",side_effect=halt_after_install), \
            patch.object(core,"_write_snapshot",side_effect=halt):
        record.edit(doc,None,pin)
    raise AssertionError("The requested exit was never reached")


def resume(shelf,phase):
    slot,=shelf.retained()
    entries,failed=shelf.scan()
    assert not failed and len(entries)==int(phase!="first")
    if entries:
        assert entries[0].slot==slot and bool(entries[0].item)==(phase in ("journal","install"))
    shelf.retry(slot)
    assert not shelf.retained() and shelf.scan()==(entries,0)
    if entries:
        record,raw=shelf.open(entries[0])
        record.verify()
        inputs=json.loads(raw)["payload"]["inputs"]
        assert inputs==record.inputs[1][1] and len(list(record.root.glob("*.qdraft")))==1
        record.clear()
    assert not any(p.is_file() for p in shelf.root.rglob("*"))
    print("PASS owner retry after",phase,flush=True)


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Run without optimization")
    app=QtCore.QCoreApplication([])
    if len(sys.argv)==2:
        assert Path(".disposable").is_file()
        stop(DraftShelf(Path.cwd()/"Drafts"),sys.argv[1])
    else:
        phases=["first","reserve","input","journal"]
        if sys.platform=="darwin" or os.name=="nt":
            phases.append("install")
        for phase in phases:
            with TemporaryDirectory(prefix="review-input-") as tmp:
                root=Path(tmp)
                (root/".disposable").touch()
                code=subprocess.run([sys.executable,"-IB",str(Path(__file__).resolve()),phase],
                                    cwd=root,timeout=110).returncode
                assert code==81
                resume(DraftShelf(root/"Drafts"),phase)
        print("PASS interrupted input switches",len(phases))
