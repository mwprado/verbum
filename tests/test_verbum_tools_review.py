import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from verbum.core import Registry
from verbum.tei import convert_dictionary
from verbum_tools.review import review_queue, apply_reviews, export_llm

class ReviewLLMTests(unittest.TestCase):
    def test_review_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root / "registry")
            reg.import_entries(dict(title="Demo", language="pt-br", origin="demo",
                function="general", license="CC0"), [
                    {"lemma":"casa", "definition":"habita9ao", "source":{"pagina_pdf":21}},
                    {"lemma":"livro", "definition":"volume"}])
            source = Path(convert_dictionary(reg, "pt-br-demo-general", root / "compiled")["path"])
            queue = root / "queue.jsonl"
            report = review_queue(source, queue, limit=10)
            self.assertEqual(report["queued"], 2)
            rows = [json.loads(line) for line in queue.read_text().splitlines()]
            self.assertEqual(rows[0]["source_record"]["source"]["pagina_pdf"], 21)
            self.assertEqual(export_llm(source, root / "empty.jsonl")["exported"], 0)
            self.assertEqual(export_llm(source, root / "all.jsonl", True)["exported"], 2)
            rows[0].update(decision="approved", reviewer="human", evidence="page 21 checked",
                           revised_xml=rows[0]["xml"].replace("habita9ao", "habitação"))
            rows[1].update(decision="rejected", reviewer="human", evidence="not legible")
            decisions = root / "decisions.jsonl"
            decisions.write_text("\n".join(json.dumps(row) for row in rows))
            target = root / "reviewed.vlf"
            self.assertEqual(apply_reviews(source, decisions, target)["edited"], 1)
            with sqlite3.connect(target) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM review_history").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM search_index WHERE search_index MATCH 'habitação'").fetchone()[0], 1)
                self.assertIn("habita9ao", db.execute("SELECT payload FROM source_records WHERE id=1").fetchone()[0])
            with sqlite3.connect(source) as db:
                self.assertIn("habita9ao", db.execute("SELECT xml FROM entries WHERE id=1").fetchone()[0])
            exported = root / "approved.jsonl"
            self.assertEqual(export_llm(target, exported, True)["exported"], 1)
            self.assertEqual(json.loads(exported.read_text())["review_status"], "approved")
            with self.assertRaises(ValueError):
                apply_reviews(target, decisions, root / "stale.vlf")
            self.assertFalse((root / "stale.vlf").exists())
