"""Offline review evidence, failure handling and geometric section checks."""
from dataclasses import replace
import json
from math import dist
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from tests import legacy_example as starter
from qcam_core import catalog, inspection as model, review_brief as brief, setup_project as core
from qcam_native.part_viewport import _project
from qcam_native.section import clip


READER = os.environ.get("QCAM_READER_PYTHON")


class InputChecks(unittest.TestCase):
    def test_count_fields_are_explicit(self):
        for state, record in (
            (model.Count(), {"state":"absent"}),
            (model.Count("null"), {"state":"null","value":None}),
            (model.Count("present",0), {"state":"present","value":0}),
            (model.Count("unread"), {"state":"unread"}),
            (model.Count("unsupported"), {"state":"unsupported"}),
        ):
            self.assertEqual(state.record(),record)
            obj=model.Inspection(count=state)
            self.assertEqual(model.Inspection.restore(obj.record()),obj)
        for value in (None, -1, True, False, 0., 1.5, "0", 1000000000):
            with self.assertRaises(core.SetupError):
                model.Count("present",value)
        for record in ({"state":"absent","value":None},{"state":"null"},{"state":"unread","value":0}):
            with self.assertRaises(core.SetupError):
                model.Inspection.restore(dict(model.Inspection().record(),count=record))

    def test_display_alias_is_not_a_storage_key(self):
        from qcam_native import provenance_panel
        self.assertEqual(model.reference_caption("CHC"),"Haas VF-2SS / Classic")
        self.assertEqual(tuple(k for k,_ in provenance_panel.PRODUCTS),model.PRODUCTS)
        self.assertEqual(provenance_panel.CONTROLS,(("NGC","NGC"),("Classic","CHC")))
        for bad in (dict(reference="CHC"),dict(product="FreeCAD"),dict(section="A"),
                    dict(annotations=1),dict(zoom=float("nan")),dict(note="\n")):
            with self.assertRaises(core.SetupError):
                model.Inspection(**bad)
        with self.assertRaises(core.SetupError):
            model.Declaration("A","1",None,None,support="unsupported")


@unittest.skipUnless(READER,"Requires the isolated STEP reader")
class InspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old=replace(starter.create(Path(READER),Event()),inspection=None)
        document=model.Declaration("Drawing","A","Mastercam","NGC",support="declared")
        state=model.Inspection("Fusion","Classic",document,model.Count("present",0),"X",True,1.15,"Inspect label")
        cls.doc=replace(cls.old,inspection=state,selection="feature:4")
        cls.pin=catalog.Snapshot("a"*32,"b"*32,1,
            catalog.Details("Divider","001","Component","",None,"pieces"))

    def test_independent_labels_and_declaration_identity(self):
        a=brief.observe(self.doc,None,self.pin)
        self.assertEqual(a["inspection"]["comparison"],"Labels differ")
        self.assertEqual(a["inspection"]["observed"]["format"],"STEP")
        self.assertEqual(a["reference"]["compatibility"],"E0")
        self.assertIsNone(a["material"]["value"])
        state=self.doc.inspection
        for changed in (replace(state,declaration=replace(state.declaration,revision="B")),
                        replace(state,reference=None),replace(state,product=None)):
            b=brief.observe(replace(self.doc,inspection=changed),None,self.pin)
            self.assertEqual(a["source"],b["source"])
            self.assertEqual(a["catalog"],b["catalog"])
            self.assertEqual(a["inspection"]["view"],b["inspection"]["view"])
            self.assertNotEqual(a["revision_sha256"],b["revision_sha256"])
        self.assertEqual(self.doc.inspection.declaration.revision,"A")

    def test_header_is_scoped_to_declarations(self):
        body=self.doc.primary
        raw=(b"ISO-10303-21;HEADER;/*FILE_NAME*/FILE_NAME('a','b',('person'),('org'),"
             b"'pre,process','Vendor''s system','extra');ENDSEC;")
        header=model.header(replace(body,raw=raw))
        self.assertEqual(header["preprocessor"],"pre,process")
        self.assertEqual(header["originating_system"],"Vendor's system")
        self.assertNotIn("person",json.dumps(header))
        self.assertEqual(model.header(replace(body,raw=b"ISO-10303-21;HEADER;ENDSEC;"+raw))["header"],"unread")
        self.assertEqual(model.header(replace(body,raw=raw[:41]))["header"],"unread")
        self.assertNotIn("product",header)

    def test_section_and_two_model_spans(self):
        body=self.doc.primary
        mesh=_project(body.mesh)
        sizes=model.spans(body)
        self.assertEqual([r["value"] for r in sizes],[48.,40.])
        self.assertEqual([r["keys"] for r in sizes],[["feature:1","feature:2"],["feature:3","feature:4"]])
        for r in sizes:
            points=[body.mesh["features"][int(key.split(":")[1])]["center"] for key in r["keys"]]
            self.assertEqual([list(p) for p in points],r["endpoints"])
            self.assertAlmostEqual(dist(*points),r["value"])
            self.assertEqual((r["units"],r["precision"]),("mm",2))
        for key in "XYZ":
            plane=model.plane(replace(self.doc,inspection=replace(self.doc.inspection,section=key)))
            part=clip(mesh,plane)
            axis,pos,sign=plane
            self.assertTrue(part.triangles)
            self.assertEqual(len(part.owners)*3,len(part.triangles))
            self.assertTrue(set(part.owners)<=set(mesh.owners))
            self.assertTrue(all(sign*(part.xyz[i][axis]-pos)<1e-7 for i in part.triangles+part.edges))
        self.assertEqual(mesh,_project(body.mesh))

    def test_no_relabeling_old_receipts_and_no_downgrade(self):
        for version,pin in ((brief.SCHEMA,None),(brief.PINNED,self.pin)):
            data=brief.encode(self.old,None,pin)
            self.assertEqual(json.loads(data)["payload"]["schema"],version)
            with patch.object(core,"_restore",return_value=self.old.primary):
                self.assertEqual(brief.encode(*brief.decode_complete(data,READER,Event())),data)
        with self.assertRaises(core.SetupError):
            core.encode(self.doc)
        for pin in (None,self.pin):
            data=brief.encode(self.doc,None,pin)
            with patch.object(core,"_restore",return_value=self.doc.primary):
                self.assertEqual(brief.encode(*brief.decode_complete(data,READER,Event())),data)

    def test_tamper_even_with_recomputed_digest(self):
        data=brief.encode(self.doc,None,self.pin)
        for field in ("pin","reader","section","missing","source","explicit-null"):
            obj=json.loads(data)
            body=obj["payload"]
            info=body["evidence"]["inspection"]
            if field=="pin":
                body["catalog"]["details"]["reference"]="1"
            elif field=="reader":
                info["observed"]["reader_sha256"]="0"*64
            elif field=="section":
                info["view"]["section"]["position_mm"]+=1
            elif field=="missing":
                del body["inspection"]["reference"]
            elif field=="source":
                body["inspection"]["declaration"]["revision"]="B"
            else:
                body["catalog"]=None
            obj["sha256"]=core.digest(core._json(body))
            with self.subTest(field=field),patch.object(core,"_restore",return_value=self.doc.primary):
                with self.assertRaises(core.SetupError):
                    brief.decode_complete(core._json(obj)+b"\n",READER,Event())

    def test_recovery_is_not_a_receipt(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"Tray.qdraft"
            brief.checkpoint(path,self.doc,None,self.pin)
            raw=path.read_bytes()
            with self.assertRaises(core.SetupError):
                brief.decode_complete(raw,READER,Event())
            with self.assertRaises(core.SetupError):
                brief.checkpoint(path,self.doc,None,None)
            self.assertEqual(path.read_bytes(),raw)
            with patch.object(core,"_restore",return_value=self.doc.primary):
                doc,stamp,stock,pin=brief.load_complete(path,READER,Event())
            self.assertIsNone(stamp)
            self.assertEqual((doc,stock,pin),(self.doc,None,self.pin))

    def test_no_overwrite_and_stale_preview(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"Review.qbrief"
            data=brief.encode(self.doc,None,self.pin)
            expected=core.digest(data)
            with self.assertRaises(core.SetupError):
                brief.save(path,self.doc,None,preview=expected)
            self.assertFalse(path.exists())
            self.assertEqual(brief.save(path,self.doc,None,pin=self.pin,preview=expected),expected)
            with self.assertRaises(core.SetupError):
                brief.save(path,self.doc,None,pin=self.pin,preview=expected)
            self.assertEqual(data,path.read_bytes())
            link=path.with_name("Link.qbrief")
            link.symlink_to(path)
            self.assertEqual(brief.reconcile(link,expected),"uncertain")

    def test_interrupted_before_and_after_commit(self):
        data=brief.encode(self.doc,None)
        expected=core.digest(data)
        write=core._write_snapshot
        with TemporaryDirectory() as folder:
            base=Path(folder)
            for outcome in ("absent","published","conflict"):
                path=base/(outcome+".qbrief")
                def interrupt(*args):
                    if outcome=="published":
                        write(*args)
                    if outcome=="conflict":
                        path.write_bytes(b"other")
                    raise OSError("lost acknowledgement")
                with patch.object(core,"_write_snapshot",side_effect=interrupt) as writer:
                    with self.assertRaises(brief.PublicationError) as result:
                        brief.save(path,self.doc,None,preview=expected)
                    self.assertEqual(writer.call_count,1)
                self.assertEqual((result.exception.status,result.exception.digest),(outcome,expected))
                self.assertEqual(path.read_bytes() if path.exists() else None,
                                 {"absent":None,"published":data,"conflict":b"other"}[outcome])

    def test_modified_stage_never_published(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"Review.qbrief"
            with patch.object(core,"read_bounded",return_value=b"changed"):
                with self.assertRaises(brief.PublicationError) as result:
                    brief.save(path,self.doc,None,preview=core.digest(brief.encode(self.doc,None)))
            self.assertEqual(result.exception.status,"absent")
            self.assertFalse(path.exists())
