"""Native GTK4/libadwaita frontend for Verbum."""
import concurrent.futures
import gettext
import threading
import tempfile
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .client import reader
from .remote import RemoteClient
from .indexes import tab as lexical_index
from .result_labels import result_labels
from .taxonomy import (
    CATEGORIES, CATEGORY_NAMES, category_for, language_tag, alphabetical_key,
    display_name_override,
)

APP_ID = "io.github.mwprado.Verbum"
tr = gettext.translation("verbum", localedir="/usr/share/locale", fallback=True).gettext

CATEGORY_ICONS = {
    "general": "x-office-address-book-symbolic",
    "synonyms": "object-flip-horizontal-symbolic",
    "regency": "insert-link-symbolic",
    "orthographic": "tools-check-spelling-symbolic",
    "phonetic": "audio-volume-high-symbolic",
    "etymological": "document-open-recent-symbolic",
    "bilingual": "preferences-desktop-locale-symbolic",
    "phraseological": "format-justify-left-symbolic",
    "terminological": "applications-engineering-symbolic",
    "ideological": "view-list-tree-symbolic",
    "onomastic": "avatar-default-symbolic",
    "other": "text-x-generic-symbolic",
}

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
        self.connecting = False
        self.manifests = []

        # The # + A..Z strip must behave like narrow physical-dictionary tabs,
        # not like 27 full GNOME buttons.  Scope the override to this class.
        self.index_css = Gtk.CssProvider()
        self.index_css.load_from_data(
            b"""
            .alphabet-index {
                min-width: 0;
                min-height: 24px;
                padding: 4px 3px;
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
            .dictionary-icon-bilingual { color: @green_3; }
            .dictionary-icon-etymological { color: @purple_3; }
            .dictionary-icon-phraseological { color: @blue_3; }
            .dictionary-icon-terminological { color: @green_4; }
            .dictionary-icon-ideological { color: @orange_4; }
            .dictionary-icon-onomastic { color: @purple_4; }
            .dictionary-icon-orthographic { color: @purple_3; }
            .dictionary-icon-regency { color: @brown_3; }
            .dictionary-icon-synonyms { color: @yellow_4; }
            .dictionary-icon-phonetic { color: @blue_4; }
            """
        )
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self.index_css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.media_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.library_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.search_cancel = threading.Event()
        self.search_future = None
        self.generation = 0
        self.detail_generation = 0
        self.timeout = 0
        self.closed = False
        self.audio = None
        self.audio_path = None
        self.temp = tempfile.TemporaryDirectory(prefix="verbum-audio-")
        self.connect("close-request", self.on_close)
        # Nautilus-inspired navigation: one sidebar and a content header.
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(outer)
        self.set_content(self.toast_overlay)
        self.preferences = None
        self.rebuild_cancel = None
        self.rebuild_dialog = None
        self.maintenance_text = ""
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
        self.pane = Adw.OverlaySplitView(vexpand=True, hexpand=True, min_sidebar_width=240, max_sidebar_width=340, sidebar_width_fraction=0.25)
        outer.append(self.pane)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar = left
        left.add_css_class("sidebar")
        self.pane.set_sidebar(left)
        sidebar_title = label(tr("Dicionários"), "heading")
        sidebar_title.set_margin_start(12)
        sidebar_title.set_margin_top(10)
        sidebar_title.set_selectable(False)
        left.append(sidebar_title)
        self.connection_label = Gtk.Label(xalign=0, margin_start=12, margin_end=12,
                                          ellipsize=Pango.EllipsizeMode.END)
        self.connection_label.add_css_class("dim-label")
        self.connection_label.add_css_class("caption")
        left.append(self.connection_label)
        self.update_connection_label()
        self.dictionary = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.dictionary.add_css_class("navigation-sidebar")
        self.dictionary.set_header_func(self.dictionary_section_header)
        self.dictionary.connect("row-selected", self.on_dictionary_selected)
        sc = scroll(self.dictionary)
        sc.set_vexpand(True)
        left.append(sc)
        self.status = label(tr("Consulte os dicionários locais."), "dim-label")
        self.status.set_selectable(False)
        self.status.set_margin_start(12)
        self.status.set_margin_end(12)
        self.status.set_margin_top(8)
        self.status.set_margin_bottom(12)
        left.append(self.status)
        self.maintenance_bar, self.maintenance_label, self.maintenance_cancel = self.make_maintenance_bar()
        self.maintenance_bar.set_margin_start(12)
        self.maintenance_bar.set_margin_end(12)
        self.maintenance_bar.set_margin_bottom(12)
        self.maintenance_bar.set_visible(False)
        outer.append(self.maintenance_bar)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.pane.set_content(right)
        header = Adw.HeaderBar()
        self.header = header
        self.back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=tr("Voltar no histórico (Alt+←)"), sensitive=False)
        self.forward = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=tr("Avançar no histórico (Alt+→)"), sensitive=False)
        self.back.connect("clicked", lambda *_: self.navigate_history(-1))
        self.forward.connect("clicked", lambda *_: self.navigate_history(1))
        header.pack_start(self.back)
        header.pack_start(self.forward)
        self.search = Gtk.SearchEntry(placeholder_text=tr("Buscar verbetes"),
                                      hexpand=True, width_chars=12)
        self.search.set_max_width_chars(32)
        header.set_title_widget(self.search)
        menu = Gio.Menu()
        def add_action(name, callback):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            return action
        add_action("preferences", self.show_preferences)
        add_action("new-window", lambda *_: self.get_application().new_window(self.registry))
        add_action("connection", self.show_connection)
        add_action("about", self.show_about)
        add_action("fullscreen", lambda *_: self.unfullscreen() if self.is_fullscreen() else self.fullscreen())
        self.copy_entry_action = add_action("copy-entry", self.copy_entry)
        self.copy_entry_action.set_enabled(False)
        add_action("zoom-in", lambda *_: self.change_zoom(10))
        add_action("zoom-out", lambda *_: self.change_zoom(-10))
        add_action("zoom-reset", lambda *_: self.change_zoom(0, reset=True))
        self.serif = False
        self.zoom = 100
        self.font_class = "verbum-reading-" + str(id(self))
        self.reading_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.reading_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        serif_action = Gio.SimpleAction.new_stateful("serif", None, GLib.Variant.new_boolean(False))
        def toggle_serif(action, _parameter):
            self.serif = not self.serif
            action.set_state(GLib.Variant.new_boolean(self.serif))
            self.update_reading_style()
        serif_action.connect("activate", toggle_serif)
        self.add_action(serif_action)
        self.toggle_dictionaries = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text=tr("Mostrar dicionários"), active=True)
        self.pane.bind_property("show-sidebar", self.toggle_dictionaries, "active", 3)
        header.pack_start(self.toggle_dictionaries)
        self.toggle_words = Gtk.ToggleButton(icon_name="view-list-symbolic", tooltip_text=tr("Mostrar verbetes"), active=True)
        header.pack_start(self.toggle_words)
        for items in [
            [(tr("Nova janela"), "win.new-window")],
            [(tr("Copiar verbete"), "win.copy-entry")],
            [(tr("Aumentar texto"), "win.zoom-in"), (tr("Diminuir texto"), "win.zoom-out"), (tr("Restaurar zoom"), "win.zoom-reset"), (tr("Fonte com serifa"), "win.serif")],
            [(tr("Tela cheia"), "win.fullscreen")],
            [(tr("Conexão…"), "win.connection"), (tr("Preferências"), "win.preferences"), (tr("Sobre o Verbum"), "win.about")],
        ]:
            section = Gio.Menu()
            for title, action in items:
                section.append(title, action)
            menu.append_section(None, section)
        self.menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                          tooltip_text=tr("Menu principal"))
        header.pack_end(self.menu_button)
        outer.prepend(header)
        # Search is always in the native header bar.  Only the scope row
        # occupies a second line when a query is active.
        self.search_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                                  margin_start=12, margin_end=12, margin_top=6, margin_bottom=6,
                                  halign=Gtk.Align.END, visible=False)
        self.scope = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.scope.add_css_class("linked")
        self.scope_current = Gtk.ToggleButton(label=tr("Dicionário atual"), active=True)
        self.scope_all = Gtk.ToggleButton(label=tr("Todos os dicionários"))
        self.scope_all.set_group(self.scope_current)
        for control in (self.scope_current, self.scope_all):
            self.scope.append(control)
            control.connect("toggled", self.on_scope_changed)
        self.search_bar.append(self.scope)
        right.append(self.search_bar)

        self.reader_pane = Adw.OverlaySplitView(vexpand=True, hexpand=True,
            min_sidebar_width=260, max_sidebar_width=340, sidebar_width_fraction=0.32)
        right.append(self.reader_pane)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.reader_pane.set_sidebar(words)
        self.reader_pane.bind_property("show-sidebar", self.toggle_words, "active", 3)
        self.dictionary.connect("row-activated", lambda *_: self.close_overlay(self.pane))
        self.results_title = label(tr("Verbetes"), "heading")
        self.results_title.set_selectable(False)
        self.results_title.set_margin_start(8)
        self.results_title.set_margin_top(8)
        words.append(self.results_title)
        self.results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.results.add_css_class("navigation-sidebar")
        self.results.connect("row-selected", self.on_result_selected)
        self.results.connect("row-activated", lambda *_: self.close_overlay(self.reader_pane))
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
        for keys in ("#ABCDEFGH", "IJKLMNOPQ", "RSTUVWXYZ"):
            alphabet = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0,
                               homogeneous=True, hexpand=True)
            for key in keys:
                jump = Gtk.Button(label=key)
                jump.add_css_class("flat")
                jump.add_css_class("alphabet-index")
                jump.set_tooltip_text(tr("Números e símbolos") if key == "#" else
                                      tr("Primeiro verbete com ") + key)
                jump.connect("clicked", lambda _button, value=key: self.jump_browse(value))
                self.alphabet_buttons[key] = jump
                alphabet.append(jump)
            self.browse_controls.append(alphabet)
        index_edges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6,
                              halign=Gtk.Align.CENTER)
        self.index_first = Gtk.Button(label=tr("Início"), tooltip_text=tr("Primeiro verbete da letra atual"))
        self.index_last = Gtk.Button(label=tr("Fim"), tooltip_text=tr("Último verbete da letra atual"))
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
        self.reader_pane.set_content(reader)
        self.detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                              margin_start=24, margin_end=24, margin_top=24, margin_bottom=24)
        self.detail.add_css_class(self.font_class)
        self.update_reading_style()
        clamp = Adw.Clamp(maximum_size=900, tightening_threshold=580)
        clamp.set_child(self.detail)
        self.content_scroll = scroll(clamp)
        self.content_scroll.set_vexpand(True)
        reader.append(self.content_scroll)
        reader.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        navigation = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8,
                             margin_start=12, margin_end=12, margin_top=8, margin_bottom=8)
        self.word_previous = Gtk.Button(label=tr("‹ Verbete anterior"), tooltip_text=tr("Verbete anterior (Ctrl+PgUp)"), sensitive=False)
        self.word_next = Gtk.Button(label=tr("Próximo verbete ›"), tooltip_text=tr("Próximo verbete (Ctrl+PgDn)"), sensitive=False)
        self.word_previous.connect("clicked", lambda *_: self.navigate_word(-1))
        self.word_next.connect("clicked", lambda *_: self.navigate_word(1))
        navigation.append(self.word_previous)
        navigation.append(Gtk.Box(hexpand=True))
        navigation.append(self.word_next)
        reader.append(navigation)
        # Native breakpoints collapse the secondary panes without a hard
        # minimum width for the three-column desktop layout.
        self.breakpoints = []
        for width, split in ((980, self.pane), (740, self.reader_pane)):
            breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {width}sp"))
            breakpoint.add_setter(split, "collapsed", True)
            self.add_breakpoint(breakpoint)
            self.breakpoints.append(breakpoint)
        self.toggle_dictionaries.connect("toggled", lambda button: self.exclusive_overlay(button, self.pane, self.reader_pane))
        self.toggle_words.connect("toggled", lambda button: self.exclusive_overlay(button, self.reader_pane, self.pane))
        shortcuts = Gtk.ShortcutController()
        shortcuts.set_scope(Gtk.ShortcutScope.MANAGED)
        def shortcut(trigger, callback):
            def invoke(*_args):
                callback()
                return True
            shortcuts.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(trigger), Gtk.CallbackAction.new(invoke)))
        shortcut("<Control>f", self.focus_search)
        shortcut("<Alt>Left", lambda: self.navigate_history(-1))
        shortcut("<Alt>Right", lambda: self.navigate_history(1))
        shortcut("<Control>Page_Up", lambda: self.navigate_word(-1))
        shortcut("<Control>Page_Down", lambda: self.navigate_word(1))
        shortcut("Escape", self.clear_search)
        for trigger in ("<Control>plus", "<Control>equal", "<Control>KP_Add"):
            shortcut(trigger, lambda: self.change_zoom(10))
        for trigger in ("<Control>minus", "<Control>KP_Subtract"):
            shortcut(trigger, lambda: self.change_zoom(-10))
        shortcut("<Control>0", lambda: self.change_zoom(0, reset=True))
        self.add_controller(shortcuts)
        self.get_application().set_accels_for_action("win.copy-entry", ["<Control><Shift>c"])
        self.search.connect("changed", self.schedule_search)
        self.search.connect("activate", lambda *_: self.run_search_now())
        self.show_empty()
        self.refresh_dictionaries()

    @staticmethod
    def close_overlay(split):
        if split.get_collapsed():
            split.set_show_sidebar(False)

    def exclusive_overlay(self, button, split, other):
        if button.get_active() and split.get_collapsed():
            self.close_overlay(other)

    def clear_search(self):
        if self.search.get_text():
            self.search.set_text("")
            self.run_search_now()
        self.close_overlay(self.reader_pane)
        self.close_overlay(self.pane)

    def update_reading_style(self):
        family = "serif" if self.serif else "sans-serif"
        self.reading_css.load_from_data(f".{self.font_class} {{ font-size: {self.zoom}%; font-family: {family}; }}".encode())

    def change_zoom(self, delta, *, reset=False):
        self.zoom = 100 if reset else max(80, min(200, self.zoom + delta))
        self.update_reading_style()
        self.toast_overlay.add_toast(Adw.Toast.new(tr("Zoom: {zoom}%").format(zoom=self.zoom)))

    def focus_search(self, *_):
        self.close_overlay(self.pane)
        self.search.grab_focus()
        return True

    def show_empty(self, title=None, description=None):
        title = title or tr("Buscar verbetes")
        description = description or (tr("Selecione um dicionário do servidor ou altere a conexão.")
                                       if isinstance(self.registry, RemoteClient) else
                                       tr("Digite uma palavra ou cadastre uma pasta de dicionários VLF."))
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
        heading = Gtk.Label(label=tr(CATEGORY_NAMES[row.category]), xalign=0,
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

    def update_connection_label(self):
        remote = isinstance(self.registry, RemoteClient)
        text = self.registry.url if remote else tr("Biblioteca local")
        self.connection_label.set_text(text)
        self.connection_label.set_tooltip_text(text)
        self.set_title("Verbum — " + text if remote else "Verbum")

    def refresh_dictionaries(self):
        old_dictionary = self.selected_dictionary()
        backend = self.registry
        def complete(manifests, error):
            if self.registry is not backend:
                return
            if error:
                self.status.set_text(str(error))
                self.show_empty(tr("Biblioteca indisponível"), tr("Abra Conexão no menu para selecionar o servidor."))
                return
            self.manifests = manifests
            self.populate_sidebar(old_dictionary)
            if self.preferences is not None and isinstance(backend, RemoteClient):
                self.populate_preferences()
        if isinstance(backend, RemoteClient):
            self.status.set_text(tr("Carregando catálogo remoto…"))
            self.work(backend.connect, complete, pool=self.library_pool)
        else:
            try:
                complete(backend.list(), None)
            except (OSError, ValueError) as exc:
                complete(None, exc)

    def show_connection(self, *_):
        if self.connecting or getattr(self, "folder_busy", False) or self.rebuild_dialog is not None:
            return
        remote = isinstance(self.registry, RemoteClient)
        dialog = Adw.MessageDialog(transient_for=self, heading=tr("Conexão lexical"),
                                    body=tr("Servidor HTTPS ou túnel SSH local. A consulta remota é somente leitura."))
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        url = Gtk.Entry(placeholder_text="https://nas.local/verbum", text=self.registry.url if remote else "")
        token = Gtk.PasswordEntry(placeholder_text=tr("Token Bearer do servidor"), show_peek_icon=True)
        fields.append(label(tr("URL do servidor")))
        fields.append(url)
        fields.append(label(tr("Token")))
        fields.append(token)
        dialog.set_extra_child(fields)
        dialog.add_response("cancel", tr("Cancelar"))
        dialog.add_response("local", tr("Biblioteca local"))
        dialog.add_response("remote", tr("Conectar"))
        dialog.set_response_appearance("remote", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice == "cancel" or self.closed:
                return
            if choice == "remote":
                try:
                    backend = RemoteClient(url.get_text(), token.get_text().strip())
                except ValueError as exc:
                    self.show_error_dialog(tr("Conexão inválida"), exc)
                    return
            else:
                try:
                    backend = reader(self.get_application().local_root)
                except (OSError, ValueError) as exc:
                    self.show_error_dialog(tr("Biblioteca local indisponível"), exc)
                    return
            token.set_text("")
            self.switch_connection(backend)
        dialog.connect("response", response)
        dialog.present()

    def switch_connection(self, backend):
        if self.connecting or getattr(self, "folder_busy", False):
            return
        self.connecting = True
        self.lookup_action("connection").set_enabled(False)
        self.lookup_action("preferences").set_enabled(False)
        if self.preferences is not None:
            self.preferences.hide()
        self.status.set_text(tr("Conectando…"))
        def complete(manifests, error):
            self.connecting = False
            self.lookup_action("connection").set_enabled(True)
            self.lookup_action("preferences").set_enabled(True)
            if error:
                self.status.set_text(str(error))
                self.show_error_dialog(tr("Não foi possível conectar"), error)
                return
            self.reset_library_navigation()
            self.registry = backend
            self.manifests = manifests
            self.update_connection_label()
            self.populate_sidebar()
            if self.preferences is not None:
                self.populate_preferences()
        self.work(backend.connect if isinstance(backend, RemoteClient) else backend.list,
                  complete, pool=self.library_pool)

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
                icon_name = CATEGORY_ICONS.get(row.category, CATEGORY_ICONS["other"])
                icon = Gtk.Image.new_from_icon_name(icon_name)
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
            self.scope_current.set_label(name or tr("Dicionário atual"))
            self.scope_current.set_sensitive(bool(selected))
            if not selected:
                self.scope_all.set_active(True)
        finally:
            self.updating_scope = False
        global_search = searching and self.scope_all.get_active()
        self.scope.set_visible(searching)
        self.search_bar.set_visible(searching)
        self.browse_controls.set_visible(bool(selected) and not searching)
        source = tr("Todos os dicionários") if global_search else name
        title = tr("Resultados") if searching else tr("Verbetes")
        self.results_title.set_text(title + (" · " + source if source else ""))
        self.results_title.set_tooltip_text(None if global_search else edition or None)
        self.search.set_placeholder_text(tr("Buscar verbetes"))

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
        self.cancel_search()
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
        self.toast_overlay.add_toast(Adw.Toast.new(tr("Erro copiado para a área de transferência")))

    def show_error_dialog(self, heading, message, *, transient=None):
        """Show a compact error dialog with expandable technical details."""
        message = str(message)
        dialog = Adw.MessageDialog(
            transient_for=transient or self,
            heading=heading,
            body=tr("A operação não pôde ser concluída."),
        )

        expander = Gtk.Expander(label=tr("Mais informações"))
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

        copy = Gtk.Button(label=tr("Copiar erro"))
        copy.set_halign(Gtk.Align.END)
        copy.connect("clicked", lambda *_: self.copy_error(message))
        box.append(copy)

        expander.set_child(box)
        dialog.set_extra_child(expander)
        dialog.add_response("close", tr("Fechar"))
        dialog.set_close_response("close")
        dialog.present()
        return dialog

    def work(self, fn, done, *, pool=None):
        future = (pool or self.pool).submit(fn)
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
        return future

    def cancel_search(self):
        self.search_cancel.set()
        if self.search_future is not None:
            self.search_future.cancel()
        self.search_cancel = threading.Event()
        self.search_future = None

    def schedule_search(self, *_):
        self.history_target = None
        self.update_mode()
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        self.generation += 1
        self.cancel_search()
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
            self.status.set_text(tr("Navegando pelo dicionário."))
        else:
            self.browse_current_hit = self.browse_current_index = None
            self.show_empty(tr("Dicionário vazio"), tr("Nenhum verbete disponível."))
            self.update_browse_navigation(None)

    def jump_browse(self, letter, edge="first"):
        selected = self.selected_dictionary()
        if not selected or self.searching():
            return
        backend = self.registry
        self.run_browse_request(selected, lambda: backend.browse_entry(
            selected, letter=letter, edge=edge), tr("Nenhum verbete neste índice."))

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
        backend = self.registry
        self.run_browse_request(selected, lambda: backend.browse_entry(
            selected, current["entry_id"], direction=direction), tr("Limite do dicionário."))

    def run_browse_request(self, selected, anchor, empty_message):
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0
        generation = self.generation = self.generation + 1
        self.cancel_search()
        self.word_previous.set_sensitive(False)
        self.word_next.set_sensitive(False)
        self.status.set_text(tr("Abrindo dicionário…"))

        backend = self.registry
        def load():
            hit = anchor()
            return backend.browse_window(selected, hit["entry_id"]) if hit else None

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

        self.search_future = self.work(load, complete)

    def run_browse(self, selected, generation):
        self.status.set_text(tr("Abrindo dicionário…"))
        entry_id = self.browse_positions.get(selected)

        backend = self.registry
        def load():
            window = backend.browse_window(selected, entry_id)
            if entry_id is not None and not window["hits"]:
                window = backend.browse_window(selected)
            return window

        def complete(window, error):
            if generation != self.generation:
                return
            if error:
                self.render_hits([])
                self.status.set_text(str(error))
                self.show_empty(tr("Não foi possível abrir o dicionário"), str(error))
            else:
                self.show_browse_window(window)

        self.search_future = self.work(load, complete)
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
        self.detail.append(label(tr("Carregando verbete…"), "dim-label"))
        if not query:
            if selected:
                return self.run_browse(selected, generation)
            self.render_hits([])
            self.show_empty()
            self.status.set_text(tr("Cadastre uma pasta VLF ou selecione um dicionário."))
            return GLib.SOURCE_REMOVE

        self.list_has_before = self.list_has_after = False
        self.status.set_text(tr("Buscando…"))
        dictionary = None if self.scope_all.get_active() else selected
        if dictionary is None and not self.scope_all.get_active():
            self.show_empty(tr("Selecione um dicionário"), tr("Escolha uma fonte ou Todos os dicionários."))
            return GLib.SOURCE_REMOVE

        cancel = self.search_cancel
        backend = self.registry
        def find():
            return backend.search(query, mode="smart", limit=100,
                                        dictionary=dictionary, cancel=cancel)

        def complete(hits, error):
            if generation != self.generation:
                return
            if error:
                self.render_hits([])
                self.show_empty(tr("Falha na pesquisa"), str(error))
                self.status.set_text(str(error))
                return
            source = (tr("Todos os dicionários") if self.scope_all.get_active()
                      else self.scope_current.get_label())
            self.results_title.set_text(f"Resultados ({len(hits)}) · {source}")
            self.render_hits(hits)
            if hits and all(h.get("match") == "similar" for h in hits):
                self.status.set_text(tr("Palavras semelhantes encontradas."))
            else:
                self.status.set_text(f"{len(hits)} resultado(s), máximo 100.")
            if not hits:
                self.show_empty(tr("Nenhum resultado"), tr("Tente outra grafia ou palavra."))

        self.search_future = self.work(find, complete)
        return GLib.SOURCE_REMOVE

    def stop_audio(self):
        if self.audio:
            self.audio.pause()
            self.audio.clear()
            self.audio = None
        if self.audio_path:
            self.audio_path.unlink(missing_ok=True)
            self.audio_path = None

    def reset_detail(self):
        self.detail_generation += 1
        self.current_entry = None
        self.copy_entry_action.set_enabled(False)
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
        self.current_entry = hit
        self.copy_entry_action.set_enabled(True)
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
            self.detail.append(label(tr("Variantes: ") + ", ".join(variants)))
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
            names = {"gb_hwd_pron":tr("Britânico"), "us_hwd_pron":tr("Americano"),
                     "exa_pron":tr("Ouvir exemplo"), "sfx":tr("Ouvir som"), "sound":tr("Ouvir áudio")}
            for index in valid:
                ref = media[index]
                if ref.get("type") != "audio":
                    continue
                archive = ref.get("archive")
                used.add(index)
                title = names.get(archive, tr("Ouvir áudio"))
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
                    flow.insert(button(tr("Imagem integral"), lambda _, i=index: self.load_media(hit, i, True, area=area)), -1)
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
            self.detail.append(label(tr("Outros exemplos"), "heading"))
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
            section.append(label(tr("Outras entradas e locuções"), "heading"))
            count = label(str(len(legacy_entries)), "caption")
            count.add_css_class("dim-label")
            section.append(count)
            self.detail.append(section)

            hint = label(tr("Selecione um verbete para consultar."), "caption")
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
                item.set_tooltip_text(tr("Consultar ") + text)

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
            self.detail.append(label(tr("Etimologia"), "heading"))
            self.detail.append(label(etymology))

        for value in values(e.get("stressed_syllable")):
            self.detail.append(label(tr("Sílaba tônica: ") + value, "dim-label"))
        for note in values(e.get("notes")):
            self.detail.append(label(note, "dim-label"))

        pictures = [
            i for i, ref in enumerate(media)
            if isinstance(ref, dict) and ref.get("type") == "image"
        ]
        if pictures:
            self.detail.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            self.detail.append(label(tr("Ilustrações"), "heading"))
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
                image_area.append(label(tr("Carregando imagem…"), "dim-label"))
                card.append(image_area)
                if ref.get("fullsize"):
                    full = button(
                        tr("Ver imagem integral"),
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
            self.detail.append(label(tr("Outros recursos"), "heading"))
            controls(remaining, self.detail)

    def entry_text(self):
        """Copy the entire projected lexical entry, excluding UI controls."""
        hit = self.current_entry
        if not hit:
            return ""
        e = hit["entry"]
        lemma = e["lemma"]
        if e.get("homograph") is not None:
            lemma += " (" + str(e["homograph"]) + ")"
        manifest = next((m for m in self.manifests if m["slug"] == hit["dictionary"]), {})
        lines = [lemma, manifest.get("title") or hit["dictionary"]]
        def add(items, prefix=""):
            lines.extend(prefix + item for item in values(items))
        def examples(details, fallback):
            if isinstance(details,list):
                for item in details:
                    if isinstance(item,dict) and item.get("text"):
                        lines.append("  " + item["text"])
            else:
                add(fallback, "  ")
        grammar = e.get("grammar", {})
        if isinstance(grammar, dict):
            add(grammar.get("pos"))
            add(grammar.get("notes"))
        for key in ("syllabification","syllables","silabacao","phonetics","pronunciations","regional_variety","regency_labels"):
            add(e.get(key))
        add(e.get("variants"), tr("Variante: "))
        senses = e.get("senses") or []
        add(e.get("definition"))
        add(e.get("definitions"))
        if senses:
            for n, sense in enumerate(senses,1):
                if not isinstance(sense,dict):
                    continue
                add(sense.get("heading"))
                add(sense.get("regency_labels"))
                add(sense.get("definitions"), str(sense.get("index",n)) + ". ")
                examples(sense.get("example_details"),sense.get("examples"))
                add(sense.get("notes"))
            examples(e.get("unassigned_examples"), [])
        else:
            examples(e.get("example_details"),e.get("examples"))
        add(e.get("legacy_entries"), tr("Ver também: "))
        add(e.get("etymology"), tr("Etimologia: "))
        add(e.get("stressed_syllable"), tr("Sílaba tônica: "))
        add(e.get("notes"))
        return "\n".join(lines)

    def copy_entry(self, *_):
        content = self.entry_text()
        if content:
            self.get_clipboard().set(content)
            self.toast_overlay.add_toast(Adw.Toast.new(tr("Verbete copiado")))

    def fetch_media(self, hit, index, fullsize, backend=None):
        data,mime = (backend or self.registry).get_media(hit["dictionary"], hit["entry_id"], index, fullsize)
        if mime.startswith("image/"):
            # GdkTexture is immutable and can be constructed on a worker.
            data = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
        return data,mime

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
                texture = data
                picture = Gtk.Picture.new_for_paintable(texture)
                picture.set_can_shrink(True)
                picture.set_content_fit(Gtk.ContentFit.CONTAIN)
                picture.set_size_request(200, 180)
                area.append(picture)
            except Exception as exc:
                area.append(label(str(exc), "dim-label"))

        backend = self.registry
        self.work(
            lambda: self.fetch_media(hit,index,False,backend),
            complete, pool=self.media_pool,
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
        area.append(label(tr("Carregando recurso…")))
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
                    texture = data
                    picture = Gtk.Picture.new_for_paintable(texture)
                    picture.set_can_shrink(True)
                    picture.set_size_request(-1, 180)
                    area.append(picture)
            except Exception as exc:
                area.append(label(str(exc)))
        backend = self.registry
        self.work(lambda: self.fetch_media(hit,index,fullsize,backend), complete, pool=self.media_pool)

    def audio_error(self, stream, _):
        if stream is self.audio and stream.get_error():
            self.status.set_text(str(stream.get_error()))

    def make_maintenance_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        status = label("", "dim-label")
        status.set_selectable(False)
        status.set_hexpand(True)
        bar.append(status)
        cancel = button(tr("Cancelar"), self.cancel_rebuild)
        cancel.set_valign(Gtk.Align.CENTER)
        bar.append(cancel)
        return bar, status, cancel

    def show_maintenance(self, text, *, cancelling=False):
        self.maintenance_text = text
        self.maintenance_label.set_text(text)
        self.maintenance_bar.set_visible(bool(text))
        self.maintenance_cancel.set_sensitive(not cancelling)
        if getattr(self, "preference_maintenance", None) is not None:
            bar, status, cancel = self.preference_maintenance
            status.set_text(text)
            bar.set_visible(bool(text))
            cancel.set_sensitive(not cancelling)

    def cancel_rebuild(self, *_):
        if self.rebuild_cancel is not None:
            self.rebuild_cancel.set()
            self.show_maintenance(tr("Cancelando…"), cancelling=True)

    def rebuild_progress(self, event, current, total, title):
        if not self.closed and self.rebuild_cancel is event and not event.is_set():
            self.show_maintenance(f"Reconstruindo índices · {current} de {total}\n{title}")
        return GLib.SOURCE_REMOVE

    def show_preferences(self, *_):
        if self.preferences is None:
            self.preferences = Adw.PreferencesWindow(transient_for=self, modal=False,
                                                     title=tr("Preferências"), default_width=640, default_height=540,
                                                     hide_on_close=True)
        self.populate_preferences()
        self.preferences.present()

    def populate_preferences(self):
        if self.preferences is None:
            return
        old = getattr(self, "preferences_page", None)
        if old is not None:
            self.preferences.remove(old)
        page = Adw.PreferencesPage(title=tr("Dicionários"), icon_name="view-list-symbolic")
        self.preferences_page = page
        self.preferences.add(page)
        if isinstance(self.registry, RemoteClient):
            group = Adw.PreferencesGroup(title=tr("Biblioteca remota"),
                description=tr("Somente consulta. Cadastre e mantenha os dicionários no servidor."))
            page.add(group)
            self.remove_buttons = []
            for m in self.manifests:
                group.add(Adw.ActionRow(title=GLib.markup_escape_text(m["title"]),
                    subtitle=GLib.markup_escape_text(m["language"] + " · " + m["origin"])))
            if not self.manifests:
                group.add(Adw.ActionRow(title=tr("Nenhum dicionário no servidor")))
            return
        folders = Adw.PreferencesGroup(title=tr("Pastas de dicionários"),
            description="Biblioteca VLF 3 · TEI P5. Atualizar verifica os arquivos da pasta. Reconstruir índices refaz as estruturas de pesquisa e navegação.")
        page.add(folders)
        self.preference_maintenance = self.make_maintenance_bar()
        maintenance, status, cancel = self.preference_maintenance
        maintenance.set_margin_top(6)
        maintenance.set_margin_bottom(6)
        folders.add(maintenance)
        status.set_text(self.maintenance_text)
        maintenance.set_visible(bool(self.maintenance_text))
        cancel.set_sensitive(self.rebuild_cancel is not None and not self.rebuild_cancel.is_set())
        busy = getattr(self, "folder_busy", False)
        add = Adw.ActionRow(title=tr("Adicionar pasta"))
        control = button(tr("Selecionar"), lambda *_: self.choose_dictionary_folder())
        control.set_valign(Gtk.Align.CENTER)
        control.set_sensitive(not busy)
        add.add_suffix(control)
        folders.add(add)
        try:
            folder_items = self.registry.folders()
            snapshot = self.registry.library_snapshot()
        except (OSError, ValueError) as exc:
            folders.add(Adw.ActionRow(title=tr("Biblioteca indisponível"),
                                      subtitle=GLib.markup_escape_text(str(exc))))
            self.remove_buttons = []
            return
        for item in folder_items:
            path = item["path"]
            row = Adw.ActionRow(title=GLib.markup_escape_text(path),
                subtitle=str(item["registered"]) + " dicionário(s)" + ("" if item["available"] else " · Pasta indisponível"))
            refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=tr("Atualizar pasta"), valign=Gtk.Align.CENTER, sensitive=not busy)
            refresh.connect("clicked", lambda _, p=path: self.scan_dictionary_folder(p))
            menu = Gtk.MenuButton(icon_name="view-more-symbolic", tooltip_text=tr("Manutenção da pasta"), valign=Gtk.Align.CENTER, sensitive=not busy)
            popover = Gtk.Popover()
            actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for title, callback in ((tr("Reconstruir índices"), self.rebuild_dictionary_indexes), (tr("Restaurar ocultos"), self.restore_hidden)):
                control = button(title, lambda _, p=path, pop=popover, cb=callback: (pop.popdown(), cb(p)))
                control.add_css_class("flat")
                actions.append(control)
            popover.set_child(actions)
            menu.set_popover(popover)
            remove = Gtk.Button(icon_name="list-remove-symbolic", tooltip_text=tr("Desvincular pasta (sem apagar arquivos)"), valign=Gtk.Align.CENTER, sensitive=not busy)
            remove.connect("clicked", lambda _, p=path: self.unlink_dictionary_folder(p))
            row.add_suffix(refresh)
            row.add_suffix(menu)
            row.add_suffix(remove)
            folders.add(row)
        external = {m["id"] for m,_,folder in snapshot if folder is not None}
        installed = Adw.PreferencesGroup(title=tr("Dicionários da biblioteca ativa"))
        page.add(installed)
        self.remove_buttons = []
        manifests = [m for m,_,_ in snapshot]
        active_paths = {m["id"]: str(path) for m,path,_ in snapshot}
        for m in manifests:
            is_external = m["id"] in external
            kind = " · Pasta externa" if is_external else ""
            row = Adw.ActionRow(title=GLib.markup_escape_text(m["title"]),
                                subtitle=GLib.markup_escape_text(m["language"] + " · " + m["origin"] + kind))
            row.set_tooltip_text(active_paths.get(m["id"], ""))
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("Remover dicionário"),
                                valign=Gtk.Align.CENTER, sensitive=not busy)
            remove.add_css_class("flat")
            remove.connect("clicked", lambda _, item=m: self.confirm_remove(item))
            self.remove_buttons.append(remove)
            row.add_suffix(remove)
            installed.add(row)
        if not manifests:
            installed.add(Adw.ActionRow(title=tr("Nenhum dicionário instalado")))
    def choose_dictionary_folder(self):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self, "folder_busy", False):
            return
        self.choose_file(tr("Selecionar pasta de dicionários VLF"),
                         Gtk.FileChooserAction.SELECT_FOLDER, self.scan_dictionary_folder)

    def reset_library_navigation(self):
        self.generation += 1
        self.cancel_search()
        self.history = []
        self.history_position = -1
        self.history_target = None
        self.browse_positions.clear()
        self.browse_current_hit = None
        self.browse_current_index = None
        clear(self.results)
        self.show_empty()
        self.update_history_buttons()

    def rebuild_dictionary_indexes(self, path):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self, "folder_busy", False) or self.rebuild_dialog is not None:
            return
        dialog = Adw.MessageDialog(transient_for=self.preferences or self,
            heading=tr("Reconstruir índices?"),
            body="Isto grava nos arquivos VLF da pasta e pode demorar. Os verbetes e a mídia não serão alterados. Se cancelar, a reconstrução em andamento será desfeita; os dicionários concluídos permanecerão atualizados.\n\n" + str(path))
        dialog.add_response("cancel", tr("Cancelar"))
        dialog.add_response("rebuild", tr("Reconstruir"))
        dialog.set_response_appearance("rebuild", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        self.rebuild_dialog = dialog
        def response(_, choice):
            self.rebuild_dialog = None
            if choice == "rebuild" and not self.closed:
                self.scan_dictionary_folder(path, rebuild=True)
        dialog.connect("response", response)
        dialog.present()

    def scan_dictionary_folder(self, path, *, rebuild=False):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self, "folder_busy", False):
            return
        self.folder_busy = True
        self.reset_library_navigation()
        event = threading.Event() if rebuild else None
        self.rebuild_cancel = event
        if rebuild:
            self.show_maintenance(tr("Preparando reconstrução…"))
        else:
            self.status.set_text(tr("Atualizando pasta…"))
        self.populate_preferences()
        def complete(result, error):
            self.folder_busy = False
            self.rebuild_cancel = None
            self.show_maintenance("")
            self.reset_library_navigation()
            self.refresh_dictionaries()
            self.populate_preferences()
            if error:
                self.show_error_dialog(tr("Não foi possível ler a pasta"), error, transient=self.preferences or self)
                return
            message = f'{len(result["added"])} adicionado(s) · {len(result["already_registered"])} já cadastrado(s) · {len(result["conflicts"])} conflito(s) · {len(result["errors"])} erro(s)'
            if rebuild:
                if result["cancelled"]:
                    message = f'Reconstrução cancelada · {len(result["reindexed"])} de {result["total"]} concluído(s)'
                else:
                    message = f'{len(result["reindexed"])} de {result["total"]} reindexado(s) · ' + message
            self.toast_overlay.add_toast(Adw.Toast.new(message))
            details = [item["path"] + "\n" + item["error"] for item in result["errors"]]
            details.extend(item["path"] + "\nIdentidade duplicada na mesma pasta: " + ", ".join(item["registered_paths"])
                           for item in result["conflicts"])
            if details:
                self.show_error_dialog(tr("Ocorrências na biblioteca"), "\n\n".join(details), transient=self.preferences or self)
        def operation():
            if rebuild:
                return self.registry.rebuild_folder_indexes(path, cancel=event,
                    progress=lambda current,total,title: GLib.idle_add(self.rebuild_progress,event,current,total,title))
            return self.registry.refresh_folder(path)
        self.work(operation, complete, pool=self.library_pool)

    def restore_hidden(self,path):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self,"folder_busy",False):
            return
        self.folder_busy = True
        def complete(result,error):
            self.folder_busy = False
            self.reset_library_navigation()
            self.refresh_dictionaries()
            self.populate_preferences()
            if error:
                self.show_error_dialog(tr("Não foi possível restaurar"),error,transient=self.preferences or self)
        self.work(lambda: self.registry.restore_hidden(path),complete,pool=self.library_pool)

    def unlink_dictionary_folder(self, path):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self, "folder_busy", False):
            return
        dialog = Adw.MessageDialog(transient_for=self.preferences or self, heading=tr("Desvincular pasta?"),
            body=path + "\n\nSomente os registros serão removidos. Os arquivos VLF permanecerão no disco.")
        dialog.add_response("cancel", tr("Cancelar"))
        dialog.add_response("remove", tr("Desvincular"))
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice != "remove" or getattr(self, "folder_busy", False):
                return
            self.folder_busy = True
            def complete(result,error):
                self.folder_busy = False
                self.reset_library_navigation()
                self.refresh_dictionaries()
                self.populate_preferences()
                if error:
                    self.show_error_dialog(tr("Não foi possível desvincular"),error,transient=self.preferences or self)
            self.work(lambda: self.registry.remove_folder(path),complete,pool=self.library_pool)
        dialog.connect("response", response)
        dialog.present()

    def confirm_remove(self, m):
        if isinstance(self.registry, RemoteClient):
            return
        if getattr(self, "folder_busy", False):
            return
        dialog = Adw.MessageDialog(transient_for=self.preferences or self, heading=tr("Remover dicionário?"),
            body=m["title"] + "\n\nA base será retirada da biblioteca. Os arquivos originais não serão alterados. Para bases externas, use Restaurar ocultos para voltar a exibi-las.")
        dialog.add_response("cancel", tr("Cancelar"))
        dialog.add_response("remove", tr("Remover"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        def response(_, choice):
            if choice != "remove" or getattr(self, "folder_busy", False):
                return
            self.folder_busy = True
            def complete(result,error):
                self.folder_busy = False
                if error:
                    self.show_error_dialog(tr("Não foi possível remover"),error,transient=self.preferences or self)
                    return
                self.reset_library_navigation()
                self.refresh_dictionaries()
                self.populate_preferences()
                self.toast_overlay.add_toast(Adw.Toast.new(tr("Dicionário removido")))
            self.work(lambda: self.registry.remove_dictionary(m["slug"]),complete,pool=self.library_pool)
        dialog.connect("response", response)
        dialog.present()

    def choose_file(self, title, action, callback, *, multiple=False):
        chooser = Gtk.FileChooserNative(
            title=title,
            transient_for=self,
            action=action,
            accept_label=tr("Selecionar"),
            cancel_label=tr("Cancelar"),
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

    def on_close(self, *_):
        self.closed = True
        if self.rebuild_cancel is not None:
            self.rebuild_cancel.set()
        if self.rebuild_dialog is not None:
            self.rebuild_dialog.destroy()
            self.rebuild_dialog = None
        if self.preferences is not None:
            self.preferences.destroy()
            self.preferences = None
        if self.timeout:
            GLib.source_remove(self.timeout)
        self.stop_audio()
        self.cancel_search()
        for pool in (self.pool,self.media_pool,self.library_pool):
            pool.shutdown(wait=False, cancel_futures=True)
        self.temp.cleanup()
        Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), self.reading_css)
        Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), self.index_css)
        return False

class Application(Adw.Application):
    def __init__(self, root=None, *, registry=None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.local_root = root
        self.registry = registry if registry is not None else reader(root)

    def new_window(self, registry=None):
        window = Window(self, registry if registry is not None else self.registry)
        window.present()
        return window

    def do_activate(self):
        window = self.get_active_window()
        if isinstance(window, Window):
            window.present()
        else:
            self.new_window()

def main(root=None, *, server=None, token_file=None):
    registry = None
    if server:
        if root:
            raise ValueError("Use --server ou --root, não ambos.")
        if not token_file:
            raise ValueError("--server requer --token-file.")
        registry = RemoteClient(server, Path(token_file).expanduser().read_text().strip())
    elif token_file:
        raise ValueError("--token-file requer --server.")
    return Application(root, registry=registry).run(["verbum"])

def cli_main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(prog="verbum-gui")
    parser.add_argument("--root")
    parser.add_argument("--server")
    parser.add_argument("--token-file")
    args = parser.parse_args(argv)
    try:
        return main(args.root, server=args.server, token_file=args.token_file)
    except (OSError, ValueError) as exc:
        print("verbum-gui: " + str(exc), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(cli_main())
