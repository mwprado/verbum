import os
import tempfile
import unittest
from pathlib import Path
from verbum.core import Registry
from verbum.tei import convert_dictionary

def seed(app, root, metadata, entries):
    builder = Registry(Path(root)/"builder")
    result = builder.import_entries(metadata, entries)
    convert_dictionary(builder,result["slug"],Path(root)/"compiled")
    app.registry.scan_folder(Path(root)/"compiled")

@unittest.skipUnless(os.environ.get("VERBUM_GTK_TEST") == "1", "requires GTK display")
class GtkTests(unittest.TestCase):
    def test_window_and_entry(self):
        from verbum.gtk import Application, Window
        from gi.repository import Gtk
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.set_application_id("io.github.mwprado.Verbum.Test" + self._testMethodName.replace("_", ""))
            self.assertTrue(app.register(None))
            seed(app, root, dict(title="Demo", language="en", origin="demo",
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
            self.assertIsInstance(win.pane, Adw.OverlaySplitView)
            self.assertIsInstance(win.reader_pane, Adw.OverlaySplitView)
            self.assertIs(win.pane.get_sidebar(), win.sidebar)
            self.assertEqual(len(win.alphabet_buttons),27)
            self.assertEqual(len(win.breakpoints),2)
            self.assertIn("sample",win.entry_text())
            self.assertIn("Synthetic entry",win.entry_text())
            win.change_zoom(10)
            self.assertEqual(win.zoom,110)
            win.change_zoom(0,reset=True)
            self.assertEqual(win.zoom,100)
            win.lookup_action("serif").activate(None)
            self.assertTrue(win.serif)
            win.pane.set_collapsed(True)
            win.pane.set_show_sidebar(True)
            win.close_overlay(win.pane)
            self.assertFalse(win.pane.get_show_sidebar())
            self.assertEqual(len(win.remove_buttons), 1)
            win.preferences.hide()
            self.assertIsNone(win.lookup_action("import"))
            self.assertFalse(hasattr(win, "import_panel"))
            self.assertFalse(hasattr(win, "rebuild_dictionary"))
            win.on_close()
            win.destroy()

    def test_gui_uses_daemon(self):
        import threading
        from unittest.mock import patch
        from verbum.daemon import LexicalServer
        from verbum.client import Client
        from verbum.gtk import Application, Window

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            builder = Registry(root / "builder")
            result = builder.import_entries(
                dict(title="Remote", language="en", origin="remote",
                     function="general", license="CC0"),
                [{"lemma": "remote", "definition": "Remote synthetic entry"}])
            convert_dictionary(builder, result["slug"], root / "compiled")
            registry = Registry(root / "reader", vlf3_only=True)
            registry.refresh_folder(root / "compiled")
            path = root / "verbumd.sock"
            with LexicalServer(registry, path) as daemon:
                worker = threading.Thread(target=daemon.serve_forever,
                                          kwargs={"poll_interval": .01})
                worker.start()
                try:
                    with patch.dict(os.environ, {"VERBUM_SOCKET": str(path)}):
                        app = Application()
                    self.assertIsInstance(app.registry, Client)
                    app.set_application_id("io.github.mwprado.Verbum.TestDaemon")
                    self.assertTrue(app.register(None))
                    win = Window(app, app.registry)
                    try:
                        win.work = lambda fn, done, **kwargs: done(fn(), None)
                        win.search.set_text("remote")
                        win.run_search_now()
                        hit = win.results.get_selected_row().hit
                        self.assertEqual(hit["entry"]["lemma"], "remote")
                        win.show_preferences()
                        self.assertEqual(len(win.remove_buttons), 1)
                    finally:
                        win.on_close()
                        win.destroy()
                finally:
                    daemon.shutdown()
                    worker.join(5)

    def test_gui_remote_http_reader(self):
        import threading, time
        from gi.repository import GLib
        from verbum.client import Client
        from verbum.api import APIHTTPServer
        from verbum.daemon import LexicalServer
        from verbum.remote import RemoteClient
        from verbum.gtk import Application, Window

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            builder = Registry(root / "builder")
            result = builder.import_entries(
                dict(title="Remote demo", language="en", origin="remote", function="general", license="CC0"),
                [{"lemma":"alpha","definition":"First synthetic entry"},
                 {"lemma":"beta","definition":"Second synthetic entry"}])
            convert_dictionary(builder, result["slug"], root / "compiled")
            registry = Registry(root / "reader", vlf3_only=True)
            registry.refresh_folder(root / "compiled")
            with LexicalServer(registry, root / "remote.sock") as daemon:
                dt = threading.Thread(target=daemon.serve_forever, kwargs={"poll_interval": .01})
                dt.start()
                try:
                    with APIHTTPServer(("127.0.0.1", 0), Client(root / "remote.sock", activate=False), "c"*43) as http:
                        ht = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .01})
                        ht.start()
                        try:
                            remote = RemoteClient(f"http://127.0.0.1:{http.server_port}", "c"*43)
                            # Start in a remote-only machine without a local daemon.
                            app = Application(registry=Client(root / "missing.sock", activate=False))
                            app.set_application_id("io.github.mwprado.Verbum.TestRemote")
                            self.assertTrue(app.register(None))
                            win = Window(app, app.registry)
                            try:
                                self.assertIsNone(win.dictionary.get_row_at_index(0))
                                # Use the same switch path as the connection dialog.
                                win.switch_connection(remote)
                                deadline = time.monotonic()+5
                                while win.connecting and time.monotonic()<deadline:
                                    while GLib.MainContext.default().pending():
                                        GLib.MainContext.default().iteration(False)
                                    time.sleep(.01)
                                self.assertFalse(win.connecting)
                                self.assertIs(win.registry, remote)
                                self.assertIsNotNone(win.dictionary.get_row_at_index(0))
                                self.assertIn("127.0.0.1", win.connection_label.get_text())
                                win.work = lambda fn, done, **kwargs: done(fn(), None)
                                win.search.set_text("beta")
                                win.run_search_now()
                                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "beta")
                                win.search.set_text("")
                                win.run_search_now()
                                win.jump_browse("B")
                                self.assertEqual(win.results.get_selected_row().hit["entry"]["lemma"], "beta")
                                win.show_preferences()
                                self.assertEqual(win.remove_buttons, [])
                                win.preferences.hide()
                                win.switch_connection(registry)
                                self.assertIs(win.registry, registry)
                                self.assertEqual(win.connection_label.get_text(), "Biblioteca local")
                                win.show_preferences()
                                self.assertEqual(len(win.remove_buttons), 1)
                            finally:
                                win.on_close()
                                win.destroy()
                        finally:
                            http.shutdown()
                            ht.join(5)
                finally:
                    daemon.shutdown()
                    dt.join(5)

    def test_rebuild_indexes_button(self):
        import sqlite3
        from verbum.gtk import Application, Window
        from verbum.indexes import has_indexes
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.set_application_id("io.github.mwprado.Verbum.TestRefresh")
            self.assertTrue(app.register(None))
            seed(app, root, dict(title="Demo",language="en",origin="demo",
                function="general",license="CC0"), [{"lemma":"sample","definition":"Synthetic entry"}])
            path = next((Path(root)/"compiled").glob("*.vlf"))
            with sqlite3.connect(path) as db:
                db.execute("DROP TABLE vlf_spell_grams")
            win = Window(app, app.registry)
            try:
                win.work = lambda fn, done, **kwargs: done(fn(), None)
                from gi.repository import Gtk
                from unittest.mock import patch
                win.show_preferences()
                def walk(widget):
                    yield widget
                    child = widget.get_first_child()
                    while child is not None:
                        yield from walk(child)
                        child = child.get_next_sibling()
                def rebuild_control():
                    menu = next(w for w in walk(win.preferences_page) if isinstance(w,Gtk.MenuButton) and w.get_tooltip_text()=="Manutenção da pasta")
                    return next(w for w in walk(menu.get_popover()) if isinstance(w,Gtk.Button) and w.get_label()=="Reconstruir índices")
                with patch.object(win,"show_error_dialog"):
                    win.scan_dictionary_folder(str(path.parent))
                with sqlite3.connect(path) as db:
                    self.assertFalse(has_indexes(db))
                # Refresh rebuilt the preferences page: locate the live button.
                rebuild_control().emit("clicked")
                self.assertIsNotNone(win.rebuild_dialog)
                win.rebuild_dialog.response("cancel")
                with sqlite3.connect(path) as db:
                    self.assertFalse(has_indexes(db))
                rebuild_control().emit("clicked")
                win.rebuild_dialog.response("rebuild")
                with sqlite3.connect(path) as db:
                    self.assertTrue(has_indexes(db))
                self.assertEqual(len(app.registry.list()),1)
            finally:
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
                seed(app, root, dict(title=origin, language="pt-br", origin=origin,
                    function="general", license="CC0"), entries)
            win = Window(app, app.registry)
            try:
                win.work = lambda fn, done, **kwargs: done(fn(), None)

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
                seed(app, root, 
                    dict(title=title, origin=origin, language=language, function=function,
                         languages=languages, license="CC0"),
                    [{"lemma":"casa", "definition":title}])
            win = Window(app, app.registry)
            try:
                win.work = lambda fn, done, **kwargs: done(fn(), None)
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
