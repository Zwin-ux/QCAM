"""Catalog behavior at the Qt boundary, including concurrent edits during confirmation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from qcam_core import catalog as cat
from qcam_native.qt_compat import QtWidgets as W
from qcam_native.workspace import MainWindow


class CatalogUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"My desk.qcatalog"
        self.w=MainWindow()
        self.addCleanup(self.w.deleteLater)
        self.p=self.w.catalog
        self.w.switch("catalog")
        self.data=cat.Catalog.new()
        for details in (
            cat.Details("Cable clip","A-01","Accessory","Desktop cord grouping",None,None),
            cat.Details("Desk organizer","D-01","Organizer","Natural cork",None,"pieces")):
            self.data=self.data.change("create",details=details)
        self.key=self.data.changes[-1].item_id
        cat.save(self.path,self.data)
        self.assertTrue(self.p.open_path(self.path))

    def test_search_returns_only_advertised_fields_and_stable_ids(self):
        self.assertIsNone(self.w.doc)
        for query in ("Desk","D-01",self.key.upper()):
            self.p.search.setText(query)
            self.assertEqual(self.p.items.count(),1)
            self.assertEqual(self.p.key,self.key)

    def test_other_writer_archives_item_while_switch_is_pending(self):
        self.p.search.setText("D-01")
        self.w.doc=SimpleNamespace(title="Synthetic tray")
        self.w.pin=self.data.entries()[self.data.changes[0].item_id].current
        def intervene(*args):
            cat.save(self.path,self.data.change("archive",self.key),self.p.stamp)
            return W.QMessageBox.Yes
        with patch.object(W.QMessageBox,"question",side_effect=intervene), \
             patch.object(self.w,"pin_item",return_value=True) as pin:
            self.assertFalse(self.p.attach())
            pin.assert_not_called()
        self.assertIn("changed",self.p.error.text())

    def test_empty_new_form_cancel_and_hidden_draft(self):
        self.p.begin_new()
        self.assertFalse(self.p.dirty)
        self.p.name.setText("Unsaved")
        self.assertTrue(self.p.dirty)
        self.assertFalse(self.p.open_path(self.path))
        self.w.switch("setup")
        with patch.object(W.QMessageBox,"question",return_value=W.QMessageBox.Cancel):
            self.assertFalse(self.w.close())
        self.assertEqual(self.w.mode,"catalog")
        self.assertEqual(self.p.name.text(),"Unsaved")
        self.p.cancel_edit()
        self.assertFalse(self.p.dirty)
        self.assertEqual(cat.load(self.path)[0],self.data)
