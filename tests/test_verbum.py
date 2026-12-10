import tempfile
import unittest
from pathlib import Path
from verbum.core import Registry

class VerbumTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = Registry(self.tmp.name)
        self.meta = dict(title="Synthetic test", language="pt-br", origin="test", function="general", license="CC0")

    def test_import_and_search(self):
        result = self.registry.import_entries(self.meta, [
            {"lemma": "Água", "definition": "líquido"},
            {"lemma": "água", "definition": "outro sentido"},
            {"lemma": "aguaceiro"},
        ])
        self.assertEqual(result["entries"], 3)
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(len(self.registry.search("A\u0301GUA", mode="exact")), 2)
        self.assertEqual(len(self.registry.search("águ")), 2)
        self.assertEqual(len(self.registry.search("líquido", mode="fulltext")), 1)
        self.assertEqual(self.registry.search("água", language="en"), [])
        self.assertEqual(len(Registry(self.tmp.name).list()), 1)
        with self.assertRaises(Exception):
            self.registry.import_entries(self.meta, [{"lemma":"duplicate"}])
        self.assertEqual(len(self.registry.search("água", mode="exact")), 2)

    def test_failed_import(self):
        with self.assertRaises(ValueError):
            self.registry.import_entries(self.meta, [{"lemma":"ok"}, {}])
        self.assertEqual(self.registry.list(), [])
        self.assertFalse(list(Path(self.tmp.name).rglob("*.vlf")))

    def test_independent_languages(self):
        self.registry.import_entries(self.meta, [{"lemma":"água"}])
        self.registry.import_entries(dict(self.meta, language="en", origin="test-en"), [{"lemma":"water"}])
        self.assertEqual(len(self.registry.list()), 2)
        self.assertEqual(len(self.registry.search("water", language="en")), 1)

    def test_catalog(self):
        from verbum.catalog import catalog_list
        rows = catalog_list(self.registry, origin="longman")
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["installed"])
        self.assertTrue(rows[0]["distribution"]["requires_original"])
        self.assertFalse(rows[0]["distribution"]["redistributable"])
        self.assertEqual(rows[0]["id"], catalog_list(self.registry, origin="longman")[0]["id"])

    def test_distribution_policy(self):
        from verbum.catalog import distribution_info
        with self.assertRaises(ValueError):
            distribution_info(dict(license_type="proprietary", distribution={"method":"download", "redistributable":True}))
        with self.assertRaises(ValueError):
            distribution_info(dict(license_type="open", distribution={"method":"download", "redistributable":True}))
        policy = distribution_info(dict(license_type="public-domain", license_reference="synthetic test", distribution={"method":"download", "redistributable":True, "url":"https://example.org/test.vlf", "sha256":"a"*64}))
        self.assertEqual(policy["method"], "download")

    def test_proprietary_json_rejected(self):
        from verbum.importers import import_dictionary
        with self.assertRaises(ValueError):
            import_dictionary(self.registry, dict(self.meta, license_type="proprietary"), "unused.json")

    def test_cli_import_without_attestation(self):
        import contextlib
        import io
        from verbum.__main__ import main
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "entries.json").write_text('[{"lemma":"sample"}]', encoding="utf-8")
            (root / "manifest.toml").write_text(
                'title="Demo"\nlanguage="en"\norigin="demo"\nfunction="general"\nlicense="CC0"\n',
                encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["--root", str(root / "data"), "import",
                             str(root / "entries.json"), "--manifest", str(root / "manifest.toml")])
            self.assertEqual(code, 0)
            self.assertEqual(len(Registry(root / "data").list()), 1)

    def test_import_progress_cancel_and_duplicate(self):
        from threading import Event
        from verbum.core import ImportCancelled, DictionaryAlreadyInstalled
        events = []
        cancel = Event()
        def report(stage, count, total):
            events.append((stage, count, total))
            if stage == "index" and count == 128:
                cancel.set()
        with self.assertRaises(ImportCancelled):
            self.registry.import_entries(self.meta, ({"lemma":str(i)} for i in range(200)),
                                         total=200, progress=report, cancel=cancel)
        self.assertEqual(self.registry.list(), [])
        self.assertFalse(list(Path(self.tmp.name).rglob("*.vlf")))
        self.assertIn(("index", 128, 200), events)
        events.clear()
        self.registry.import_entries(self.meta, [{"lemma":"original"}], total=1,
                                     progress=lambda *args: events.append(args))
        self.assertIn(("verify", 1, 1), events)
        self.assertIn(("publish", 1, 1), events)
        def should_not_read():
            self.fail("Duplicate import consumed entries")
            yield {}
        with self.assertRaises(DictionaryAlreadyInstalled):
            self.registry.import_entries(self.meta, should_not_read())
        self.assertEqual(len(self.registry.search("original")), 1)

    def test_rebuild_preserves_identity_and_old_on_failure(self):
        original = self.registry.import_entries(self.meta, [{"lemma":"old"}])
        slug = original["slug"]
        with self.assertRaises(ValueError):
            self.registry.import_entries(self.meta, [{}], rebuild=slug)
        self.assertEqual(len(self.registry.search("old")), 1)
        new = self.registry.import_entries(self.meta, [{"lemma":"new"}], rebuild=slug)
        self.assertEqual(original["id"], new["id"])
        self.assertNotEqual(original["path"], new["path"])
        self.assertEqual(len(self.registry.list()), 1)
        self.assertEqual(self.registry.search("old"), [])
        self.assertEqual(len(self.registry.search("new")), 1)
        self.assertTrue(Path(original["path"]).exists())
        self.assertEqual(self.registry.retired_generations()[0]["path"], original["path"])
        with self.assertRaises(ValueError):
            self.registry.import_entries(dict(self.meta, origin="other"), [{"lemma":"bad"}], rebuild=slug)

    def test_smart_search(self):
        self.registry.import_entries(dict(self.meta, language="en"), [
            {"lemma":"home"}, {"lemma":"homework"}, {"lemma":"house"}, {"lemma":"hone"},
            {"lemma":"receive"}, {"lemma":"water"}, {"lemma":"Água"}])
        hits = self.registry.search("home")
        self.assertEqual(hits[0]["match"], "exact")
        self.assertEqual(hits[0]["entry"]["lemma"], "home")
        self.assertEqual(hits[1]["entry"]["lemma"], "homework")
        self.assertIn("hone", [h["entry"]["lemma"] for h in hits])
        self.assertEqual(self.registry.search("recieve")[0]["entry"]["lemma"], "receive")
        self.assertEqual(self.registry.search("agua")[0]["entry"]["lemma"], "Água")
        self.assertEqual(self.registry.search("home", mode="exact")[0]["entry"]["lemma"], "home")

    def test_remove_dictionary_preserves_source(self):
        original = Path(self.tmp.name) / "source.json"
        original.write_text("original", encoding="utf-8")
        m = self.registry.import_entries(dict(self.meta, source_path=str(original)), [{"lemma":"demo"}])
        backup = self.registry.remove_dictionary(m["slug"])
        self.assertEqual(self.registry.list(), [])
        self.assertFalse(Path(m["path"]).exists())
        self.assertTrue(Path(backup).exists())
        self.assertEqual(original.read_text(encoding="utf-8"), "original")
        self.registry.import_entries(self.meta, [{"lemma":"new"}])

    def test_restricted_pickle_import(self):
        import gzip
        import pickle
        from verbum.importers import import_dictionary
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "historico.pklz"
            source.write_bytes(gzip.compress(pickle.dumps({
                "água": "líquido",
                "casa": {"definition": "moradia", "classe": "substantivo"},
            }, protocol=4)))
            result = import_dictionary(self.registry, None, source, "pickle")
            self.assertEqual(result["entries"], 2)
            self.assertEqual(len(self.registry.search("água", mode="exact")), 1)

    def test_restricted_pickle_rejects_globals(self):
        import pickle
        from verbum.importers import pickle_entries
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "unsafe.pkl"
            source.write_bytes(pickle.dumps(eval, protocol=4))
            with self.assertRaises(ValueError):
                list(pickle_entries(source))

    def test_pickle_import_normalizes_bytes_tuples_and_accented_filename(self):
        import gzip
        import pickle
        from verbum.importers import import_dictionary
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "Dicionário_Aurélio.pklz"
            source.write_bytes(gzip.compress(pickle.dumps({
                "água".encode("utf-8"): {
                    b"definition": "líquido".encode("utf-8"),
                    b"variants": (b"aguas", "água".encode("utf-8")),
                }
            }, protocol=4)))
            result = import_dictionary(self.registry, None, source, "pickle")
            self.assertEqual(result["entries"], 1)
            self.assertRegex(result["origin"], r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
            hit = self.registry.search("água", mode="exact")[0]["entry"]
            self.assertEqual(hit["definition"], "líquido")
            self.assertEqual(hit["variants"], ["aguas", "água"])

    def test_protocol0_class_pickle_uses_inert_proxy(self):
        import gzip
        import pickle
        from verbum.importers import import_dictionary

        class_payload = (
            b"ccopy_reg\n_reconstructor\np0\n"
            b"(clegacy_dictionary\nVerbete\np1\n"
            b"c__builtin__\nobject\np2\nNtp3\nRp4\n"
            b"(dp5\nVverbete\np6\nV\\u00e1gua\np7\ns"
            b"Vdefinicao\np8\nVl\\u00edquido\np9\nsb."
        )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "legado.pklz"
            source.write_bytes(gzip.compress(class_payload))
            value = list(__import__("verbum.importers", fromlist=["pickle_entries"]).pickle_entries(source))
            self.assertEqual(value[0]["lemma"], "água")

    def test_protocol0_reconstructor_does_not_import_original_class(self):
        import gzip
        from verbum.importers import pickle_entries
        payload = (
            b"ccopy_reg\n_reconstructor\np0\n"
            b"(cos\nsystem\np1\n"
            b"c__builtin__\nobject\np2\nNtp3\nRp4\n"
            b"(dp5\nVverbete\np6\nVseguro\np7\nsb."
        )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "proxy.pklz"
            source.write_bytes(gzip.compress(payload))
            rows = list(pickle_entries(source))
            self.assertEqual(rows[0]["lemma"], "seguro")

    def test_pickle_top_level_lemma_named_palavra_does_not_collapse_dictionary(self):
        import gzip
        import pickle
        from verbum.importers import import_dictionary

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "dicionario-aurelio.pklz"
            source.write_bytes(gzip.compress(pickle.dumps({
                "casa": {
                    "descricao": "Edifício destinado à habitação.",
                    "definicao_html": "<b>casa</b>",
                    "lema_original": "casa",
                    "alternativas": [],
                    "arquivo_origem": "Aurelio_pt_pt.BGL",
                },
                "palavra": {
                    "descricao": "Unidade lexical.",
                    "lema_original": "palavra",
                    "arquivo_origem": "Aurelio_pt_pt.BGL",
                },
                "verbete": {
                    "descricao": "Entrada de dicionário.",
                    "lema_original": "verbete",
                    "arquivo_origem": "Aurelio_pt_pt.BGL",
                },
            }, protocol=4)))

            result = import_dictionary(self.registry, None, source, "pickle")
            self.assertEqual(result["entries"], 3)
            casa = self.registry.search("casa", mode="exact")
            self.assertEqual(len(casa), 1)
            self.assertEqual(casa[0]["entry"]["lemma"], "casa")
            self.assertIn("habitação", casa[0]["entry"]["definition"])

    def test_pickle_single_entry_scalar_verbete_is_still_supported(self):
        import gzip
        import pickle
        from verbum.importers import pickle_entries

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "single.pklz"
            source.write_bytes(gzip.compress(pickle.dumps({
                "verbete": "casa",
                "descricao": "Edifício destinado à habitação.",
            }, protocol=4)))
            rows = list(pickle_entries(source))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["lemma"], "casa")

if __name__ == "__main__":
    unittest.main()
