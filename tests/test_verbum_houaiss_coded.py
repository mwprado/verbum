import gzip
import json
import pickle
import sqlite3
import tempfile
import unittest
from pathlib import Path

from verbum.core import Registry
from verbum.houaiss_coded import compile_houaiss
from verbum.tei_reader import entry_view, parse_entry, Q


class CodedHouaissTests(unittest.TestCase):
    def test_native_compilation_and_nested_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "houaiss.pklz"
            raw = {"casa": {"descricao": "n1\r\nCs.f.\r\n-1\r\n:habitação\r\n-1.1\r\nTarquitetura\r\n:recinto\r\n<uma casa;outra casa\r\n#c. de campo\r\n:residência rural\r\n&origem\r\nQfoto.gif\r\n",
                            "outras_entradas": ["n2\r\nCv.\r\n:casar\r\n"]}}
            path.write_bytes(gzip.compress(pickle.dumps(raw)))
            result = compile_houaiss(path, root / "compiled")
            self.assertEqual(result["entries"], 2)
            self.assertEqual(result["counts"]["additional_entries"], 1)
            self.assertEqual(result["counts"]["example_lines"], 1)
            self.assertEqual(result["counts"]["phrases"], 1)
            with sqlite3.connect(result["path"]) as db:
                data = db.execute("SELECT xml FROM entries ORDER BY id").fetchone()[0]
                xml = parse_entry(data)
                self.assertIsNotNone(xml.find(Q("sense") + "/" + Q("sense")))
                self.assertIsNotNone(xml.find(Q("re")))
                view = entry_view(data)
                self.assertEqual(view["senses"][1]["index"], "1.1")
                self.assertEqual(view["senses"][1]["example_details"][0]["text"], "uma casa;outra casa")
                self.assertEqual(view["senses"][2]["heading"], "c. de campo")
                self.assertEqual(view["etymology"], "origem")
                self.assertEqual(json.loads(db.execute("SELECT payload FROM source_records WHERE id=1").fetchone()[0])["original_record"], raw["casa"])
                self.assertIn("foto.gif", db.execute("SELECT details FROM lexical_review WHERE entry_id=1").fetchone()[0])
            reg = Registry(root / "registry")
            reg.scan_folder(root / "compiled")
            self.assertEqual(len(reg.search("casa", mode="exact")), 2)
            self.assertEqual(reg.search("residência", mode="fulltext")[0]["entry"]["lemma"], "casa")
            self.assertTrue(path.exists())
