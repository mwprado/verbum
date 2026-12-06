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
            self.assertEqual(len(target.scan_folder(Path(original["path"]).parent)["conflicts"]), 1)
            self.assertEqual(target.remove_folder(root / "compiled"), 1)
            self.assertTrue(Path(v3["path"]).exists())
            self.assertEqual(len(target.scan_folder(Path(original["path"]).parent)["added"]), 1)
            self.assertEqual(target.search("água", mode="exact")[0]["entry"]["definition"], "líquido")
            target.remove_dictionary(original["slug"])
            self.assertTrue(Path(original["path"]).exists())
            self.assertFalse(target.list())
            self.assertEqual(len(target.scan_folder(Path(original["path"]).parent)["added"]), 1)
            Path(original["path"]).unlink()
            self.assertFalse(target.list())
