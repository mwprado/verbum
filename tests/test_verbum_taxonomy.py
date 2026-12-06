import unittest

from verbum.taxonomy import category_for, language_tag, alphabetical_key, display_name_override


class TaxonomyTests(unittest.TestCase):
    def test_primary_function_independent_of_audience_and_language(self):
        self.assertEqual(category_for({"function": "learner", "language": "en"}), "general")
        self.assertEqual(category_for({"function": "general", "language": "mul",
                                       "languages": ["pt", "en"]}), "general")
        self.assertEqual(category_for({"function": "regency", "functions": ["general"]}), "regency")
        self.assertEqual(category_for({"function": "multilingual"}), "bilingual")
        self.assertEqual(category_for({"function": "unknown"}), "other")

    def test_language_tags_use_metadata(self):
        self.assertEqual(language_tag({"language": "pt-br"}), "[pt]")
        self.assertEqual(language_tag({"language": "en"}), "[en]")
        self.assertEqual(language_tag({"language": "pt-br", "languages": ["pt-pt", "en", "fr"]}),
                         "[pt-en-fr]")
        self.assertEqual(language_tag({"language": "mul", "languages": ["pt", "en"]}), "[pt-en]")
        self.assertEqual(language_tag({"language": "mul"}), "[mul]")
        self.assertEqual(language_tag({"language": "und"}), "[und]")
        self.assertEqual(language_tag({}), "[und]")
        self.assertEqual(language_tag({"language": "tupi"}), "[tupi]")

    def test_alphabetical_key(self):
        self.assertEqual(alphabetical_key("Áureo"), "aureo")
        self.assertEqual(alphabetical_key("É"), "e")

    def test_reported_installed_collection(self):
        # Actual titles/functions from the user's legacy registry.
        cases = (
            ("VOLP", "pt-br", "orthographic", "orthographic", "[pt]"),
            ("dicionario aurelio", "und", "general", "general", "[pt]"),
            ("Houaiss", "pt-br", "general", "general", "[pt]"),
            ("dicionario nomes", "und", "general", "onomastic", "[pt]"),
            ("dicionario sonhos", "und", "general", "other", "[pt]"),
            ("dicionario ingles portugues", "und", "general", "bilingual", "[en-pt]"),
            ("babylon ingles portugues", "und", "general", "bilingual", "[en-pt]"),
            ("dicionario fonetico", "und", "general", "phonetic", "[pt]"),
            ("dicionario 1913", "und", "general", "general", "[pt]"),
            ("Dicionário de Sinônimos da Língua Portuguesa", "pt-br", "synonyms", "synonyms", "[pt]"),
            ("dicionario reg ver luft", "und", "general", "regency", "[pt]"),
            ("dicionario reg nom luft", "und", "general", "regency", "[pt]"),
        )
        for title, lang, function, expected, tag in cases:
            with self.subTest(title=title):
                manifest = dict(title=title, language=lang, function=function)
                original = dict(manifest)
                self.assertEqual(category_for(manifest), expected)
                self.assertEqual(language_tag(manifest), tag)
                self.assertEqual(manifest, original)
        self.assertEqual(display_name_override({"title": "dicionario reg nom luft"}), "Luft — Nominal")
        self.assertEqual(display_name_override({"title": "Dicionário-reg-ver-Luft"}), "Luft — Verbal")
        self.assertEqual(category_for({"title": "Dicionário de língua com regência",
                                       "function": "general"}), "general")
        self.assertEqual(category_for({"title": "dicionario fonetico",
                                       "function": "etymological"}), "etymological")
