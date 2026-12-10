import tempfile
import unittest
from pathlib import Path

from verbum.core import Registry
from verbum.tei import convert_dictionary


class FolderTests(unittest.TestCase):
    def test_external_v2_and_v3_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = Registry(root / "source")
            original = src.import_entries(dict(title="Demo", origin="demo", language="pt-br",
                function="general", license="CC0"), [
                {"lemma": "água", "definition": "líquido"},
                {"lemma": "árvore", "definition": "planta"}])
            v3 = convert_dictionary(src, original["slug"], root / "compiled")
            target = Registry(root / "target")
            result = target.scan_folder(root / "compiled")
            self.assertEqual(len(result["added"]), 1)
            self.assertEqual(target.list()[0]["format_version"], 3)
            self.assertEqual(target.search("água", mode="exact")[0]["entry"]["senses"][0]["definitions"], ["líquido"])
            self.assertEqual(target.search("árvore", mode="smart")[0]["entry"]["lemma"], "árvore")
            self.assertEqual(target.search("planta", mode="fulltext")[0]["entry"]["lemma"], "árvore")
            self.assertEqual(target.browse(original["slug"])["total"], 2)
            self.assertEqual(target.browse_entry(original["slug"])["entry"]["lemma"], "água")
            self.assertEqual(len(target.browse_window(original["slug"])["hits"]), 2)
            self.assertEqual(len(target.scan_folder(Path(original["path"]).parent)["added"]), 1)
            self.assertEqual(target.dictionary(original["slug"])[1], Path(original["path"]))
            self.assertEqual(target.remove_folder(root / "compiled"), 1)
            self.assertTrue(Path(v3["path"]).exists())
            self.assertEqual(len(target.scan_folder(Path(original["path"]).parent)["already_registered"]), 1)
            self.assertEqual(target.search("água", mode="exact")[0]["entry"]["definition"], "líquido")
            target.remove_dictionary(original["slug"])
            self.assertTrue(Path(original["path"]).exists())
            self.assertFalse(target.list())
            target.scan_folder(Path(original["path"]).parent)
            self.assertFalse(target.list())
            self.assertEqual(target.restore_hidden(Path(original["path"]).parent), 1)
            self.assertTrue(target.list())
            Path(original["path"]).unlink()
            self.assertFalse(target.list())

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
            shutil.copyfile(original["path"], first)
            shutil.copyfile(original["path"], second)
            reg = Registry(root / "registry")
            self.assertEqual(len(reg.scan_folder(folder)["conflicts"]), 2)
            self.assertEqual(reg.active_paths(), [])
            second.unlink()
            self.assertEqual(len(reg.scan_folder(folder)["added"]), 1)
            first.unlink()
            reg.scan_folder(folder)
            self.assertEqual(reg.folders()[0]["registered"], 0)
            self.assertEqual(reg.active_paths(), [])
