import unittest

from verbum.taxonomy import category_for, language_tag, alphabetical_key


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
