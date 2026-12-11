import gzip
import json
import pickle
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from verbum.core import Registry, ImportCancelled
from verbum.tei import convert_dictionary
from verbum.importers import _load_legacy_pickle
from verbum_tools.reindex import reindex

class AuditFixTests(unittest.TestCase):
    def test_indexes_and_explicit_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            reg=Registry(root/"r")
            m=reg.import_entries(dict(title="Test",origin="test",language="pt-br",function="general",license="CC0"),
                [{"lemma":w,"definition":"demo"} for w in ("casa","casar","carta","āgua","#1","Ωmega")])
            path=Path(convert_dictionary(reg,m["slug"],root/"out")["path"])
            reg.scan_folder(path.parent)
            self.assertEqual(reg.browse_entry(m["slug"],letter="A")["entry"]["lemma"],"āgua")
            self.assertEqual(reg.browse_entry(m["slug"],letter="#")["entry"]["lemma"],"#1")
            with sqlite3.connect(path) as db:
                original=db.execute("SELECT id,lemma,xml FROM entries ORDER BY id").fetchall()
                self.assertGreater(db.execute("SELECT count(*) FROM vlf_spell_grams").fetchone()[0],0)
                db.execute("DROP TABLE vlf_spell_grams")
                db.execute("DROP TABLE vlf_spell_words")
                db.execute("DROP TABLE vlf_tabs")
            with self.assertRaisesRegex(ValueError,"Reconstruir"):
                reg.search("csa")
            self.assertEqual(len(reg.rebuild_folder_indexes(path.parent)["reindexed"]),1)
            self.assertIn("casa",[h["entry"]["lemma"] for h in reg.search("csa")])
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT id,lemma,xml FROM entries ORDER BY id").fetchall(),original)
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],3)
            cancel=threading.Event()
            cancel.set()
            with self.assertRaises(ImportCancelled):
                reg.search("casa",cancel=cancel)

    def test_bounded_pickle(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"bomb.pklz"
            path.write_bytes(gzip.compress(pickle.dumps({"casa":"a"*10000})))
            with patch("verbum.importers.MAX_PICKLE_BYTES",256):
                with self.assertRaisesRegex(ValueError,"excede"):
                    _load_legacy_pickle(path)
            self.assertEqual(len(_load_legacy_pickle(path)["casa"]),10000)
