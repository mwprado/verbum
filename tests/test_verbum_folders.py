import tempfile
import unittest
from pathlib import Path

from verbum.core import Registry
from verbum.tei import convert_dictionary


class FolderTests(unittest.TestCase):
    def test_vlf3_only_refresh_and_hidden(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = Registry(root / "source")
            original = src.import_entries(dict(title="Demo", origin="demo", language="pt-br",
                function="general", license="CC0"), [{"lemma":"água","definition":"líquido"}])
            v3 = convert_dictionary(src, original["slug"], root / "compiled")
            path = Path(v3["path"])
            target = Registry(root / "target", vlf3_only=True)
            self.assertEqual(len(target.refresh_folder(Path(original["path"]).parent)["errors"]),1)
            self.assertFalse(target.list())
            with sqlite3.connect(path) as db:
                before = db.execute("SELECT * FROM entries").fetchall()
                db.execute("DROP TABLE vlf_spell_grams")
                db.execute("DROP TABLE vlf_spell_words")
                db.execute("DROP TABLE vlf_tabs")
            result = target.refresh_folder(path.parent)
            self.assertEqual(len(result["reindexed"]), 0)
            self.assertEqual(len(result["errors"]), 1)
            self.assertFalse(target.list())
            with sqlite3.connect(path) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name=\'vlf_spell_grams\'").fetchone())
            result = target.rebuild_folder_indexes(path.parent)
            self.assertEqual(len(result["reindexed"]), 1)
            self.assertEqual(len(result["added"]), 1)
            self.assertEqual(target.search("água", mode="exact")[0]["entry"]["senses"][0]["definitions"], ["líquido"])
            self.assertEqual(target.browse_entry(original["slug"],letter="A")["entry"]["lemma"],"água")
            self.assertEqual(len(target.search("líquido",mode="fulltext")),1)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT * FROM entries").fetchall(),before)
            target.remove_dictionary(original["slug"])
            target.refresh_folder(path.parent)
            self.assertFalse(target.list())
            self.assertEqual(target.restore_hidden(path.parent),1)
            self.assertTrue(target.list())

    def test_selected_folder_excludes_managed_and_reads_xml_not_json(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root / "local")
            metadata = dict(title="Demo", origin="demo", language="pt-br",
                            function="general", license="CC0")
            original = reg.import_entries(metadata, [{"lemma":"água", "definition":"JSON antigo"}])
            other = reg.import_entries(dict(metadata, origin="other"),
                                       [{"lemma":"antigo", "definition":"Outra base"}])
            result = convert_dictionary(reg, original["slug"], root / "compiled")
            with sqlite3.connect(result["path"]) as db:
                db.execute("UPDATE entries SET xml=replace(xml, 'JSON antigo', 'TEI novo')")
            reg.scan_folder(root / "compiled")
            self.assertEqual([m["slug"] for m in reg.list()], [original["slug"]])
            self.assertEqual(reg.dictionary(original["slug"])[1], Path(result["path"]))
            self.assertEqual(reg.search("água", mode="exact")[0]["entry"]["senses"][0]["definitions"], ["TEI novo"])
            self.assertEqual(reg.search("água", mode="smart")[0]["entry"]["senses"][0]["definitions"], ["TEI novo"])
            self.assertEqual(reg.browse_entry(original["slug"])["entry"]["senses"][0]["definitions"], ["TEI novo"])
            self.assertFalse(reg.search("antigo", mode="exact"))
            self.assertEqual(reg.active_paths()[0]["format_version"], 3)
            with self.assertRaises(ValueError):
                reg.dictionary(other["slug"])
            reopened = Registry(reg.root)
            self.assertEqual(reopened.active_paths(), reg.active_paths())
            Path(result["path"]).unlink()
            self.assertEqual(reg.list(), [])
            self.assertEqual(reg.search("água", mode="exact"), [])
            reg.remove_folder(root / "compiled")
            self.assertEqual(len(reg.list()), 2)
            self.assertEqual(reg.search("água", mode="exact")[0]["entry"]["definition"], "JSON antigo")
            self.assertTrue(Path(original["path"]).is_file())
            self.assertTrue(Path(other["path"]).is_file())

    def test_refresh_drops_missing_entries_and_refuses_ambiguous_identity(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = Registry(root / "source")
            original = src.import_entries(dict(title="Demo", origin="demo", language="pt-br",
                function="general", license="CC0"), [{"lemma":"água", "definition":"líquido"}])
            folder = root / "compiled"
            folder.mkdir()
            first = folder / "a.vlf"
            second = folder / "b.vlf"
            v3 = convert_dictionary(src, original["slug"], root / "source-v3")
            shutil.copyfile(v3["path"], first)
            shutil.copyfile(v3["path"], second)
            reg = Registry(root / "registry")
            self.assertEqual(len(reg.scan_folder(folder)["conflicts"]), 2)
            self.assertEqual(reg.active_paths(), [])
            second.unlink()
            self.assertEqual(len(reg.scan_folder(folder)["added"]), 1)
            first.unlink()
            reg.scan_folder(folder)
            self.assertEqual(reg.folders()[0]["registered"], 0)
            self.assertEqual(reg.active_paths(), [])

    def test_cancel_rebuild_rolls_back_current_file(self):
        import sqlite3
        import threading
        from unittest.mock import patch
        from verbum.indexes import rebuild_file, rebuild_search_index
        from verbum.core import ImportCancelled
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root/"registry")
            meta = dict(title="Demo",origin="demo",language="pt-br",function="general",license="CC0")
            for origin in ("a","b","c"):
                m = reg.import_entries(dict(meta,origin=origin),[{"lemma":"casa","definition":"texto"}])
                convert_dictionary(reg,m["slug"],root/"compiled")
            files = sorted((root/"compiled").glob("*.vlf"))
            event = threading.Event()
            calls = []
            with sqlite3.connect(files[1]) as db:
                original = db.execute("SELECT * FROM search_index").fetchall()
            def interrupt(db, cancel):
                if len(calls)==2:
                    db.execute("DROP TABLE search_index")
                    event.set()
                    raise ImportCancelled("cancelled")
                rebuild_search_index(db,cancel)
            with patch("verbum.indexes.rebuild_search_index",side_effect=interrupt):
                result = reg.rebuild_folder_indexes(root/"compiled",cancel=event,progress=lambda *args: calls.append(args))
            self.assertTrue(result["cancelled"])
            self.assertEqual(len(result["reindexed"]),1)
            self.assertEqual(len(calls),2)
            self.assertEqual(calls[0][:2],(1,3))
            self.assertEqual(calls[1][:2],(2,3))
            with sqlite3.connect(files[1]) as db:
                self.assertEqual(db.execute("SELECT * FROM search_index").fetchall(),original)
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
