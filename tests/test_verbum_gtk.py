import os
import tempfile
import unittest

@unittest.skipUnless(os.environ.get("VERBUM_GTK_TEST") == "1", "requires GTK display")
class GtkTests(unittest.TestCase):
    def test_window_and_entry(self):
        from verbum.gtk import Application, Window
        from gi.repository import Gtk
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.set_application_id("io.github.mwprado.Verbum.Test" + self._testMethodName.replace("_", ""))
            self.assertTrue(app.register(None))
            app.registry.import_entries(dict(title="Demo", language="en", origin="demo",
                function="general", license="CC0"), [{"lemma":"sample","definition":"Synthetic entry"}])
            win = Window(app, app.registry)
            self.assertIsNotNone(win.dictionary.get_row_at_index(0))
            self.assertIsNone(win.dictionary.get_row_at_index(1))
            self.assertEqual(win.dictionary.get_row_at_index(0).category, "general")
            self.assertEqual(win.dictionary.get_row_at_index(0).language_tag, "[en]")
            hit = app.registry.search("sample", dictionary="en-demo-general")[0]
            row = Gtk.ListBoxRow()
            row.hit = hit
            win.select_result(win.results, row)
            self.assertEqual(win.detail.get_first_child().get_first_child().get_text(), "sample")
            row.hit = dict(hit, entry={"lemma":"sample","definitions":["Synthetic entry"],"examples":["sample phrase"]})
            win.select_result(win.results, row)
            self.assertEqual(win.detail.get_first_child().get_first_child().get_text(), "sample")
            win.show_preferences()
            self.assertEqual(win.preferences_page.get_title(), "Dicionários")
            self.assertFalse(hasattr(win, "filters"))
            self.assertFalse(hasattr(win, "language"))
            self.assertFalse(hasattr(win, "kind"))
            self.assertIs(win.header.get_title_widget(), win.search)
            self.assertTrue(win.search.get_visible())
            self.assertFalse(win.search_bar.get_visible())
            from gi.repository import Adw
            self.assertIsInstance(win.sidebar_title, Adw.WindowTitle)
            self.assertEqual(win.sidebar_title.get_title(), "Verbum")
            self.assertIs(win.sidebar.get_first_child().get_title_widget(), win.sidebar_title)
            self.assertIs(win.pane.get_start_child(), win.sidebar)
            self.assertEqual(len(win.remove_buttons), 1)
            win.preferences.hide()
            self.assertTrue(win.import_action.get_enabled())
            self.assertEqual(len(win.rebuild_buttons), 1)
            self.assertEqual(win.rebuild_buttons[0].get_label(), "Reconstruir")
            win.show_import_dialog()
            self.assertEqual(win.import_format.get_model().get_n_items(), 5)
            win.import_format.set_selected(3)
            self.assertIn("TOML", win.import_description.get_text())
            win.import_dialog.response("cancel")
            self.assertIsNone(win.import_dialog)
            from pathlib import Path
            path = Path(root) / "sample.BGL"
            path.write_bytes(b"\x12\x34\x00\x01\x00\x06")
            dialog = win.open_bgl(path)
            self.assertEqual(dialog.get_heading(), "Confirmar importação")
            self.assertFalse(win.importing)
            dialog.response("cancel")
            self.assertFalse(win.import_panel.get_visible())
            win.importing = True
            from threading import Event
            win.import_cancel = Event()
            win.import_stage = ("index", 25, 100)
            win.render_import_progress()
            self.assertEqual(win.import_progress.get_fraction(), 0.25)
            win.cancel_import()
            self.assertTrue(win.import_cancel.is_set())
            win.importing = False
            win.on_close()
            win.destroy()

    def test_book_and_search_modes(self):
        from verbum.gtk import Application, Window
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.set_application_id("io.github.mwprado.Verbum.Test" + self._testMethodName.replace("_", ""))
            self.assertTrue(app.register(None))
            for origin, entries in (
                ("alpha", [{"lemma":"abacate", "definition":"Fruto."},
                           {"lemma":"casa", "definition":"Habitação."},
                           {"lemma":"casar", "definition":"Contrair matrimônio."}]),
                ("beta", [{"lemma":"casa", "definition":"Edifício da segunda fonte."},
                          {"lemma":"casamento", "definition":"União conjugal."}]),
            ):
                app.registry.import_entries(dict(title=origin, language="pt-br", origin=origin,
                    function="general", license="CC0"), entries)
            win = Window(app, app.registry)
            try:
                win.work = lambda fn, done: done(fn(), None)

                def assert_detail(lemma, definition):
                    self.assertEqual(win.detail.get_first_child().get_first_child().get_text(), lemma)
                    from gi.repository import Gtk
                    def texts(widget):
                        if isinstance(widget, Gtk.Label):
                            yield widget.get_text()
                        child = widget.get_first_child()
                        while child is not None:
                            yield from texts(child)
                            child = child.get_next_sibling()
                    self.assertIn(definition, list(texts(win.detail)))

                win.run_search_now()
                assert_detail("abacate", "Fruto.")
                self.assertTrue(win.browse_controls.get_visible())
                self.assertFalse(win.scope.get_visible())
                self.assertFalse(win.search_bar.get_visible())
                self.assertTrue(win.search.get_visible())
                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "abacate")
                win.navigate_word(1)
                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "casa")
                assert_detail("casa", "Habitação.")
                win.navigate_word(-1)
                assert_detail("abacate", "Fruto.")
                win.navigate_word(1)
                assert_detail("casa", "Habitação.")
                win.jump_browse("C")
                self.assertIn("alphabet-index-current", win.alphabet_buttons["C"].get_css_classes())
                win.search.set_text("casar")
                win.run_search_now()
                self.assertFalse(win.browse_controls.get_visible())
                self.assertTrue(win.scope.get_visible())
                self.assertTrue(win.search_bar.get_visible())
                self.assertIs(win.header.get_title_widget(), win.search)
                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "casar")
                win.search.set_text("casa")
                win.scope_all.set_active(True)
                win.run_search_now()
                self.assertEqual(win.search.get_text(), "casa")
                sources = set()
                row = win.results.get_first_child()
                while row is not None:
                    sources.add(row.hit["dictionary"])
                    row = row.get_next_sibling()
                self.assertEqual(len(sources), 2)
                win.dictionary.select_row(win.dictionary.get_row_at_index(1))
                self.assertTrue(win.scope_current.get_active())
                self.assertEqual(win.search.get_text(), "casa")
                assert_detail("casa", "Edifício da segunda fonte.")
                win.search.set_text("")
                win.run_search_now()
                assert_detail("casa", "Edifício da segunda fonte.")
                win.dictionary.select_row(win.dictionary.get_row_at_index(0))
                assert_detail("casa", "Habitação.")
                win.search.set_text("")
                win.run_search_now()
                self.assertTrue(win.browse_controls.get_visible())
                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "casa")
            finally:
                win.on_close()
                win.destroy()

    def test_fixed_lexicographic_sections_and_global_search(self):
        from verbum.gtk import Application, Window
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.set_application_id("io.github.mwprado.Verbum.TestTaxonomy")
            self.assertTrue(app.register(None))
            for title, origin, language, function, languages in (
                ("Longman", "longman", "en", "learner", []),
                ("Áureo", "aureo", "pt-br", "general", []),
                ("Rocha Pombo", "rocha", "pt-br", "synonyms", []),
                ("dicionario reg ver luft", "legacy-dicionario-reg-ver-luft", "und", "general", []),
                ("Trilíngue", "tri", "pt-br", "bilingual", ["en", "fr"]),
                ("Fonte", "source", "und", "unknown", []),
            ):
                app.registry.import_entries(
                    dict(title=title, origin=origin, language=language, function=function,
                         languages=languages, license="CC0"),
                    [{"lemma":"casa", "definition":title}])
            win = Window(app, app.registry)
            try:
                win.work = lambda fn, done: done(fn(), None)
                win.dictionary.invalidate_headers()
                rows = [win.dictionary.get_row_at_index(i) for i in range(6)]
                self.assertEqual([r.category for r in rows],
                                 ["general", "general", "synonyms", "regency", "bilingual", "other"])
                self.assertEqual([r.language_tag for r in rows],
                                 ["[pt]", "[en]", "[pt]", "[pt]", "[pt-en-fr]", "[und]"])
                self.assertEqual(rows[0].title_text, "Áureo")
                self.assertEqual(rows[0].get_header().get_text(), "Significados e acepções")
                self.assertIsNone(rows[1].get_header())
                self.assertEqual(rows[2].get_header().get_text(), "Sinônimos e antônimos")
                self.assertEqual(rows[3].get_header().get_text(), "Regência")
                self.assertEqual(rows[3].title_text, "Luft — Verbal")
                self.assertIsNone(win.dictionary.get_row_at_index(6))
                win.dictionary.select_row(rows[3])
                win.refresh_dictionaries()
                self.assertEqual(win.selected_dictionary(), rows[3].slug)
                win.search.set_text("casa")
                win.scope_all.set_active(True)
                win.run_search_now()
                self.assertEqual(len({win.results.get_row_at_index(i).hit["dictionary"]
                                      for i in range(6)}), 6)
            finally:
                win.on_close()
                win.destroy()
