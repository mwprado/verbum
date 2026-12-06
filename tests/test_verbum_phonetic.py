import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from verbum.core import Registry
from verbum.importers import _legacy_entry
from verbum.tei import convert_dictionary
from verbum.tei_reader import entry_view
from verbum.houaiss_repair import repair_phonetic


class PhoneticTests(unittest.TestCase):
    def test_lexical_projection_and_repair(self):
        source = {"categoria_gramatical": "nome feminino",
                  "fonetica": "a.ba.lˈa.dɐ",
                  "silabificacao": "a·ba·la·da",
                  "silaba_tonica": "la",
                  "variedade_regional": "Rio de Janeiro (padrão)",
                  "codigo_regiao": "rjx", "id_lema": 54395,
                  "id_fonetica": 31871, "arquivo_origem": "dados_originais/a2.html"}
        projected = _legacy_entry(source, "abalada")
        self.assertEqual(projected["phonetics"], [source["fonetica"]])
        self.assertEqual(projected["definitions"], [])
        self.assertEqual(projected["source"]["record"]["id_lema"], 54395)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root / "registry")
            original = reg.import_entries(dict(title="dicionario fonetico",
                origin="legacy-dicionario-fonetico", language="und",
                function="general", license="CC0"),
                [dict(source, lemma="abalada", definition="id_lema: 54395 arquivo_origem: dados_originais/a2.html")])
            staged = convert_dictionary(reg, original["slug"], root / "staged")
            with sqlite3.connect(staged["path"]) as db:
                raw = db.execute("SELECT xml FROM entries").fetchone()[0]
                self.assertNotIn("54395", raw)
                self.assertNotIn("31871", raw)
                self.assertNotIn("dados_originais", raw)
                self.assertNotIn("rjx", raw)
                view = entry_view(raw)
                self.assertEqual(view["pronunciations"], [source["fonetica"]])
                self.assertEqual(view["syllabification"], source["silabificacao"])
                self.assertEqual(view["regional_variety"], [source["variedade_regional"]])
                self.assertEqual(view["grammar"]["pos"], ["nome feminino"])
                self.assertEqual(view["notes"], ["Sílaba tônica: la"])
                self.assertEqual(view["senses"], [])
                db.execute("UPDATE entries SET xml=replace(xml, 'nome feminino', 'id_lema: 54395')")
            reg.scan_folder(root / "staged")
            repaired = repair_phonetic(reg, root / "repaired")
            self.assertEqual(repaired["repaired"], 1)
            reg.scan_folder(root / "repaired")
            self.assertEqual(reg.search("abalada", mode="exact")[0]["entry"]["grammar"]["pos"], ["nome feminino"])
            with sqlite3.connect(repaired["path"]) as db:
                self.assertEqual(json.loads(db.execute("SELECT payload FROM source_records").fetchone()[0])["id_lema"], 54395)
                self.assertNotIn("54395", db.execute("SELECT body FROM search_index").fetchone()[0])
