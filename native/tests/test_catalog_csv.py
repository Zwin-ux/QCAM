"""Isolated fixtures for the descriptive catalog. No external inventory required."""
import csv
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from tests import legacy_example as starter
from qcam_core import catalog as cat, catalog_csv as inv, review_brief as brief, setup_project as core

READER = os.environ.get("QCAM_READER_PYTHON")
COLUMNS = "name,reference,category,description,quantity,units\n"
ONE = "Desk tray,001,Organizer,Cork,,pieces\n"
TWO = "Cord clip,002,Accessory,Black,0,pieces\n"


class BulkTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"Desk.qcatalog"
        self.file = self.path.with_suffix(".csv")
        self.out = self.file.with_name("out.csv")
        self.empty = cat.Catalog.new()

    def plan(self, text, book=None):
        self.file.write_bytes(text.encode("utf-8"))
        s = inv.read(self.file)
        return inv.review(s, inv.suggest(s), book or self.empty)

    def initial(self):
        return self.plan(COLUMNS+ONE+TWO).apply(self.path, None)

    def test_bom_quoted_delimiters_and_amounts(self):
        for delim in (",", "\t", ";"):
            row = delim.join(['"Cork, small"', "0004", "Material", '"Étage ""A""\r\nsecond"', "2.100", "m"])
            p = self.plan("\ufeff" + COLUMNS.replace(",", delim) + row)
            self.assertEqual(p.rows[0].details, cat.Details('Cork, small', '0004', 'Material',
                             'Étage "A"\nsecond', '2.100', 'm'))
            self.assertEqual(p.source.delimiter, delim)
        book, _ = self.initial()
        self.assertEqual([e.details.quantity for e in book.changes], [None, "0"])

    def test_bad_structures_and_limits(self):
        for raw in (b"", b"id\n", b"\xff", b"name,name\nx,y", b"Name,naME\nx,y",
                    b"n,,m\nx,y,z", b"n\n\x00", b'heading\nn"am"e', b'name\n"unclosed',
                    b'name,qty;id\nabc', b'name,qcam_item_id\nx,x', b'a,'*64+b'b\n1',
                    b'name\n'+b'n\n'*10001, b'x'*(cat.LIMIT+1)):
            self.file.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaises(ValueError):
                inv.read(self.file)
        self.out.symlink_to(self.file)
        with self.assertRaises(ValueError):
            inv.read(self.out)
        self.assertFalse(self.path.exists())

    def test_row_validation_does_not_coerce(self):
        src = COLUMNS+ONE+TWO
        for q in ("01", "-1", "2.1", "0.0", "1e3", " 0", "=1+1", "error"):
            src += f"Tray,x{len(src)},Organizer,,{q},pieces\n"
        p = self.plan(src + "short,row\n" + "Tray,z,Unknown,,1,units\n")
        self.assertEqual(p.counts, {"Add":2, "Invalid":10})
        with self.assertRaises(cat.CatalogError):
            p.apply(self.path, None)
        self.assertFalse(self.path.exists())
        self.assertEqual(len(p.apply(self.path, None, skip_issues=True)[0].changes), 2)

    def test_mapped_flags_and_duplicate_groups(self):
        input_text = ("Name,SKU,qty,deleted,present,status\nDesk,aa,0,0,1,active\n"
                      "Desk,AA,0,0,1,active\nClip,bb,1,1,1,active\nSleeve,cc,,no,no,active\n"
                      "Tray,dd,4,false,yes,archived\nLoop,ee,1,no,?,active\nCork,ff,3,no,1,active")
        source = self.plan(input_text).source
        m = replace(inv.suggest(source), fixed_category="Component", fixed_units="pieces")
        p = inv.review(source, m, self.empty)
        self.assertEqual(p.counts, {"Conflict":2, "Excluded":3, "Invalid":1, "Add":1})
        for bad in (replace(m, reference="deleted"), replace(m, description="Name"),
                    replace(m, category="not in file"), inv.Mapping()):
            with self.assertRaises(cat.CatalogError):
                inv.review(source, bad, self.empty)

    def test_identical_copies_require_opt_in_and_check_unmapped_columns(self):
        text = ("name,sku,category,qty,units,box\n" +
                "Loop,L,Accessory,2,pieces,Blue\n" * 3 +
                "Tray,T,Organizer,1,pieces,A\nTray,T,Organizer,1,pieces,B\n")
        guarded = self.plan(text)
        self.assertEqual(guarded.identical_groups, 1)
        self.assertEqual(guarded.counts, {"Conflict":5})
        self.assertIn("All source columns match",guarded.rows[0].reason)
        self.assertIn("box",guarded.rows[-1].reason)
        chosen = inv.review(guarded.source,guarded.mapping,self.empty,keep_one=True)
        self.assertEqual(chosen.counts, {"Add":1,"Excluded":2,"Conflict":2})
        self.assertIn("row 2",chosen.rows[1].reason)
        book,_ = chosen.apply(self.path,None,skip_issues=True)
        self.assertEqual(len(book.changes),1)
        self.assertEqual(book.changes[0].details.quantity,"2")

    def test_unkeyed_does_not_update_by_name_or_match_duplicates(self):
        a, _ = self.initial()
        p = self.plan(COLUMNS+ONE.replace("001","")+ONE.replace("001","")+TWO.replace("002",""), a)
        self.assertEqual(p.counts, {"Conflict":3})
        p = self.plan(COLUMNS+ONE.replace("001",""), a)
        self.assertEqual(p.counts, {"Conflict":1})

    def test_quantity_only_preserves_other_fields_adds_opt_in(self):
        a, stamp = self.initial()
        p = self.plan("sku,qty\n001,0\n002,\n", a)
        self.assertEqual(p.counts, {"Update":2})
        with self.assertRaises(cat.CatalogError):
            p.apply(self.path, stamp)
        self.assertEqual(cat.load(self.path), (a,stamp))
        b, new_stamp = p.apply(self.path, stamp, updates=True)
        for item, q in zip(b.entries().values(), ("0",None)):
            self.assertEqual(item.current.details, replace(item.history[0].details, quantity=q))
            self.assertEqual(item.current.revision, "B")
        self.assertEqual(cat.load(self.path), (b, new_stamp))
        self.assertEqual(self.plan("sku,qty\n001,0\n002,\n", b).counts, {"Unchanged":2})

    def test_quoted_export_guard_and_foreign_snapshot(self):
        plan = self.plan(COLUMNS+"=Name,001,Accessory,'quote,0,pieces\n@Clip,+3,Organizer,-40,,pieces\n")
        a, stamp = plan.apply(self.path,None)
        keys = list(a.entries())
        inv.export(self.out,self.path,stamp,keys)
        raw = self.out.read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"\r\n", raw)
        self.assertIn(b'"\'=Name"', raw)
        self.assertIn(b'"\'-40"', raw)
        self.assertIn(b'"\'\'quote"', raw)
        out = inv.read(self.out)
        self.assertEqual(inv.review(out,inv.suggest(out),a).counts, {"Unchanged":2})
        self.assertEqual([r.details for r in inv.review(out,inv.suggest(out),cat.Catalog.new()).rows],
                         [e.details for e in a.changes])
        with self.assertRaises(ValueError):
            inv.export(self.out,self.path,stamp,keys)
        self.assertEqual(self.out.read_bytes(), raw)

    def test_stale_export_unknown_item_archived_and_foreign_conflict(self):
        a, stamp = self.initial()
        first, second = a.entries()
        inv.export(self.out,self.path,stamp,[first,second])
        out = inv.read(self.out)
        self.assertEqual(inv.review(out,inv.suggest(out),self.empty).counts, {"Conflict":2})
        fresh = cat.Catalog.new().change("create", details=replace(a.changes[0].details,quantity="4"))
        self.assertEqual(inv.review(out,inv.suggest(out),fresh).counts, {"Conflict":1, "Add":1})
        b = a.change("archive", first)
        stamp2 = cat.save(self.path, b, stamp)
        c = b.change("edit", second, replace(b.changes[1].details, quantity="9"))
        cat.save(self.path, c, stamp2)
        self.assertEqual(inv.review(out,inv.suggest(out),c).counts, {"Conflict":2})
        self.assertEqual(self.plan(COLUMNS+ONE,c).counts, {"Conflict":1})
        with self.assertRaises(cat.Conflict):
            inv.export(self.file,self.path,stamp,[first])
        self.file.unlink()
        inv.export(self.file,self.path,cat.load(self.path)[1],[first])
        data = inv.read(self.file)
        self.assertEqual(inv.review(data,inv.suggest(data),fresh).counts,{"Excluded":1})

    def test_native_export_user_edit_and_replay(self):
        a, stamp = self.initial()
        inv.export(self.out,self.path,stamp,list(a.entries()))
        with self.out.open(encoding="utf-8-sig",newline="") as f:
            rows = list(csv.reader(f))
        rows[1][4] = "7"
        rows[2][1] = "changed"
        with self.out.open("w",encoding="utf-8",newline="") as f:
            csv.writer(f).writerows(rows)
        source = inv.read(self.out)
        p = inv.review(source,inv.suggest(source),a)
        self.assertEqual(p.counts,{"Update":1,"Conflict":1})
        b,_ = p.apply(self.path,stamp,updates=True,skip_issues=True)
        self.assertEqual(b.changes[-1].details.quantity,"7")
        self.assertEqual(inv.review(source,inv.suggest(source),b).counts,{"Conflict":2})

    def test_stale_source_catalog_and_interruption_leave_exact_bytes(self):
        book, stamp = self.initial()
        p = self.plan("reference,quantity\n001,1\n002,3",book)
        self.file.write_text(COLUMNS+TWO)
        with self.assertRaises(cat.Conflict):
            p.apply(self.path,stamp,updates=True)
        self.assertEqual(cat.load(self.path),(book,stamp))
        p = self.plan("reference,quantity\n001,1\n002,3",book)
        with patch("os.replace",side_effect=OSError("interrupted")), self.assertRaises(OSError):
            p.apply(self.path,stamp,updates=True)
        self.assertEqual(cat.load(self.path),(book,stamp))
        self.assertFalse(list(self.path.parent.glob(".qcam-save-*")))
        other = book.change("archive",book.changes[0].item_id)
        stamp2 = cat.save(self.path,other,stamp)
        with self.assertRaises(cat.Conflict):
            p.apply(self.path,stamp,updates=True)
        self.assertEqual(cat.load(self.path),(other,stamp2))

    def test_batch_cannot_change_history_or_archive(self):
        a, stamp = self.initial()
        first = a.changes[0]
        event = cat.Change(first.item_id,"edit",replace(first.details,quantity="3"))
        for events in ((cat.Change(first.item_id,"archive"),), (event,event), ()):
            with self.assertRaises(cat.CatalogError):
                cat.save_batch(self.path,a,events,stamp)
        fake = replace(a,changes=(replace(first,details=replace(first.details,name="Edited")),a.changes[1]))
        with self.assertRaises(cat.CatalogError):
            cat.save_batch(self.path,fake,(event,),stamp)
        self.assertEqual(cat.load(self.path),(a,stamp))

    @unittest.skipUnless(READER, "Requires the offline STEP reader")
    def test_csv_batch_keeps_earlier_pinned_evidence(self):
        book, stamp = self.initial()
        key = book.changes[0].item_id
        snapshot = book.snapshot(key,1)
        path = self.path.with_suffix(".qbrief")
        doc = starter.create(Path(READER),Event())
        brief.save(path,doc,None,pin=snapshot,preview=core.digest(brief.encode(doc,None,snapshot)))
        original = path.read_bytes()
        p = self.plan("reference,quantity\n001,0\n002,4",book)
        b,_ = p.apply(self.path,stamp,updates=True)
        self.assertEqual(b.snapshot(key,2).details.quantity,"0")
        reopened,_,inventory,pin = brief.load_complete(path,READER,Event())
        self.assertEqual(pin,snapshot)
        self.assertIsNone(pin.details.quantity)
        self.assertEqual(brief.encode(reopened,inventory,pin),original)
        self.assertEqual(path.read_bytes(),original)

    def test_stock_refresh_stops_possible_add_until_choice(self):
        book, stamp = self.initial()
        source = self.plan(COLUMNS + "Desk tray,C001,Material,Changed,0,pieces\n" +
                           "Other,C099,Material,Other,7,pieces",book).source
        mapping = inv.suggest(source)
        preview = inv.review(source,mapping,book)
        self.assertEqual(preview.possible_matches,1)
        self.assertEqual(preview.counts, {"Conflict":1, "Add":1})
        with self.assertRaisesRegex(cat.CatalogError,"prefix"):
            preview.apply(self.path,stamp,skip_issues=True)
        self.assertEqual(cat.load(self.path),(book,stamp))
        self.assertEqual(inv.review(source,mapping,book,reference_mode="distinct").counts,{"Add":2})
        updates = inv.review(source,mapping,book,reference_mode="stock")
        self.assertEqual(updates.counts,{"Update":1,"Excluded":1})
        with self.assertRaises(cat.CatalogError):
            updates.apply(self.path,stamp,skip_issues=True)
        result,_ = updates.apply(self.path,stamp,updates=True,skip_issues=True)
        self.assertEqual(len(result.entries()),2)
        before = book.changes[0]
        self.assertEqual(result.changes[-1],cat.Change(before.item_id,"edit",replace(before.details,quantity="0")))
        self.assertEqual(inv.review(source,mapping,result,reference_mode="stock").counts,{"Unchanged":1,"Excluded":1})

    def test_stock_blocks_unit_name_archived_and_blank_count(self):
        book,stamp = self.initial()
        for row in ("Other,C001,Organizer,,1,pieces", "Desk tray,C001,Organizer,,1,sets",
                    "Desk tray,C001,Organizer,,1,", "Desk tray,C001,Organizer,,,pieces"):
            source = self.plan(COLUMNS+row,book).source
            with self.subTest(row=row):
                plan = inv.review(source,inv.suggest(source),book,reference_mode="stock")
                self.assertEqual(plan.counts,{"Conflict":1})
        archived = book.change("archive",book.changes[0].item_id)
        source = self.plan(COLUMNS+"Desk tray,C001,Organizer,,7,pieces",archived).source
        self.assertEqual(inv.review(source,inv.suggest(source),archived,reference_mode="stock").counts,{"Conflict":1})
        self.assertEqual(cat.load(self.path),(book,stamp))

    def test_stock_prevents_double_target_and_ambiguous_prefixes(self):
        book, _ = self.initial()
        for pair in (("001","C001"), ("C001","X001")):
            source=self.plan(COLUMNS+"".join(f"Desk tray,{r},Organizer,,1,pieces\n" for r in pair),book).source
            self.assertEqual(inv.review(source,inv.suggest(source),book,reference_mode="stock").counts,{"Conflict":2})
        prefixed = cat.Catalog.new()
        for ref in ("C001","D001","C002"):
            prefixed = prefixed.change("create",details=replace(book.changes[0].details,reference=ref))
        source = self.plan(COLUMNS + "Desk tray,001,Organizer,,1,pieces\nDesk tray,002,Organizer,,5,pieces\n"
                           "Desk tray,2,Organizer,,5,pieces",prefixed).source
        p = inv.review(source,inv.suggest(source),prefixed,reference_mode="stock")
        self.assertEqual([r.action for r in p.rows],["Conflict","Update","Excluded"])
        self.assertEqual(p.rows[1].details.reference,"C002")

    def test_stock_cannot_bypass_native_snapshot_or_confuse_prefixes(self):
        book, stamp = self.initial()
        inv.export(self.out,self.path,stamp,list(book.entries()))
        s = inv.read(self.out)
        for mode in ("stock","distinct","typo"):
            with self.assertRaises(cat.CatalogError):
                inv.review(s,inv.suggest(s),book,reference_mode=mode)
        p = self.plan(COLUMNS+"Desk tray,C1,Organizer,,2,pieces",book)
        self.assertEqual(p.possible_matches,0)
        self.assertEqual(p.counts,{"Add":1})
