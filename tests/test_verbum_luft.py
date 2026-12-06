import unittest
from verbum.luft import structure, vocabulary


class LuftOCRTests(unittest.TestCase):
    def test_does_not_split_citation_or_unconfirmed_uppercase(self):
        record = {"lemma": "ATENDER", "definition":
            "ATENDER 1. TD: Acolher. (Autor: 2. TI: nota.) / 2. TI: Responder. "
            "O exemplo. ALARME TD: não é um cabeçalho confirmado."}
        p, issues = structure(record, {"atender"}, set())
        self.assertEqual(len(p["senses"]), 2)
        self.assertNotIn("foreign_headword", issues)
        self.assertIn("ALARME", p["senses"][1]["definition"])

    def test_nominal_prepositions_and_uncertain_hyphens(self):
        record = {"lemma": "APTO", "definition": "APTO a, para: apto para o tra- balho; chamá- lo; xyz- abc."}
        p, issues = structure(record, {"apto"}, {"trabalho"})
        self.assertEqual(p["senses"][0]["regency"], {"prepositions": ["a, para"]})
        self.assertIn("trabalho", p["senses"][0]["definition"])
        self.assertIn("chamá-lo", p["senses"][0]["definition"])
        self.assertIn("xyz- abc", p["senses"][0]["definition"])
        self.assertEqual(issues["ambiguous_hyphens"], 1)

    def test_learns_evidence_only_from_intact_words(self):
        heads, intact = vocabulary([{"lemma": "MORIBUNDO", "definition": "moribun- do"},
            {"lemma": "outro", "definition": "trabalho trabalho"}])
        self.assertIn("moribundo", heads)
        self.assertNotIn("moribundo", intact)
        self.assertIn("trabalho", intact)
