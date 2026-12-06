import gzip
import pickle
import tempfile
import unittest
from pathlib import Path

from verbum.importers import (
    _clean_houaiss_markup,
    _pickle_metadata,
    pickle_entries,
)


class HouaissImportTests(unittest.TestCase):
    def test_inline_rtf_controls_are_removed_but_angle_examples_remain(self):
        raw = (
            r"{\i abrev.} de {\f20\b\i aceite}; "
            r"{\super 1}{\f20\b\i alfa} <casa A;item 1a> "
            r"\'96 teste"
        )
        cleaned = _clean_houaiss_markup(raw)
        self.assertNotIn(r"\f20", cleaned)
        self.assertNotIn(r"\super", cleaned)
        self.assertNotIn("{", cleaned)
        self.assertIn("abrev.", cleaned)
        self.assertIn("aceite", cleaned)
        self.assertIn("<casa A;item 1a>", cleaned)
        self.assertIn("–", cleaned)
        self.assertNotIn(r"\\sp9", cleaned)

    def test_pickle_import_preserves_raw_description_and_cleans_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "houaiss_deah001.pklz"
            payload = {
                "teste": {
                    "descricao": r"{\i termo} {\f20\b definição}",
                    "outras_entradas": [],
                }
            }
            source.write_bytes(gzip.compress(pickle.dumps(payload, protocol=4)))
            entries = list(pickle_entries(source))
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["lemma"], "teste")
            self.assertEqual(entries[0]["definition"], "termo definição")
            self.assertIn(r"\f20", entries[0]["raw_definition"])
            self.assertIn(r"\f20", entries[0]["descricao"])

    def test_houaiss_metadata_is_recognized(self):
        metadata = _pickle_metadata("/tmp/houaiss_deah001.pklz")
        self.assertEqual(metadata["display_name"], "Houaiss")
        self.assertEqual(metadata["language"], "pt-br")
        self.assertEqual(metadata["origin"], "houaiss")

    def test_apple_record_uses_lexical_content_only(self):
        from verbum.houaiss import APPLE
        from verbum.tei import entry_xml, NS
        from verbum.tei_reader import entry_view
        from lxml import etree as ET
        record = {"id": 253, "titulo": "-abar", "indices": "-abar",
                  "texto": "-abar\n95|term.|terminação\n\ntodos os v. da língua assim terminados são regulares\n\nUso\n\nver, no verbete terminação, o que se diz em uso",
                  "xml": '<d:entry xmlns:d="' + APPLE + '" xmlns="http://www.w3.org/1999/xhtml" id="253" d:title="-abar">'
                         '<d:index d:value="-abar"/><h1><b>-abar</b></h1>'
                         '<span class="blue">95|term.|terminação</span><br/>'
                         'todos os v. da língua assim terminados são regulares<br/>'
                         '<span class="blue">Uso</span><br/>'
                         '<span class="gray">ver, no verbete <i>terminação</i>, o que se diz em uso</span><br/></d:entry>'}
        with tempfile.TemporaryDirectory() as tmp:
            from verbum.core import Registry
            from verbum.tei import convert_dictionary
            from verbum.houaiss_repair import repair_houaiss
            import sqlite3
            source = Path(tmp) / "houaiss.pklz"
            source.write_bytes(gzip.compress(pickle.dumps([record])))
            entry = list(pickle_entries(source))[0]
            self.assertEqual(entry["lemma"], "-abar")
            self.assertEqual(entry["definitions"], ["todos os v. da língua assim terminados são regulares"])
            self.assertEqual(entry["source"]["record"], record)
            self.assertEqual(entry["grammar"]["notes"], ["terminação (term.)"])
            # Simulate a legacy VLF2 row containing the flattened fields.
            reg = Registry(Path(tmp) / "registry")
            original = reg.import_entries(_pickle_metadata(source),
                [dict(record, lemma="-abar", definition="id: 253\ntitulo: -abar\nxml: " + record["xml"])])
            staged = convert_dictionary(reg, original["slug"], Path(tmp) / "staged")
            with sqlite3.connect(staged["path"]) as db:
                raw = db.execute("SELECT xml FROM entries").fetchone()[0]
                view = entry_view(raw)
                self.assertEqual(view["senses"][0]["definitions"], entry["definitions"])
                self.assertEqual(view["senses"][0]["notes"], ["Uso: ver, no verbete terminação, o que se diz em uso"])
                self.assertNotIn("95|", raw)
                self.assertNotIn("DictionaryService", raw)
                self.assertIn("terminação (term.)", raw)
                db.execute("UPDATE entries SET xml=replace(xml,'todos os v.','DUMP id: 253')")
            reg.scan_folder(Path(tmp) / "staged")
            repaired = repair_houaiss(reg, Path(tmp) / "repaired")
            self.assertEqual(repaired["repaired"], 1)
            reg.scan_folder(Path(tmp) / "repaired")
            self.assertEqual(reg.search("-abar", mode="exact")[0]["entry"]["senses"][0]["definitions"], entry["definitions"])
            self.assertTrue(Path(staged["path"]).exists())
            with sqlite3.connect(repaired["path"]) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM source_records").fetchone()[0], 1)

    def test_malformed_apple_xml_uses_text_not_dump(self):
        from verbum.houaiss import APPLE, structure_apple
        record = {"titulo": "teste", "indices": ["teste"], "texto": "teste\nDefinição <literal>",
                  "xml": '<d:entry xmlns:d="' + APPLE + '">'}
        self.assertEqual(structure_apple(record, "teste")["definitions"], ["Definição <literal>"])


if __name__ == "__main__":
    unittest.main()
