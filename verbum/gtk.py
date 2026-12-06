"""Native GTK4/libadwaita frontend for Verbum."""
import concurrent.futures
import tempfile
from .compat import tomllib
import threading
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .core import Registry, ImportCancelled, DictionaryAlreadyInstalled, lexical_index
from .catalog import catalog_list
from .importers import IMPORT_FORMATS, import_dictionary
from .media import get_media
from .result_labels import result_labels
from .taxonomy import (
    CATEGORIES, CATEGORY_NAMES, category_for, language_tag, alphabetical_key,
    display_name_override,
)

APP_ID = "io.github.mwprado.Verbum"

def label(text="", css=None):
    w = Gtk.Label(label=str(text), xalign=0, wrap=True, selectable=True)
    if css:
        w.add_css_class(css)
    return w

def scroll(child):
    w = Gtk.ScrolledWindow()
    w.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    w.set_child(child)
    return w

def button(text, callback):
    w = Gtk.Button(label=text)
    w.connect("clicked", callback)
    return w

def clear(box):
    while box.get_first_child():
        box.remove(box.get_first_child())

def values(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


SOURCE_NAMES = {
    "aurelio": "Aurélio",
    "longman": "LDOCE",
    "michaelis": "Michaelis",
    "houaiss": "Houaiss",
    "abl": "VOLP",
    "wiktionary": "Wiktionary",
}


def dictionary_identity(manifest):
    """Return compact source name and optional edition title for display."""
    if not isinstance(manifest, dict):
        return "", ""
    source = display_name_override(manifest) or manifest.get("display_name")
    if not isinstance(source, str) or not source.strip():
        source = SOURCE_NAMES.get(manifest.get("origin"), manifest.get("title", ""))
    source = str(source).strip()

    title = manifest.get("edition_title") or manifest.get("title") or ""
    title = str(title).strip()
    if title.casefold() == source.casefold():
        title = ""
    return source, title

class Window(Adw.ApplicationWindow):
    def __init__(self, app, registry):
        super().__init__(application=app, title="Verbum", default_width=1120, default_height=760)
        self.registry = registry

        # The # + A..Z strip must behave like narrow physical-dictionary tabs,
        # not like 27 full GNOME buttons.  Scope the override to this class.
        self.index_css = Gtk.CssProvider()
        self.index_css.load_from_data(
            b"""
            .alphabet-index {
                min-width: 0;
                min-height: 0;
                padding: 2px 2px;
                margin: 0;
                border-radius: 2px;
            }
            .alphabet-index-current {
                color: @accent_fg_color;
                background-color: @accent_bg_color;
                font-weight: 700;
            }
            .verbum-reading { border: 1px solid alpha(currentColor, 0.13); border-radius: 12px; }
            .verbum-grammar, .verbum-example { font-style: italic; }
            .verbum-sense-number { color: @accent_color; font-weight: 700; }
            .dictionary-icon-general { color: @accent_color; }
            .dictionary-section { font-weight: 600; }
            .dictionary-icon-bilingual { color: #26a269; }
            .dictionary-icon-etymological { color: #813d9c; }
            .dictionary-icon-phraseological { color: #1c71d8; }
            .dictionary-icon-terminological { color: #2ec27e; }
            .dictionary-icon-ideological { color: #c64600; }
            .dictionary-icon-onomastic { color: #613583; }
            .dictionary-icon-orthographic { color: #9141ac; }
            .dictionary-icon-regency { color: #986a44; }
            .dictionary-icon-synonyms { color: #b5830b; }
            .dictionary-icon-phonetic { color: #1a7f9b; }
            """
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self.index_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.generation = 0
        self.detail_generation = 0
        self.timeout = 0
        self.closed = False
        self.importing = False
        self.audio = None
        self.audio_path = None
        self.temp = tempfile.TemporaryDirectory(prefix="verbum-audio-")
        self.connect("close-request", self.on_close)
        # Nautilus-inspired navigation: one sidebar and a content header.
        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(outer)
        self.set_content(self.toast_overlay)
        self.preferences = None
        self.history = []
        self.history_position = -1
        self.restoring_history = False
        self.refreshing_sidebar = False
        self.browse_current_hit = None
        self.browse_current_index = None
        self.browse_positions = {}
        self.list_has_before = self.list_has_after = False
        self.history_target = None
        self.updating_scope = False
        self.rendering_hits = False
        self.pane = Gtk.Paned(
            orientation=Gtk.Orientation.HORIZONTAL,
            position=280,
            vexpand=True,
            hexpand=True,
        )
        outer.append(self.pane)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar = left
        left.add_css_class("sidebar")
        left.set_size_request(240, -1)
        self.pane.set_start_child(left)
        self.pane.set_resize_start_child(False)
        self.pane.set_shrink_start_child(False)
        sidebar_header = Adw.HeaderBar()
        sidebar_header.set_show_end_title_buttons(False)
        self.sidebar_title = Adw.WindowTitle(title="Verbum")
        sidebar_header.set_title_widget(self.sidebar_title)
        left.append(sidebar_header)
        self.dictionary = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.dictionary.add_css_class("navigation-sidebar")
        self.dictionary.set_header_func(self.dictionary_section_header)
        self.dictionary.connect("row-selected", self.on_dictionary_selected)
        sc = scroll(self.dictionary)
        sc.set_vexpand(True)
        left.append(sc)
        self.status = label("Consulte os dicionários locais.", "dim-label")
        self.status.set_selectable(False)
        self.status.set_margin_start(12)
        self.status.set_margin_end(12)
        self.status.set_margin_top(8)
        self.status.set_margin_bottom(12)
        left.append(self.status)
        self.import_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                    margin_start=12, margin_end=12, margin_bottom=12)
        self.import_panel.set_visible(False)
        left.append(self.import_panel)
        self.import_title = label("", "heading")
        self.import_title.set_selectable(False)
        self.import_panel.append(self.import_title)
        self.import_progress = Gtk.ProgressBar(show_text=False)
        self.import_panel.append(self.import_progress)
        self.import_status = label("", "dim-label")
        self.import_status.set_selectable(False)
        self.import_panel.append(self.import_status)
        self.cancel_import_button = button("Cancelar importação", self.cancel_import)
        self.import_panel.append(self.cancel_import_button)
        self.import_timer = 0
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.pane.set_end_child(right)
        header = Adw.HeaderBar()
        self.header = header
        header.set_show_start_title_buttons(False)
        self.back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Consulta anterior", sensitive=False)
        self.forward = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Próxima consulta", sensitive=False)
        self.back.connect("clicked", lambda *_: self.navigate_history(-1))
        self.forward.connect("clicked", lambda *_: self.navigate_history(1))
        header.pack_start(self.back)
        header.pack_start(self.forward)
        self.search = Gtk.SearchEntry(placeholder_text="Buscar verbetes",
                                      hexpand=True, width_chars=32)
        header.set_title_widget(self.search)
        menu = Gio.Menu()
        def add_action(name, callback):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            return action
        self.import_action = add_action("import", self.show_import_dialog)
        add_action("preferences", self.show_preferences)
        add_action("new-window", lambda *_: self.get_application().new_window())
        add_action("about", self.show_about)
        add_action("fullscreen", lambda *_: self.unfullscreen() if self.is_fullscreen() else self.fullscreen())
        sidebar_action = Gio.SimpleAction.new_stateful("sidebar", None, GLib.Variant.new_boolean(True))
        def toggle_sidebar(action, _):
            visible = not action.get_state().get_boolean()
            self.sidebar.set_visible(visible)
            action.set_state(GLib.Variant.new_boolean(visible))
        sidebar_action.connect("activate", toggle_sidebar)
        self.add_action(sidebar_action)
        for items in [
            [("Nova janela", "win.new-window"), ("Importar dicionário…", "win.import")],
            [("Mostrar barra lateral", "win.sidebar"), ("Tela cheia", "win.fullscreen")],
            [("Preferências", "win.preferences"), ("Sobre o Verbum", "win.about")],
        ]:
            section = Gio.Menu()
            for title, action in items:
                section.append(title, action)
            menu.append_section(None, section)
        self.menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                          tooltip_text="Menu principal")
        sidebar_header.pack_end(self.menu_button)
        self.compact_menu = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, visible=False)
        header.pack_end(self.compact_menu)
        self.sidebar.connect("notify::visible", lambda *_:
                             self.compact_menu.set_visible(not self.sidebar.get_visible()))
        right.append(header)
        # Search is always in the native header bar.  Only the scope row
        # occupies a second line when a query is active.
        self.search_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                                  margin_start=12, margin_end=12, margin_top=6, margin_bottom=6,
                                  halign=Gtk.Align.END, visible=False)
        self.scope = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.scope.add_css_class("linked")
        self.scope_current = Gtk.ToggleButton(label="Dicionário atual", active=True)
        self.scope_all = Gtk.ToggleButton(label="Todos os dicionários")
        self.scope_all.set_group(self.scope_current)
        for control in (self.scope_current, self.scope_all):
            self.scope.append(control)
            control.connect("toggled", self.on_scope_changed)
        self.search_bar.append(self.scope)
        right.append(self.search_bar)

        self.reader_pane = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL,
                                     position=260, vexpand=True, hexpand=True,
                                     margin_start=12, margin_end=12, margin_bottom=12)
        right.append(self.reader_pane)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        words.set_size_request(210, -1)
        self.reader_pane.set_start_child(words)
        self.reader_pane.set_resize_start_child(False)
        self.reader_pane.set_shrink_start_child(False)
        self.results_title = label("Verbetes", "heading")
        self.results_title.set_selectable(False)
        self.results_title.set_margin_start(8)
        self.results_title.set_margin_top(8)
        words.append(self.results_title)
        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.results.add_css_class("navigation-sidebar")
        self.results.connect("row-selected", self.on_result_selected)
        self.result_scroll = scroll(self.results)
        self.result_scroll.set_vexpand(True)
        words.append(self.result_scroll)

        # Dictionary-style bottom index.  Keep the full # + A..Z row
        # visible whenever the window has enough width.
        self.browse_controls = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=2,
            margin_start=12,
            margin_end=12,
            margin_top=4,
            margin_bottom=6,
        )

        self.alphabet_buttons = {}
        for keys in ("#ABCDEFGHIJKLM", "NOPQRSTUVWXYZ"):
            alphabet = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0,
                               homogeneous=True, hexpand=True)
            for key in keys:
                jump = Gtk.Button(label=key)
                jump.add_css_class("flat")
                jump.add_css_class("alphabet-index")
                jump.set_tooltip_text("Números e símbolos" if key == "#" else
                                      "Primeiro verbete com " + key)
                jump.connect("clicked", lambda _button, value=key: self.jump_browse(value))
                self.alphabet_buttons[key] = jump
                alphabet.append(jump)
            self.browse_controls.append(alphabet)
        index_edges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                              halign=Gtk.Align.CENTER)
        self.index_first = Gtk.Button(icon_name="go-first-symbolic", tooltip_text="Primeiro verbete da letra")
        self.index_last = Gtk.Button(icon_name="go-last-symbolic", tooltip_text="Último verbete da letra")
        self.current_index_label = Gtk.Label(label="", width_chars=2)
        self.current_index_label.add_css_class("dim-label")
        for control, edge in ((self.index_first, "first"), (self.index_last, "last")):
            control.add_css_class("flat")
            control.connect("clicked", lambda _, value=edge: self.jump_index_edge(value))
        index_edges.append(self.index_first)
        index_edges.append(self.current_index_label)
        index_edges.append(self.index_last)
        self.browse_controls.prepend(index_edges)
        words.append(self.browse_controls)

        reader = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True,
                         margin_start=8)
        reader.add_css_class("verbum-reading")
        self.reader_pane.set_end_child(reader)
        self.reader_pane.set_shrink_end_child(False)
        self.detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                              margin_start=24, margin_end=24, margin_top=24, margin_bottom=24)
        clamp = Adw.Clamp(maximum_size=900, tightening_threshold=580)
        clamp.set_child(self.detail)
        self.content_scroll = scroll(clamp)
        self.content_scroll.set_vexpand(True)
        reader.append(self.content_scroll)
        reader.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        navigation = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                             margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.word_previous = Gtk.Button(label="‹ Anterior", sensitive=False)
        self.word_next = Gtk.Button(label="Próximo ›", sensitive=False)
        self.word_previous.connect("clicked", lambda *_: self.navigate_word(-1))
        self.word_next.connect("clicked", lambda *_: self.navigate_word(1))
        navigation.append(self.word_previous)
        navigation.append(Gtk.Box(hexpand=True))
        navigation.append(self.word_next)
        reader.append(navigation)
        shortcuts = Gtk.ShortcutController()
        shortcuts.set_scope(Gtk.ShortcutScope.MANAGED)
        shortcuts.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>f"),
            Gtk.CallbackAction.new(self.focus_search),
        ))
        self.add_controller(shortcuts)
        self.search.connect("changed", self.schedule_search)
        self.search.connect("activate", lambda *_: self.run_search_now())
        self.refresh_dictionaries()
        self.show_empty()

    def focus_search(self, *_):
        self.search.grab_focus()
        return True

    def show_empty(self, title="Pesquisar palavras", description="Digite uma palavra ou importe um dicionário para começar."):
        self.reset_detail()
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        page = Adw.StatusPage(icon_name="system-search-symbolic", title=title, description=description)
        self.detail.append(page)

    def selected_dictionary(self):
        row = self.dictionary.get_selected_row()
        return getattr(row, "slug", None)

    @staticmethod
    def dictionary_section_header(row, before, *_):
        """Native fixed ListBox headers; they are not selectable rows."""
        if before is not None and before.category == row.category:
            row.set_header(None)
            return
        heading = Gtk.Label(label=CATEGORY_NAMES[row.category], xalign=0,
                            wrap=True, margin_start=12, margin_end=8,
                            margin_top=14, margin_bottom=5)
        heading.add_css_class("dim-label")
        heading.add_css_class("dictionary-section")
        row.set_header(heading)

    @staticmethod
    def dictionary_title(manifest):
        source_name, edition_title = dictionary_identity(manifest)
        title = source_name or manifest["title"]
        if manifest["origin"] == "luft":
            description = (edition_title or manifest["title"]).casefold()
            if "nominal" in description:
                title = "Luft — Nominal"
            elif "verbal" in description:
                title = "Luft — Verbal"
        return title

    def refresh_dictionaries(self):
        old_dictionary = self.selected_dictionary()
        self.manifests = self.registry.list()
        self.import_action.set_enabled(not self.importing and not self.registry.folder_mode())
        self.populate_sidebar(old_dictionary)

    def populate_sidebar(self, preferred=None):
        order = {key: index for index, (key, _) in enumerate(CATEGORIES)}
        manifests = sorted(self.manifests, key=lambda m: (
            order[category_for(m)], alphabetical_key(self.dictionary_title(m)), m["slug"]))
        self.refreshing_sidebar = True
        try:
            clear(self.dictionary)
            selected = None
            for m in manifests:
                row = Gtk.ListBoxRow()
                row.slug = m["slug"]
                row.category = category_for(m)
                row.title_text = self.dictionary_title(m)
                row.language_tag = language_tag(m)
                box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                              margin_start=12, margin_end=12, margin_top=7, margin_bottom=7)
                icon = Gtk.Image.new_from_icon_name("x-office-address-book-symbolic")
                icon.add_css_class("dictionary-icon-" + row.category)
                box.append(icon)
                name = Gtk.Label(label=row.title_text, xalign=0, hexpand=True,
                                 ellipsize=Pango.EllipsizeMode.END)
                box.append(name)
                language = Gtk.Label(label=row.language_tag, xalign=1)
                language.add_css_class("dim-label")
                language.add_css_class("caption")
                box.append(language)
                _, edition_title = dictionary_identity(m)
                row.set_tooltip_text((edition_title or m["title"]) + " " + row.language_tag)
                row.set_child(box)
                self.dictionary.append(row)
                if row.slug == preferred:
                    selected = row
            self.dictionary.select_row(selected or self.dictionary.get_row_at_index(0))
        finally:
            self.refreshing_sidebar = False
        self.dictionary.invalidate_headers()
        self.schedule_search()

    def on_dictionary_selected(self, *_):
        if not self.refreshing_sidebar:
            self.browse_current_hit = None
            self.browse_current_index = None
            # Clicking a dictionary explicitly selects its search scope.
            self.updating_scope = True
            try:
                if self.selected_dictionary():
                    self.scope_current.set_active(True)
            finally:
                self.updating_scope = False
            self.history_target = None
            self.run_search_now()

    def searching(self):
        return bool(self.search.get_text().strip())

    def update_mode(self):
        selected = self.selected_dictionary()
        searching = self.searching()
        row = self.dictionary.get_selected_row()
        manifest = next((m for m in self.manifests if m["slug"] == selected), None)
        name, edition = dictionary_identity(manifest)
        if row is not None:
            name = row.title_text
        self.updating_scope = True
        try:
            self.scope_current.set_label(name or "Dicionário atual")
            self.scope_current.set_sensitive(bool(selected))
            if not selected:
                self.scope_all.set_active(True)
        finally:
            self.updating_scope = False
        global_search = searching and self.scope_all.get_active()
        self.scope.set_visible(searching)
        self.search_bar.set_visible(searching)
        self.browse_controls.set_visible(bool(selected) and not searching)
        source = "Todos os dicionários" if global_search else name
        title = "Resultados" if searching else "Verbetes"
        self.results_title.set_text(title + (" · " + source if source else ""))
        self.results_title.set_tooltip_text(None if global_search else edition or None)
        self.search.set_placeholder_text("Buscar verbetes")

    def on_scope_changed(self, control):
        if not self.updating_scope and control.get_active():
            self.schedule_search()

    def on_result_selected(self, box, row):
        if row is not None and not self.rendering_hits:
            self.select_result(box, row)

    def run_search_now(self):
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0
        self.generation += 1
        self.run_search()

    def remember_hit(self, hit):
        if self.restoring_history:
            return
        state = (self.search.get_text(), hit, self.selected_dictionary(), self.scope_all.get_active())
        if self.history_position >= 0:
            last = self.history[self.history_position]
            if last[0] == state[0] and last[1]["dictionary"] == hit["dictionary"] and last[1]["entry_id"] == hit["entry_id"]:
                return
        self.history = self.history[:self.history_position+1] + [state]
        self.history_position = len(self.history)-1
        self.update_history_buttons()

    def update_history_buttons(self):
        self.back.set_sensitive(self.history_position > 0)
        self.forward.set_sensitive(self.history_position + 1 < len(self.history))

    def navigate_history(self, direction):
        target = self.history_position + direction
        if not 0 <= target < len(self.history):
            return
        self.history_position = target
        query, hit, dictionary, all_scope = self.history[target]
        row = self.dictionary.get_first_child()
        while row is not None:
            if row.slug == dictionary:
                self.dictionary.select_row(row)
                break
            row = row.get_next_sibling()
        if not query.strip():
            self.browse_positions[hit["dictionary"]] = hit["entry_id"]
        self.updating_scope = True
        try:
            (self.scope_all if all_scope else self.scope_current).set_active(True)
        finally:
            self.updating_scope = False
        self.search.set_text(query)
        self.history_target = (hit["dictionary"], hit["entry_id"])
        self.run_search_now()
        self.update_history_buttons()

    def show_about(self, *_):
        from . import __version__
        dialog = Adw.AboutWindow(transient_for=self, application_name="Verbum",
                                 application_icon=APP_ID,
                                 version=__version__, developer_name="Verbum",
                                 website="https://github.com/mwprado/verbum")
        dialog.present()

    def copy_error(self, message):
        self.get_clipboard().set(str(message))
        self.toast_overlay.add_toast(Adw.Toast.new("Erro copiado para a área de transferência"))

    def show_error_dialog(self, heading, message, *, transient=None):
        """Show a compact error dialog with expandable technical details."""
        message = str(message)
        dialog = Adw.MessageDialog(
            transient_for=transient or self,
            heading=heading,
            body="A operação não pôde ser concluída.",
        )

        expander = Gtk.Expander(label="Mais informações")
        expander.set_margin_top(6)

        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=8,
            margin_top=8,
        )

        buffer = Gtk.TextBuffer()
        buffer.set_text(message)
        details = Gtk.TextView(
            buffer=buffer,
            editable=False,
            cursor_visible=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=8,
            right_margin=8,
            top_margin=8,
            bottom_margin=8,
        )
        details.add_css_class("view")
        details.set_monospace(True)

        scroller = Gtk.ScrolledWindow(
            min_content_height=84,
            max_content_height=220,
            propagate_natural_height=True,
        )
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(details)
        box.append(scroller)

        copy = Gtk.Button(label="Copiar erro")
        copy.set_halign(Gtk.Align.END)
        copy.connect("clicked", lambda *_: self.copy_error(message))
        box.append(copy)

        expander.set_child(box)
        dialog.set_extra_child(expander)
        dialog.add_response("close", "Fechar")
        dialog.set_close_response("close")
        dialog.present()
        return dialog

    def work(self, fn, done):
        future = self.pool.submit(fn)
        def finish(f):
            def deliver():
                if not self.closed:
                    try:
                        result = f.result()
                    except Exception as exc:
                        done(None, exc)
                    else:
                        done(result, None)
                return GLib.SOURCE_REMOVE
            GLib.idle_add(deliver)
        future.add_done_callback(finish)

    def schedule_search(self, *_):
        self.history_target = None
        self.update_mode()
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        self.generation += 1
        if self.timeout:
            GLib.source_remove(self.timeout)
        self.timeout = GLib.timeout_add(180, self.run_search)

    def render_hits(self, hits, *, auto_select=True, selected_id=None):
        self.rendering_hits = True
        chosen = None
        target = self.history_target
        try:
            clear(self.results)
            for hit, (lemma, pos) in zip(hits, result_labels(hits)):
                row = Gtk.ListBoxRow()
                row.hit = hit
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                              margin_start=10, margin_end=10, margin_top=8, margin_bottom=8)
                box.append(Gtk.Label(label=lemma, xalign=0, ellipsize=Pango.EllipsizeMode.END))
                manifest = next((m for m in self.manifests if m["slug"] == hit["dictionary"]), None)
                name, edition = dictionary_identity(manifest)
                meta = (" · ".join(filter(None, (edition or name or hit["dictionary"], pos)))
                        if self.searching() and self.scope_all.get_active() else pos)
                if meta:
                    grammar = Gtk.Label(label=meta, xalign=0, ellipsize=Pango.EllipsizeMode.END)
                    grammar.add_css_class("dim-label")
                    grammar.add_css_class("caption")
                    box.append(grammar)
                row.set_tooltip_text(lemma + "\n" + (edition or name or hit["dictionary"]))
                row.set_child(box)
                self.results.append(row)
                if target == (hit["dictionary"], hit["entry_id"]):
                    chosen = row
                elif target is None and selected_id == hit["entry_id"]:
                    chosen = row
            self.result_scroll.set_visible(True)
        finally:
            self.rendering_hits = False
        self.history_target = None
        if hits and auto_select:
            row = chosen or self.results.get_row_at_index(0)
            self.restoring_history = target is not None
            self.rendering_hits = True
            try:
                # Explicitly render the initial entry, even if GTK selected
                # this row while the list was being populated.
                self.results.select_row(row)
                self.select_result(self.results, row)
            finally:
                self.rendering_hits = False
                self.restoring_history = False
            self.scroll_to_row(row)
        else:
            self.update_word_buttons()

    def scroll_to_row(self, row):
        def align():
            if self.closed or row.get_parent() != self.results:
                return GLib.SOURCE_REMOVE
            ok, bounds = row.compute_bounds(self.results)
            if ok:
                adj = self.result_scroll.get_vadjustment()
                top = bounds.get_y()
                bottom = top + bounds.get_height()
                if top < adj.get_value():
                    adj.set_value(top)
                elif bottom > adj.get_value() + adj.get_page_size():
                    adj.set_value(bottom - adj.get_page_size())
            return GLib.SOURCE_REMOVE
        GLib.idle_add(align)

    def update_word_buttons(self):
        row = self.results.get_selected_row()
        browse = not self.searching()
        self.word_previous.set_sensitive(bool(row and (
            row.get_prev_sibling() or (browse and self.list_has_before))))
        self.word_next.set_sensitive(bool(row and (
            row.get_next_sibling() or (browse and self.list_has_after))))

    def update_browse_navigation(self, hit):
        selected = self.selected_dictionary()
        visible = bool(selected) and not self.searching()
        self.browse_controls.set_visible(visible)
        if not visible:
            return
        if hit is not None and hit.get("dictionary") == selected:
            self.browse_current_hit = hit
            self.browse_positions[selected] = hit["entry_id"]
            self.browse_current_index = hit.get("index") or lexical_index(hit["entry"]["lemma"])
        index = self.browse_current_index
        indexed = index in self.alphabet_buttons
        self.index_first.set_sensitive(indexed)
        self.index_last.set_sensitive(indexed)
        self.current_index_label.set_text(index or "·")
        for key, control in self.alphabet_buttons.items():
            if key == index:
                control.add_css_class("alphabet-index-current")
            else:
                control.remove_css_class("alphabet-index-current")

    def show_browse_window(self, window):
        self.list_has_before = window["has_before"]
        self.list_has_after = window["has_after"]
        self.render_hits(window["hits"], selected_id=window["entry_id"])
        if window["hits"]:
            self.status.set_text("Navegando pelo dicionário.")
        else:
            self.browse_current_hit = self.browse_current_index = None
            self.show_empty("Dicionário vazio", "Nenhum verbete disponível.")
            self.update_browse_navigation(None)

    def jump_browse(self, letter, edge="first"):
        selected = self.selected_dictionary()
        if not selected or self.searching():
            return
        self.run_browse_request(selected, lambda: self.registry.browse_entry(
            selected, letter=letter, edge=edge), "Nenhum verbete neste índice.")

    def jump_index_edge(self, edge):
        index = self.browse_current_index
        if index in self.alphabet_buttons:
            self.jump_browse(index, edge=edge)

    def navigate_word(self, direction):
        row = self.results.get_selected_row()
        if row is None:
            return
        neighbor = row.get_prev_sibling() if direction < 0 else row.get_next_sibling()
        if neighbor is not None:
            self.results.select_row(neighbor)
            self.scroll_to_row(neighbor)
        elif not self.searching():
            self.navigate_browse(direction)

    def navigate_browse(self, direction):
        selected = self.selected_dictionary()
        current = self.browse_current_hit
        if self.searching() or not selected or current is None or current["dictionary"] != selected:
            return
        self.run_browse_request(selected, lambda: self.registry.browse_entry(
            selected, current["entry_id"], direction=direction), "Limite do dicionário.")

    def run_browse_request(self, selected, anchor, empty_message):
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0
        generation = self.generation = self.generation + 1
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        self.status.set_text("Abrindo dicionário…")

        def load():
            hit = anchor()
            return self.registry.browse_window(selected, hit["entry_id"]) if hit else None

        def complete(window, error):
            if generation != self.generation:
                return
            if error:
                self.status.set_text(str(error))
                self.update_word_buttons()
            elif window is None:
                self.status.set_text(empty_message)
                self.update_word_buttons()
            else:
                self.show_browse_window(window)

        self.work(load, complete)

    def run_browse(self, selected, generation):
        self.status.set_text("Abrindo dicionário…")
        entry_id = self.browse_positions.get(selected)

        def load():
            window = self.registry.browse_window(selected, entry_id)
            if entry_id is not None and not window["hits"]:
                window = self.registry.browse_window(selected)
            return window

        def complete(window, error):
            if generation != self.generation:
                return
            if error:
                self.render_hits([])
                self.status.set_text(str(error))
                self.show_empty("Não foi possível abrir o dicionário", str(error))
            else:
                self.show_browse_window(window)

        self.work(load, complete)
        return GLib.SOURCE_REMOVE

    def run_search(self):
        self.timeout = 0
        query = self.search.get_text().strip()
        generation = self.generation
        selected = self.selected_dictionary()
        self.update_mode()
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        history_target = self.history_target
        self.render_hits([], auto_select=False)
        self.history_target = history_target
        self.reset_detail()
        self.detail.append(label("Carregando verbete…", "dim-label"))
        if not query:
            if selected:
                return self.run_browse(selected, generation)
            self.render_hits([])
            self.show_empty()
            self.status.set_text("Importe ou selecione um dicionário.")
            return GLib.SOURCE_REMOVE

        self.list_has_before = self.list_has_after = False
        self.status.set_text("Pesquisando…")
        dictionary = None if self.scope_all.get_active() else selected

        def find():
            return self.registry.search(query, mode="smart", limit=100,
                                        dictionary=dictionary)

        def complete(hits, error):
            if generation != self.generation:
                return
            if error:
                self.render_hits([])
                self.show_empty("Falha na pesquisa", str(error))
                self.status.set_text(str(error))
                return
            source = ("Todos os dicionários" if self.scope_all.get_active()
                      else self.scope_current.get_label())
            self.results_title.set_text(f"Resultados ({len(hits)}) · {source}")
            self.render_hits(hits)
            if hits and all(h.get("match") == "similar" for h in hits):
                self.status.set_text("Palavras semelhantes encontradas.")
            else:
                self.status.set_text(f"{len(hits)} resultado(s), máximo 100.")
            if not hits:
                self.show_empty("Nenhum resultado", "Tente outra grafia ou palavra.")

        self.work(find, complete)
        return GLib.SOURCE_REMOVE

    def stop_audio(self):
        if self.audio:
            self.audio.pause()
            self.audio = None
        if self.audio_path:
            self.audio_path.unlink(missing_ok=True)
            self.audio_path = None

    def reset_detail(self):
        self.detail_generation += 1
        self.stop_audio()
        self.active_media_area = None
        clear(self.detail)

    def select_result(self, _list, row):
        if row is None:
            return
        self.reset_detail()
        hit = row.hit
        self.remember_hit(hit)
        self.update_browse_navigation(hit)
        self.update_word_buttons()
        self.content_scroll.get_vadjustment().set_value(0)
        e = hit["entry"]
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, halign=Gtk.Align.START)
        head.append(label(e["lemma"], "title-1"))
        homograph = e.get("homograph")
        if isinstance(homograph, int):
            marker = label(str(homograph), "caption")
            marker.set_valign(Gtk.Align.START)
            marker.set_margin_top(2)
            head.append(marker)
        self.detail.append(head)

        manifest = next(
            (m for m in self.manifests if m["slug"] == hit["dictionary"]),
            None,
        )
        source_name, edition_title = dictionary_identity(manifest)
        if source_name and self.searching() and self.scope_all.get_active():
            source_label = label(edition_title or source_name, "caption")
            source_label.add_css_class("dim-label")
            source_label.set_selectable(False)
            if edition_title:
                source_label.set_tooltip_text(edition_title)
            self.detail.append(source_label)

        grammar = e.get("grammar", {})
        parts = []
        syllables = e.get("syllabification") or e.get("syllables") or e.get("silabacao")
        if isinstance(syllables, list) and all(isinstance(s, str) for s in syllables):
            syllables = "-".join(syllables)
        if isinstance(syllables, str) and syllables.strip():
            parts.append(syllables.strip())
        if isinstance(grammar, dict):
            parts += values(grammar.get("pos")) + values(grammar.get("notes"))
        parts += values(e.get("pronunciations")) + values(e.get("phonetics")) + values(e.get("regency_labels"))
        parts += values(e.get("regional_variety"))
        if parts:
            meta = label(" · ".join(parts), "dim-label")
            meta.add_css_class("verbum-grammar")
            self.detail.append(meta)
        self.detail.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        variants = values(e.get("variants"))
        if variants:
            self.detail.append(label("Variantes: " + ", ".join(variants)))
        media = e.get("media", [])
        if not isinstance(media, list):
            media = []
        self.active_media_area = None
        used = set()
        pronunciations = e.get("pronunciation_indices")
        if pronunciations is None:
            pronunciations = [i for i, ref in enumerate(media) if isinstance(ref, dict)
                              and ref.get("archive") in ("gb_hwd_pron", "us_hwd_pron")]
        def controls(indices, parent, *, compact=False):
            valid = [i for i in indices if isinstance(i, int) and 0 <= i < len(media)
                     and isinstance(media[i], dict)]
            if not valid:
                return
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4,
                               homogeneous=False, row_spacing=4, column_spacing=4, halign=Gtk.Align.START)
            area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            names = {"gb_hwd_pron":"Britânico", "us_hwd_pron":"Americano",
                     "exa_pron":"Ouvir exemplo", "sfx":"Ouvir som", "sound":"Ouvir áudio"}
            for index in valid:
                ref = media[index]
                if ref.get("type") != "audio":
                    continue
                archive = ref.get("archive")
                used.add(index)
                title = names.get(archive, "Ouvir áudio")
                control = Gtk.Button(tooltip_text=title)
                content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                content.append(Gtk.Image.new_from_icon_name("audio-volume-high-symbolic"))
                if not compact:
                    content.append(Gtk.Label(label=title))
                control.set_child(content)
                control.add_css_class("flat")
                control.update_property([Gtk.AccessibleProperty.LABEL], [title])
                control.connect("clicked", lambda _, i=index: self.load_media(hit, i, area=area))
                flow.insert(control, -1)
                if archive == "picture" and ref.get("fullsize"):
                    flow.insert(button("Imagem integral", lambda _, i=index: self.load_media(hit, i, True, area=area)), -1)
            if flow.get_first_child():
                parent.append(flow)
                parent.append(area)
        controls(pronunciations, self.detail)
        def render_examples(details, fallback):
            if not isinstance(details, list):
                details = [{"text":t, "audio_indices":[]} for t in values(fallback)]
            for example in details:
                if not isinstance(example, dict) or not example.get("text"):
                    continue
                line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                text = label(example["text"], "dim-label")
                text.add_css_class("verbum-example")
                text.set_margin_start(24)
                text.set_hexpand(True)
                line.append(text)
                audio = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                controls(example.get("audio_indices", []), audio, compact=True)
                if audio.get_first_child():
                    # Keep the button beside the example, and the player below it.
                    flow = audio.get_first_child()
                    audio.remove(flow)
                    line.append(flow)
                self.detail.append(line)
                if audio.get_first_child():
                    self.detail.append(audio)
        senses = e.get("senses", [])
        rendered = False
        if isinstance(senses, list):
            for n, sense in enumerate(senses, 1):
                if not isinstance(sense, dict):
                    continue
                definitions = values(sense.get("definitions"))
                examples = values(sense.get("examples"))
                heading = sense.get("heading")
                if heading:
                    self.detail.append(label(heading, "heading"))
                if definitions or examples or sense.get("example_details") or sense.get("notes") or sense.get("regency_labels"):
                    rendered = True
                    number = sense.get("index", n)
                    for construction in values(sense.get("regency_labels")):
                        self.detail.append(label(construction, "dim-label"))
                    for position, text in enumerate(definitions):
                        line = Gtk.Box(
                            orientation=Gtk.Orientation.HORIZONTAL,
                            spacing=10,
                            valign=Gtk.Align.START,
                        )
                        marker = label(str(number) if position == 0 else "", "heading")
                        marker.add_css_class("verbum-sense-number")
                        marker.set_width_chars(max(2, min(10, len(str(number)))))
                        line.set_margin_start(min(4, sense.get("depth", 0)) * 14)
                        marker.set_valign(Gtk.Align.START)
                        marker.set_xalign(1)
                        marker.set_selectable(False)
                        line.append(marker)
                        definition = label(text)
                        definition.set_hexpand(True)
                        line.append(definition)
                        self.detail.append(line)
                    render_examples(sense.get("example_details"), examples)
                    for note in values(sense.get("notes")):
                        self.detail.append(label(note, "dim-label"))
        if not rendered:
            for text in values(e.get("definition")) + values(e.get("definitions")):
                self.detail.append(label(text))
            render_examples(e.get("example_details"), e.get("examples"))
        elif e.get("unassigned_examples"):
            self.detail.append(label("Outros exemplos", "heading"))
            render_examples(e["unassigned_examples"], [])

        legacy_entries = e.get("legacy_entries")
        if isinstance(legacy_entries, list):
            legacy_entries = [
                text.strip() for text in legacy_entries
                if isinstance(text, str) and text.strip()
            ]
        else:
            legacy_entries = []
        if legacy_entries:
            self.detail.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            section = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL,
                spacing=8,
                valign=Gtk.Align.CENTER,
            )
            section.append(label("Outras entradas e locuções", "heading"))
            count = label(str(len(legacy_entries)), "caption")
            count.add_css_class("dim-label")
            section.append(count)
            self.detail.append(section)

            hint = label("Selecione um verbete para consultar.", "caption")
            hint.add_css_class("dim-label")
            hint.set_selectable(False)
            self.detail.append(hint)

            flow = Gtk.FlowBox(
                selection_mode=Gtk.SelectionMode.NONE,
                min_children_per_line=1,
                max_children_per_line=3,
                homogeneous=False,
                row_spacing=6,
                column_spacing=8,
                halign=Gtk.Align.FILL,
            )
            flow.set_hexpand(True)

            def open_related(_button, text):
                self.search.set_text(text)
                self.run_search_now()

            for text in legacy_entries:
                item = Gtk.Button()
                item.add_css_class("flat")
                item.set_halign(Gtk.Align.FILL)
                item.set_hexpand(True)
                item.set_tooltip_text("Consultar " + text)

                content = Gtk.Box(
                    orientation=Gtk.Orientation.HORIZONTAL,
                    spacing=6,
                )
                title = Gtk.Label(
                    label=text,
                    xalign=0,
                    ellipsize=Pango.EllipsizeMode.END,
                    hexpand=True,
                )
                content.append(title)
                content.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                item.set_child(content)
                item.connect("clicked", open_related, text)
                flow.insert(item, -1)

            self.detail.append(flow)

        etymology = e.get("etymology")
        if isinstance(etymology, str) and etymology.strip():
            self.detail.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            self.detail.append(label("Etimologia", "heading"))
            self.detail.append(label(etymology))

        for value in values(e.get("stressed_syllable")):
            self.detail.append(label("Sílaba tônica: " + value, "dim-label"))
        for note in values(e.get("notes")):
            self.detail.append(label(note, "dim-label"))

        pictures = [
            i for i, ref in enumerate(media)
            if isinstance(ref, dict) and ref.get("type") == "image"
        ]
        if pictures:
            self.detail.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            self.detail.append(label("Ilustrações", "heading"))
            gallery = Gtk.FlowBox(
                selection_mode=Gtk.SelectionMode.NONE,
                min_children_per_line=1,
                max_children_per_line=3,
                homogeneous=False,
                row_spacing=12,
                column_spacing=12,
                halign=Gtk.Align.START,
            )
            for index in pictures:
                used.add(index)
                ref = media[index]
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
                card.set_size_request(210, -1)
                image_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                image_area.append(label("Carregando imagem…", "dim-label"))
                card.append(image_area)
                if ref.get("fullsize"):
                    full = button(
                        "Ver imagem integral",
                        lambda _, i=index, area=image_area: self.load_media(
                            hit, i, True, area=area
                        ),
                    )
                    full.add_css_class("flat")
                    card.append(full)
                gallery.insert(card, -1)
                self.load_image_preview(hit, index, image_area)
            self.detail.append(gallery)

        remaining = [i for i, ref in enumerate(media) if i not in used and isinstance(ref, dict)]
        if remaining:
            self.detail.append(label("Outros recursos", "heading"))
            controls(remaining, self.detail)

    def load_image_preview(self, hit, index, area):
        """Load an embedded dictionary illustration without disturbing audio."""
        generation = self.detail_generation

        def complete(result, error):
            if generation != self.detail_generation:
                return
            clear(area)
            if error:
                area.append(label(str(error), "dim-label"))
                return
            data, mime = result
            try:
                if not mime.startswith("image/"):
                    raise ValueError("O recurso não é uma imagem.")
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
                picture = Gtk.Picture.new_for_paintable(texture)
                picture.set_can_shrink(True)
                picture.set_content_fit(Gtk.ContentFit.CONTAIN)
                picture.set_size_request(200, 180)
                area.append(picture)
            except Exception as exc:
                area.append(label(str(exc), "dim-label"))

        self.work(
            lambda: get_media(
                self.registry, hit["dictionary"], hit["entry_id"], index, False
            ),
            complete,
        )

    def load_media(self, hit, index, fullsize=False, *, area):
        generation = self.detail_generation
        self.media_generation = getattr(self, "media_generation", 0) + 1
        request = self.media_generation
        self.stop_audio()
        if self.active_media_area is not None and self.active_media_area is not area:
            clear(self.active_media_area)
        self.active_media_area = area
        clear(area)
        area.append(label("Carregando recurso…"))
        def complete(result, error):
            if generation != self.detail_generation or request != self.media_generation:
                return
            clear(area)
            if error:
                area.append(label(str(error)))
                return
            data, mime = result
            try:
                if mime.startswith("audio/"):
                    suffixes = {
                        "audio/mpeg": ".mp3",
                        "audio/ogg": ".ogg",
                        "audio/opus": ".opus",
                        "audio/flac": ".flac",
                        "audio/wav": ".wav",
                        "audio/x-wav": ".wav",
                    }
                    with tempfile.NamedTemporaryFile(
                        dir=self.temp.name,
                        suffix=suffixes.get(mime, ".audio"),
                        delete=False,
                    ) as out:
                        out.write(data)
                        self.audio_path = Path(out.name)
                    self.audio = Gtk.MediaFile.new_for_filename(str(self.audio_path))
                    controls = Gtk.MediaControls(media_stream=self.audio)
                    area.append(controls)
                    self.audio.connect("notify::error", self.audio_error)
                    self.audio.play()
                elif mime.startswith("image/"):
                    texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
                    picture = Gtk.Picture.new_for_paintable(texture)
                    picture.set_can_shrink(True)
                    picture.set_size_request(-1, 180)
                    area.append(picture)
            except Exception as exc:
                area.append(label(str(exc)))
        self.work(lambda: get_media(self.registry, hit["dictionary"], hit["entry_id"], index, fullsize), complete)

    def audio_error(self, stream, _):
        if stream is self.audio and stream.get_error():
            self.status.set_text(str(stream.get_error()))

    def show_preferences(self, *_):
        if self.preferences is None:
            self.preferences = Adw.PreferencesWindow(transient_for=self, modal=False,
                                                     title="Preferências", default_width=640, default_height=540,
                                                     hide_on_close=True)
        self.populate_preferences()
        self.preferences.present()

    def populate_preferences(self):
        if self.preferences is None:
            return
        old = getattr(self, "preferences_page", None)
        if old is not None:
            self.preferences.remove(old)
        page = Adw.PreferencesPage(title="Dicionários", icon_name="view-list-symbolic")
        self.preferences_page = page
        self.preferences.add(page)
        folders = Adw.PreferencesGroup(title="Pastas de dicionários",
            description="As pastas cadastradas definem a biblioteca ativa (VLF 2 ou VLF 3 TEI P5). Sem pastas, usa a biblioteca local anterior.")
        page.add(folders)
        busy = self.importing or getattr(self, "folder_busy", False)
        add = Adw.ActionRow(title="Adicionar pasta")
        control = button("Selecionar", lambda *_: self.choose_dictionary_folder())
        control.set_valign(Gtk.Align.CENTER)
        control.set_sensitive(not busy)
        add.add_suffix(control)
        folders.add(add)
        for item in self.registry.folders():
            path = item["path"]
            row = Adw.ActionRow(title=GLib.markup_escape_text(path),
                subtitle=str(item["registered"]) + " dicionário(s)" + ("" if item["available"] else " · Pasta indisponível"))
            refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Atualizar pasta", valign=Gtk.Align.CENTER, sensitive=not busy)
            refresh.connect("clicked", lambda _, p=path: self.scan_dictionary_folder(p))
            remove = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text="Desvincular pasta (sem apagar arquivos)", valign=Gtk.Align.CENTER, sensitive=not busy)
            remove.connect("clicked", lambda _, p=path: self.unlink_dictionary_folder(p))
            row.add_suffix(refresh)
            row.add_suffix(remove)
            folders.add(row)
        external = self.registry.external_ids()
        folder_mode = self.registry.folder_mode()
        installed = Adw.PreferencesGroup(title="Dicionários da biblioteca ativa")
        page.add(installed)
        import_row = Adw.ActionRow(title="Importar dicionário",
            subtitle="Importador VLF 2 disponível na biblioteca local" if folder_mode else "")
        import_control = button("Importar", lambda *_: (self.preferences.hide(), self.show_import_dialog()))
        import_control.set_valign(Gtk.Align.CENTER)
        import_control.set_sensitive(not busy and not folder_mode)
        import_row.add_suffix(import_control)
        installed.add(import_row)
        self.rebuild_buttons = []
        self.remove_buttons = []
        manifests = self.registry.list()
        active_paths = {item["id"]: item["path"] for item in self.registry.active_paths()}
        for m in manifests:
            is_external = m["id"] in external
            kind = " · Pasta externa" if is_external else ""
            if m.get("format_version") == 3:
                kind += " · VLF 3 experimental"
            row = Adw.ActionRow(title=GLib.markup_escape_text(m["title"]),
                                subtitle=GLib.markup_escape_text(m["language"] + " · " + m["origin"] + kind))
            row.set_tooltip_text(active_paths.get(m["id"], ""))
            if not is_external:
                control = button("Reconstruir", lambda _, item=m: self.rebuild_dictionary(item))
                control.set_valign(Gtk.Align.CENTER)
                control.set_sensitive(not busy)
                self.rebuild_buttons.append(control)
                row.add_suffix(control)
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remover dicionário",
                                valign=Gtk.Align.CENTER, sensitive=not busy)
            remove.add_css_class("flat")
            remove.connect("clicked", lambda _, item=m: self.confirm_remove(item))
            self.remove_buttons.append(remove)
            row.add_suffix(remove)
            installed.add(row)
        if not manifests:
            installed.add(Adw.ActionRow(title="Nenhum dicionário instalado"))
        group = Adw.PreferencesGroup(title="Dicionários disponíveis")
        page.add(group)
        for m in catalog_list(self.registry):
            if m["installed"]:
                continue
            d = m["distribution"]
            state = "Importável" if d.get("importer") in {fmt["id"] for fmt in IMPORT_FORMATS} else "Planejado"
            row = Adw.ActionRow(title=GLib.markup_escape_text(m["title"]), subtitle=f'{m["language"]} · {m["origin"]} · {m["function"]}')
            suffix = Gtk.Label(label=state, valign=Gtk.Align.CENTER)
            suffix.add_css_class("dim-label")
            row.add_suffix(suffix)
            group.add(row)

    def choose_dictionary_folder(self):
        if self.importing or getattr(self, "folder_busy", False):
            return
        self.choose_file("Selecionar pasta de dicionários VLF",
                         Gtk.FileChooserAction.SELECT_FOLDER, self.scan_dictionary_folder)

    def reset_library_navigation(self):
        self.generation += 1
        self.history = []
        self.history_position = -1
        self.history_target = None
        self.browse_positions.clear()
        self.browse_current_hit = None
        self.browse_current_index = None
        clear(self.results)
        self.show_empty()
        self.update_history_buttons()

    def scan_dictionary_folder(self, path):
        if self.importing or getattr(self, "folder_busy", False):
            return
        self.folder_busy = True
        self.populate_preferences()
        def complete(result, error):
            self.folder_busy = False
            self.reset_library_navigation()
            self.refresh_dictionaries()
            self.populate_preferences()
            if error:
                self.show_error_dialog("Não foi possível ler a pasta", error, transient=self.preferences or self)
                return
            message = f'{len(result["added"])} adicionado(s) · {len(result["already_registered"])} já cadastrado(s) · {len(result["conflicts"])} conflito(s) · {len(result["errors"])} erro(s)'
            self.toast_overlay.add_toast(Adw.Toast.new(message))
            details = [item["path"] + "\n" + item["error"] for item in result["errors"]]
            details.extend(item["path"] + "\nIdentidade duplicada na mesma pasta: " + ", ".join(item["registered_paths"])
                           for item in result["conflicts"])
            if details:
                self.show_error_dialog("Arquivos não vinculados", "\n\n".join(details), transient=self.preferences or self)
        self.work(lambda: self.registry.scan_folder(path), complete)

    def unlink_dictionary_folder(self, path):
        if self.importing or getattr(self, "folder_busy", False):
            return
        dialog = Adw.MessageDialog(transient_for=self.preferences or self, heading="Desvincular pasta?",
            body=path + "\n\nSomente os registros serão removidos. Os arquivos VLF permanecerão no disco. Se for a última pasta, a biblioteca local será reativada.")
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("remove", "Desvincular")
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice != "remove" or self.importing or getattr(self, "folder_busy", False):
                return
            try:
                self.registry.remove_folder(path)
            except Exception as exc:
                self.show_error_dialog("Não foi possível desvincular", exc, transient=self.preferences or self)
                return
            self.reset_library_navigation()
            self.refresh_dictionaries()
            self.populate_preferences()
        dialog.connect("response", response)
        dialog.present()

    def confirm_remove(self, m):
        if self.importing:
            return
        dialog = Adw.MessageDialog(transient_for=self.preferences or self, heading="Remover dicionário?",
            body=m["title"] + "\n\nA base será retirada da biblioteca. Os arquivos originais não serão alterados.")
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("remove", "Remover")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice != "remove" or self.importing:
                return
            try:
                self.registry.remove_dictionary(m["slug"])
            except Exception as exc:
                self.show_error_dialog(
                    "Não foi possível remover",
                    exc,
                    transient=self.preferences or self,
                )
                return
            self.browse_positions.pop(m["slug"], None)
            self.generation += 1
            clear(self.results)
            self.show_empty()
            self.refresh_dictionaries()
            self.populate_preferences()
            self.toast_overlay.add_toast(Adw.Toast.new("Dicionário removido"))
        dialog.connect("response", response)
        dialog.present()

    def show_import_dialog(self, *_, rebuild=None):
        if self.importing:
            return
        if self.registry.folder_mode():
            self.show_error_dialog("Biblioteca externa ativa", "O importador VLF 2 grava na biblioteca local. A importação nativa VLF 3 ainda está em desenvolvimento.")
            return
        if getattr(self, "import_dialog", None):
            self.import_dialog.present()
            return
        dialog = Adw.MessageDialog(transient_for=self, heading="Importar dicionário",
            body="Selecione o formato da fonte que deseja importar.")
        self.import_dialog = dialog
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.import_format = Gtk.DropDown.new_from_strings([fmt["title"] for fmt in IMPORT_FORMATS])
        group = Adw.PreferencesGroup()
        row = Adw.ActionRow(title="Formato")
        self.import_format.set_valign(Gtk.Align.CENTER)
        row.add_suffix(self.import_format)
        group.add(row)
        box.append(group)
        self.import_description = label(IMPORT_FORMATS[0]["description"], "dim-label")
        box.append(self.import_description)
        self.import_format.connect("notify::selected", lambda *_:
            self.import_description.set_text(IMPORT_FORMATS[self.import_format.get_selected()]["description"]))
        pending = [m["title"] for m in catalog_list(self.registry, method="import")
                   if m["distribution"].get("importer") not in {fmt["id"] for fmt in IMPORT_FORMATS}]
        if pending:
            box.append(label("Importadores em desenvolvimento: " + ", ".join(pending), "caption"))
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("next", "Continuar")
        dialog.set_default_response("next")
        dialog.set_close_response("cancel")
        def response(_, choice):
            fmt = IMPORT_FORMATS[self.import_format.get_selected()]
            self.import_dialog = None
            if choice == "next":
                self.choose_source(fmt, rebuild)
        dialog.connect("response", response)
        dialog.present()

    def rebuild_dictionary(self, m):
        if self.importing:
            return
        if self.preferences is not None:
            self.preferences.hide()
        fmt_id = m.get("source_format")
        if fmt_id == "idm-skn":
            fmt_id = "longman"
        fmt = next((v for v in IMPORT_FORMATS if v["id"] == fmt_id), None)
        if fmt is None:
            fmt = next((v for v in IMPORT_FORMATS if v["id"] == m.get("distribution", {}).get("importer")), None)
        if fmt is None:
            # Older JSON bases did not record the input format; choose it explicitly.
            self.show_import_dialog(rebuild=m["slug"])
            return
        path = m.get("source_path")
        if path and Path(path).exists():
            self.confirm_import(fmt, path, rebuild=m["slug"], metadata=m if fmt["manifest"] else None)
        else:
            self.choose_source(fmt, rebuild=m["slug"])

    def choose_source(self, fmt, rebuild=None):
        action = Gtk.FileChooserAction.SELECT_FOLDER if fmt["directory"] else Gtk.FileChooserAction.OPEN
        multiple = bool(fmt.get("multiple")) and not rebuild and not fmt["directory"]
        def selected(value):
            if multiple:
                self.confirm_import_batch(fmt, value)
            elif fmt["manifest"]:
                self.choose_manifest(fmt, value, rebuild)
            else:
                self.confirm_import(fmt, value, rebuild=rebuild)
        self.choose_file(
            "Selecione a fonte — " + fmt["title"],
            action,
            selected,
            multiple=multiple,
        )

    def choose_file(self, title, action, callback, *, multiple=False):
        chooser = Gtk.FileChooserNative(
            title=title,
            transient_for=self,
            action=action,
            accept_label="Selecionar",
            cancel_label="Cancelar",
        )
        chooser.set_select_multiple(bool(multiple))
        self.source_chooser = chooser

        def response(dialog, code):
            value = None
            if code == Gtk.ResponseType.ACCEPT:
                if multiple:
                    files = dialog.get_files()
                    paths = []
                    for index in range(files.get_n_items()):
                        item = files.get_item(index)
                        path = item.get_path() if item else None
                        if path:
                            paths.append(path)
                    if paths:
                        value = paths
                else:
                    file = dialog.get_file()
                    path = file.get_path() if file else None
                    if path:
                        value = path
            dialog.destroy()
            self.source_chooser = None
            if value:
                callback(value)

        chooser.connect("response", response)
        chooser.show()

    def choose_manifest(self, fmt, path, rebuild=None):
        self.choose_file("Selecione o manifesto TOML", Gtk.FileChooserAction.OPEN,
                         lambda manifest: self.confirm_import(fmt, path, manifest, rebuild=rebuild))

    def open_bgl(self, path):
        from .bgl import validate_source
        path = str(validate_source(path))
        fmt = next(f for f in IMPORT_FORMATS if f["id"] == "bgl")
        return self.confirm_import(fmt, path)

    def confirm_import_batch(self, fmt, paths):
        paths = [str(Path(path)) for path in paths if path]
        if not paths:
            return None
        if len(paths) == 1:
            return self.confirm_import(fmt, paths[0])

        preview = "\n".join("• " + Path(path).name for path in paths[:8])
        if len(paths) > 8:
            preview += f"\n• … e mais {len(paths) - 8}"

        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=f"Importar {len(paths)} arquivos?",
            body=(
                fmt["title"]
                + "\n\n"
                + preview
                + "\n\nCada arquivo será convertido para seu próprio VLF. "
                  "Uma falha não impedirá a tentativa dos demais."
            ),
        )
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("import", "Importar todos")
        dialog.set_default_response("import")
        dialog.set_close_response("cancel")

        def response(_, choice):
            if choice == "import":
                self.start_import_batch(fmt, paths)

        dialog.connect("response", response)
        dialog.present()
        return dialog

    def confirm_import(self, fmt, path, manifest=None, *, rebuild=None, metadata=None):
        heading = "Reconstruir dicionário?" if rebuild else "Confirmar importação"
        message = ("A base instalada será substituída após a validação da nova. Os arquivos originais permanecerão inalterados."
                   if rebuild else "Importar esta fonte para a biblioteca do Verbum? Os arquivos originais permanecerão inalterados.")
        dialog = Adw.MessageDialog(transient_for=self, heading=heading,
            body=fmt["title"] + "\n" + path + "\n\n" + message)
        dialog.add_response("cancel", "Cancelar")
        dialog.add_response("import", "Reconstruir" if rebuild else "Importar")
        if rebuild:
            dialog.add_response("source", "Escolher outra fonte")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice == "import":
                self.start_import(fmt, path, manifest, rebuild=rebuild, metadata=metadata)
            elif choice == "source":
                self.choose_source(fmt, rebuild=rebuild)
        dialog.connect("response", response)
        dialog.present()
        return dialog

    def cancel_import(self, *_):
        if self.importing and self.import_stage[0] != "publish":
            self.import_cancel.set()
            self.cancel_import_button.set_sensitive(False)
            self.import_status.set_text("Cancelando…")

    def render_import_progress(self):
        if not self.importing:
            self.import_timer = 0
            return GLib.SOURCE_REMOVE
        stage, count, total = self.import_stage
        if stage == "publish":
            self.cancel_import_button.set_sensitive(False)
        elif not self.import_cancel.is_set():
            self.cancel_import_button.set_sensitive(True)

        batch = getattr(self, "import_batch_current", None)
        prefix = ""
        if batch:
            index, amount, name = batch
            prefix = f"Arquivo {index} de {amount} — {name}\n"

        if self.import_cancel.is_set() and stage != "publish":
            self.import_status.set_text(prefix + "Cancelando…")
            return GLib.SOURCE_CONTINUE
        if stage == "index" and total:
            self.import_progress.set_fraction(min(1.0, count / total))
            self.import_status.set_text(
                prefix + f"{count:n} de {total:n} verbetes indexados"
            )
        else:
            self.import_progress.pulse()
            messages = {
                "prepare": "Lendo arquivos da fonte…",
                "index": f"{count:n} verbetes indexados",
                "verify": "Verificando a integridade da base…",
                "publish": "Registrando o dicionário…",
            }
            self.import_status.set_text(
                prefix + messages.get(stage, "Importando…")
            )
        return GLib.SOURCE_CONTINUE

    def start_import_batch(self, fmt, paths):
        if self.importing:
            return
        paths = [str(Path(path)) for path in paths]
        if not paths:
            return

        self.importing = True
        self.import_cancel = threading.Event()
        self.import_stage = ("prepare", 0, None)
        self.import_batch_current = None
        self.import_batch_current = (1, len(paths), Path(paths[0]).name)
        self.import_action.set_enabled(False)
        self.cancel_import_button.set_sensitive(True)
        for control in (
            getattr(self, "rebuild_buttons", [])
            + getattr(self, "remove_buttons", [])
        ):
            control.set_sensitive(False)

        self.import_title.set_text(
            f"Importando {len(paths)} arquivos — {fmt['title']}"
        )
        self.import_progress.set_fraction(0)
        self.import_panel.set_visible(True)
        self.import_timer = GLib.timeout_add(120, self.render_import_progress)

        def report(stage, count, total):
            self.import_stage = (stage, count, total)

        def run():
            imported = []
            skipped = []
            failed = []

            for index, path in enumerate(paths, 1):
                if self.import_cancel.is_set():
                    raise ImportCancelled("Importação cancelada")

                self.import_batch_current = (
                    index,
                    len(paths),
                    Path(path).name,
                )
                self.import_stage = ("prepare", 0, None)

                try:
                    result = import_dictionary(
                        self.registry,
                        None,
                        path,
                        fmt["id"],
                        progress=report,
                        cancel=self.import_cancel,
                    )
                except ImportCancelled:
                    raise
                except DictionaryAlreadyInstalled as exc:
                    skipped.append((path, str(exc)))
                except Exception as exc:
                    failed.append((path, str(exc)))
                else:
                    imported.append((path, result))

            return {
                "imported": imported,
                "skipped": skipped,
                "failed": failed,
                "total": len(paths),
            }

        def complete(result, error):
            self.importing = False
            self.import_batch_current = None
            if self.import_timer:
                GLib.source_remove(self.import_timer)
                self.import_timer = 0
            self.import_panel.set_visible(False)
            self.import_action.set_enabled(not self.registry.folder_mode())
            for control in (
                getattr(self, "rebuild_buttons", [])
                + getattr(self, "remove_buttons", [])
            ):
                control.set_sensitive(True)

            self.refresh_dictionaries()
            self.populate_preferences()

            if isinstance(error, ImportCancelled):
                self.toast_overlay.add_toast(
                    Adw.Toast.new("Importação em lote cancelada")
                )
                return
            if error:
                self.show_error_dialog(
                    "Não foi possível concluir a importação em lote",
                    error,
                )
                return

            imported = result["imported"]
            skipped = result["skipped"]
            failed = result["failed"]
            summary = f"{len(imported)} importado(s)"
            if skipped:
                summary += f" · {len(skipped)} já instalado(s)"
            if failed:
                summary += f" · {len(failed)} falha(s)"
            self.toast_overlay.add_toast(Adw.Toast.new(summary))

            if failed:
                details = "\n\n".join(
                    Path(path).name + "\n" + message
                    for path, message in failed
                )
                self.show_error_dialog(
                    f"{len(failed)} arquivo(s) não foram importados",
                    details,
                )

        self.work(run, complete)

    def start_import(self, fmt, path, manifest=None, *, rebuild=None, metadata=None):
        if self.importing:
            return
        self.importing = True
        self.import_cancel = threading.Event()
        self.import_stage = ("prepare", 0, None)
        self.import_action.set_enabled(False)
        self.cancel_import_button.set_sensitive(True)
        for control in getattr(self, "rebuild_buttons", []) + getattr(self, "remove_buttons", []):
            control.set_sensitive(False)
        self.import_title.set_text(("Reconstruindo " if rebuild else "Importando ") + fmt["title"])
        self.import_progress.set_fraction(0)
        self.import_status.set_text("Lendo arquivos da fonte…")
        self.import_panel.set_visible(True)
        self.import_timer = GLib.timeout_add(120, self.render_import_progress)
        def complete(result, error):
            self.importing = False
            if self.import_timer:
                GLib.source_remove(self.import_timer)
                self.import_timer = 0
            self.import_panel.set_visible(False)
            self.import_action.set_enabled(not self.registry.folder_mode())
            for control in getattr(self, "rebuild_buttons", []) + getattr(self, "remove_buttons", []):
                control.set_sensitive(True)
            if isinstance(error, ImportCancelled):
                self.toast_overlay.add_toast(Adw.Toast.new("Importação cancelada"))
            elif isinstance(error, DictionaryAlreadyInstalled):
                self.refresh_dictionaries()
                self.toast_overlay.add_toast(Adw.Toast.new("Dicionário já instalado"))
                self.populate_preferences()
            elif error:
                self.show_error_dialog("Não foi possível importar", error)
            else:
                if rebuild:
                    self.browse_positions.pop(result["slug"], None)
                self.refresh_dictionaries()
                self.populate_preferences()
                message = f'Dicionário {"reconstruído" if rebuild else "importado"}: {result["entries"]:n} verbetes'
                missing = result.get("missing_resources", 0)
                if missing:
                    message += f" · {missing:n} recurso(s) ausente(s) na fonte"
                corrupt = result.get("corrupt_resources", 0)
                if corrupt:
                    message += f" · {corrupt:n} recurso(s) irrecuperável(is)"
                    if result.get("corrupt_log"):
                        message += " · log salvo"
                self.toast_overlay.add_toast(Adw.Toast.new(message))
                if result.get("corrupt_log"):
                    self.toast_overlay.add_toast(
                        Adw.Toast.new("Log: " + Path(result["corrupt_log"]).name)
                    )
                elif result.get("corrupt_log_error"):
                    self.show_error_dialog(
                        "Não foi possível gravar o log de mídia",
                        result["corrupt_log_error"],
                    )
        def report(stage, count, total):
            # Immutable snapshot; the GTK main thread alone updates widgets.
            self.import_stage = (stage, count, total)
        def run():
            selected_metadata = metadata
            if manifest:
                with Path(manifest).open("rb") as stream:
                    selected_metadata = tomllib.load(stream)
            return import_dictionary(self.registry, selected_metadata, path, fmt["id"],
                                     progress=report, cancel=self.import_cancel, rebuild=rebuild)
        self.work(run, complete)

    def on_close(self, *_):
        if self.importing:
            self.import_panel.set_visible(True)
            self.import_status.set_text("Cancele a importação ou aguarde a conclusão.")
            return True
        self.closed = True
        if self.preferences is not None:
            self.preferences.destroy()
            self.preferences = None
        if self.timeout:
            GLib.source_remove(self.timeout)
        self.stop_audio()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.temp.cleanup()
        return False

class Application(Adw.Application):
    def __init__(self, root=None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE | Gio.ApplicationFlags.HANDLES_OPEN)
        self.registry = Registry(root)

    def new_window(self):
        window = Window(self, self.registry)
        window.present()
        return window

    def do_activate(self):
        window = self.get_active_window()
        if isinstance(window, Window):
            window.present()
        else:
            self.new_window()

    def do_open(self, files, n_files, hint):
        # Separate confirmation for every local file; never import on activation.
        for file in files:
            window = self.new_window()
            try:
                path = file.get_path()
                if path is None:
                    raise ValueError("Selecione um arquivo BGL local.")
                window.open_bgl(path)
            except (ValueError, OSError) as exc:
                window.show_error_dialog("Não foi possível abrir o dicionário", exc)

def main(root=None, files=None):
    return Application(root).run(["verbum", "--", *(files or [])])

if __name__ == "__main__":
    raise SystemExit(main())
