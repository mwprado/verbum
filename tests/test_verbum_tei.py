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

    def test_expand_misimported_luft_container(self):
        import gzip
        import pickle
        from verbum.importers import _legacy_entry
        with tempfile.TemporaryDirectory() as root:
            reg = Registry(root)
            path = Path(root) / "dicionario-reg-ver-luft.pklz"
            container = {"metadados": {"titulo": "Regência verbal", "tipo": "regência verbal"},
                "entradas": [{"lema": "abafar", "linhas_ocr": ["ABAFAR", "a: exemplo"]},
                             {"lema": "assistir", "texto_ocr": "V. a: assistir ao espetáculo.",
                              "regencias_declaradas_ocr": ["a"]}],
                "indice": {"abafar": [1], "assistir": [2]}, "estatisticas": {"entradas": 2}}
            path.write_bytes(gzip.compress(pickle.dumps(container)))
            original = reg.import_entries(dict(title="dicionario reg ver luft",
                origin="legacy-luft-ver", language="und", function="general", license="CC0",
                source_path=str(path)), [_legacy_entry(v, k) for k, v in container.items()])
            output = Path(root) / "staged"
            result = convert_dictionary(reg, original["slug"], output)
            self.assertEqual(result["expanded"], 2)
            self.assertEqual(result["converted"], 2)
            with sqlite3.connect(result["path"]) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM source_records").fetchone()[0], 4)
                self.assertEqual(db.execute("SELECT count(*) FROM recovered_records").fetchone()[0], 2)
                self.assertEqual({r[0] for r in db.execute("SELECT lemma FROM entries")}, {"abafar", "assistir"})
                raw = db.execute("SELECT xml FROM entries WHERE lemma='assistir'").fetchone()[0]
                self.assertIn("assistir ao espetáculo", raw)
                self.assertIn('type="construction"', raw)
            self.assertEqual(reg.dictionary(original["slug"])[1], Path(original["path"]))
            path.unlink()
            failed = convert_collection(reg, Path(root) / "missing")
            self.assertIn("PKLZ original", failed[0]["error"])
            self.assertEqual(list((Path(root) / "missing").glob("*.vlf")), [])

    def test_expand_nominal_luft_with_legacy_index_alias(self):
        import gzip
        import pickle
        from verbum.importers import _legacy_entry
        with tempfile.TemporaryDirectory() as root:
            reg = Registry(root)
            path = Path(root) / "dicionario-reg-nom-luft.pklz"
            container = {
                "metadados": {"titulo": "Regência nominal", "tipo": "regencia_nominal"},
                "entradas": [
                    {"lema": "acessível", "texto_ocr": "a: acessível a todos."},
                    {"lema": "apto", "texto_ocr": "a, para: apto para o trabalho."},
                ],
                "indice": {"palavra": [4462], "apto": [2]},
                "estatisticas": {"entradas": 2},
            }
            path.write_bytes(gzip.compress(pickle.dumps(container)))
            entries = [_legacy_entry(value, key) for key, value in container.items()]
            entries[2]["lemma"] = "[4462]"
            original = reg.import_entries(dict(title="dicionario reg nom luft",
                origin="legacy-luft-nom", language="und", function="general",
                license="CC0", source_path=str(path)), entries)
            result = convert_dictionary(reg, original["slug"], Path(root) / "staged")
            self.assertEqual(result["expanded"], 2)
            self.assertEqual(result["converted"], 2)
            self.assertEqual(result["unresolved"], 0)
            with sqlite3.connect(result["path"]) as db:
                self.assertEqual({r[0] for r in db.execute("SELECT lemma FROM entries")},
                                 {"acessível", "apto"})
                self.assertEqual(db.execute(
                    "SELECT status FROM source_records WHERE lemma='[4462]'"
                ).fetchone()[0], "container-expanded")
                self.assertEqual(db.execute("SELECT count(*) FROM recovered_records").fetchone()[0], 2)
            self.assertEqual(reg.dictionary(original["slug"])[1], Path(original["path"]))

    def test_luft_segmentation_keeps_foreign_text_in_audit(self):
        import gzip
        import pickle
        from verbum.importers import _legacy_entry
        with tempfile.TemporaryDirectory() as root:
            reg = Registry(root)
            path = Path(root) / "dicionario-reg-ver-luft.pklz"
            text = ("ASSISTIR 1. TD(D: Ajudar; acompanhar moribun- do. "
                    "/ 2. TI: Presenciar. / 3. TI: Caber. | "
                    "ASSOALHAR! (lig. a soalho) TD: Colocar assoalho.")
            container = {"metadados": {"titulo": "Regência verbal"},
                "entradas": [{"lema": "ASSISTIR", "texto_ocr": text,
                              "regencias_declaradas_ocr": ["TD", "TI", "TDp"],
                              "preposicoes_candidatas": ["a", "por"]},
                             {"lema": "ASSOALHAR", "texto_ocr": "TD: Colocar assoalho."},
                             {"lema": "MORIBUNDO", "texto_ocr": "moribundo; moribundo."}],
                "indice": {}, "estatisticas": {}}
            path.write_bytes(gzip.compress(pickle.dumps(container)))
            original = reg.import_entries(dict(title="dicionario reg ver luft",
                origin="legacy-luft-ver", language="und", function="general", license="CC0",
                source_path=str(path)), [_legacy_entry(v, k) for k, v in container.items()])
            result = convert_dictionary(reg, original["slug"], Path(root) / "staged")
            self.assertEqual(result["converted"], 3)
            self.assertEqual(result["quality"]["mixed_headwords"], 1)
            with sqlite3.connect(result["path"]) as db:
                rowid, raw = db.execute("SELECT id,xml FROM entries WHERE normalized='assistir'").fetchone()
                doc = ET.fromstring(raw.encode())
                senses = doc.findall("{%s}sense" % NS)
                self.assertEqual(len(senses), 3)
                self.assertEqual(senses[0].find(".//{%s}gram" % NS).text, "TD(D")
                self.assertEqual(senses[1].find(".//{%s}gram" % NS).text, "TI")
                self.assertNotIn("ASSOALHAR", raw)
                self.assertIn("moribundo", raw)
                self.assertNotIn("TDp", raw)
                review = json.loads(db.execute("SELECT details FROM lexical_review WHERE entry_id=?", (rowid,)).fetchone()[0])
                self.assertIn("ASSOALHAR", review["overflow"])
                self.assertIn("TDp", review["unassigned_regency"]["patterns"])
                self.assertIn("ASSOALHAR", db.execute("SELECT payload FROM recovered_records WHERE entry_id=?", (rowid,)).fetchone()[0])
                self.assertNotIn("ASSOALHAR", db.execute("SELECT body FROM search_index WHERE rowid=?", (rowid,)).fetchone()[0])
