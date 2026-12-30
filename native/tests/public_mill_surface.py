"""Measure a local paint of public reliefs under isolated Qt, with no live device."""
import argparse
from pathlib import Path
import runpy
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "launch.py"))["verify"]()
sys.path.insert(0, str(ROOT))
from PySide6.QtTest import QTest
from qcam_core import mill_material, mill_study, mill_source
from qcam_native.mill_player import Player
from qcam_native.qt_compat import Qt, QtCore as C, QtWidgets as W


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs",type=Path)
    parser.add_argument("--views",type=Path)
    args = parser.parse_args()
    base = args.inputs.resolve()
    if args.views:
        assert not args.views.resolve().is_relative_to(ROOT) and not args.views.resolve().is_relative_to(base)
        args.views.mkdir(mode=0o700,parents=True,exist_ok=True)
    app = W.QApplication([])
    player = Player()
    player.resize(1350,795)
    player.show()
    QTest.qWait(45)
    v = player.view
    for digest,item in mill_material.SOURCES.items():
        path = base/"camotics"/item.path
        session = mill_source.Session()
        session.open(path)
        assert session.original.digest==digest
        raw = session.original.data
        study = mill_study.build(raw,raw,session.revision,mill_study.suggested(digest),
                                 material=mill_material.document(path,digest))
        player.bind(study,session)
        player.display.setCurrentIndex(1)
        player.seek(len(player.events)-1)
        QTest.qWait(40)
        name = Path(item.companion).stem
        for pose in ("Iso","XY","XZ"):
            v.view(pose)
            QTest.qWait(25)
            if args.views:
                assert v.grab().save(str(args.views/f"{name}-{pose}.png"))
            samples=[]
            for _ in range(6):
                t=perf_counter()
                v.redraw()
                rendered=v.grab()
                samples.append((perf_counter()-t)*1000)
                assert not rendered.isNull()
            print(name,pose,v.width(),v.height(),"median ms",round(median(samples),2),flush=True)
            if pose=="Iso":
                v.playing = True
                times = []
                for _ in range(8):
                    started = perf_counter()
                    v.redraw()
                    v.grab()
                    times.append((perf_counter()-started)*1000)
                print(name,"interactive median ms",round(median(times),2),flush=True)
                v.playing = False
            elif pose=="XY":
                sample = player.surface
                key = sample.cursor.ids[0]
                x,y,z,d = sample.probe(key)
                assert z<sample.stock.hi[2] and abs(z+d-sample.stock.hi[2])<1e-10
                location = v._map((x,y,z))
                assert sample.cell(v,location)==key
                assert sample.first_cut(v,location) is not None
                # Successive projects fit at the same screen centre. Qt can
                # coalesce a stationary cursor after the old hover was cleared.
                assert v.probe_pos is None
                middle = v._map(v.mid).toPoint()
                QTest.mouseMove(v,middle+C.QPoint(12,0))
                QTest.mouseMove(v,middle)
                QTest.qWait(35)
                assert v.probe_pos is not None and v.probe_pos.toPoint()==middle
                v.grab()
                assert "Depth" in v.accessibleDescription(), v.accessibleDescription()
            else:
                v.point = (sample.stock.lo[0],sample.stock.lo[1]-1,sample.stock.hi[2])
                v.redraw()
                v.grab()
                assert "outside stock" in v.accessibleDescription()
                v.point = v.mid
                v.redraw()
                v.grab()
                assert all(x in v.accessibleDescription() for x in ("Requested","Sample","Depth","×"))
        assert player.surface.cursor.volume>0
        player.seek(0)
        assert player.surface.cursor.volume==0
    player.close()


if __name__=="__main__":
    main()
