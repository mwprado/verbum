import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from lxml import etree as ET
from verbum.core import Registry
from verbum.tei import NS, convert_collection, convert_dictionary


class TEIStagingTests(unittest.TestCase):
    def test_conversion_preserves_original_and_resources(self):
        with tempfile.TemporaryDirectory() as root:
            reg = Registry(root)
            data = b"synthetic audio"
            digest = hashlib.sha256(data).hexdigest()
            original = reg.import_entries(
                dict(title="dicionario aurelio", origin="demo", language="und",
                     function="general", license="CC0"),
                [{"lemma":"### Glossary section:", "descricao":
                  'salmoirar $WI_SOURCE:"salmoirar" Verbo transitivo direto. 1. V. salmourar.'},
                 {"lemma":'$WI_SOURCE:"&#x2192; <U>ouverture</U>"',
                  "definition":"Abertura."},
                 {"lemma":"salmourar", "descricao":"1. Salgar. Para conjugação verbal clique aqui Presente do Indicativo eu: salmouro",
                  "media":[{"type":"audio", "archive":"gb_hwd_pron", "name":"pron.mp3",
                            "sha256":digest, "mime":"audio/mpeg"}]},
                 {"lemma":"### Glossary section: orphan", "definition":"unknown"},
                 {"lemma":"(a)cant(o)", "definition":"Radical."}])
            with sqlite3.connect(original["path"]) as db:
                db.execute("INSERT INTO resources VALUES (?,?,?)", (digest, "audio/mpeg", data))
            output = Path(root) / "staged"
            result = convert_dictionary(reg, original["slug"], output)
            self.assertEqual(result["converted"], 4)
            self.assertEqual(result["unresolved"], 1)
            self.assertEqual(result["resources"], 1)
            self.assertEqual(reg.dictionary(original["slug"])[1], Path(original["path"]))
            with sqlite3.connect(result["path"]) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT count(*) FROM source_records").fetchone()[0], 5)
                self.assertEqual(db.execute("SELECT content FROM resources").fetchone()[0], data)
                self.assertEqual({r[0] for r in db.execute("SELECT lemma FROM entries")},
                                 {"salmoirar", "ouverture", "salmourar", "(a)cant(o)"})
                raw = db.execute("SELECT xml FROM entries WHERE lemma='salmourar'").fetchone()[0]
                entry = ET.fromstring(raw.encode())
                self.assertEqual(entry.find(".//{%s}def" % NS).text, "Salgar.")
                self.assertIn("salmouro", entry.find(".//{%s}note[@type='conjugation']" % NS).text)
                self.assertEqual(entry.find(".//{%s}media" % NS).get("url"), "resources/" + digest)
            with sqlite3.connect(original["path"]) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM entries").fetchone()[0], 5)
            self.assertIn("error", convert_collection(reg, output)[0])
