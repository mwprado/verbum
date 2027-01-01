"""VLF v2: one SQLite database per dictionary; local, read-only queries."""
import json
import os
import re
import sqlite3
import tempfile
import unicodedata
import uuid
from contextlib import closing
from pathlib import Path
from .catalog import distribution_info
from .indexes import tab as lexical_index

SCHEMA = """
PRAGMA user_version=2;
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE entries (
 id INTEGER PRIMARY KEY, lemma TEXT NOT NULL, normalized TEXT NOT NULL,
 language TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE resources (sha256 TEXT PRIMARY KEY, mime TEXT NOT NULL, content BLOB NOT NULL);
CREATE INDEX entries_normalized ON entries(normalized);
CREATE VIRTUAL TABLE search_index USING fts5(lemma, body, tokenize='unicode61 remove_diacritics 0');
"""
REGISTRY = """
CREATE TABLE IF NOT EXISTS dictionaries (
 id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, path TEXT NOT NULL,
 manifest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dictionary_folders(path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS hidden_dictionaries(folder TEXT NOT NULL,id TEXT NOT NULL, PRIMARY KEY(folder,id));
CREATE TABLE IF NOT EXISTS retired_generations(path TEXT PRIMARY KEY,id TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS external_dictionaries(
 id TEXT PRIMARY KEY, folder TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS folder_entries(
 folder TEXT NOT NULL, path TEXT NOT NULL,
 id TEXT NOT NULL, slug TEXT NOT NULL, manifest TEXT NOT NULL,
 PRIMARY KEY(folder,path)
);
"""

def normalize(text):
    return unicodedata.normalize("NFC", text).casefold().strip()


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise ValueError("Invalid identifier: %r" % value)
    return value

def manifest_info(m, *, catalog=False):
    m = dict(m)
    for key in ("title", "origin", "language", "function", "license"):
        if not isinstance(m.get(key), str) or not m[key].strip():
            raise ValueError("Missing metadata: " + key)
    for key in ("language", "origin", "function"):
        token(m[key])
    parts = [m["language"], m["origin"], m["function"]]
    if m.get("edition"):
        parts.append(token(str(m["edition"])))
    m["slug"] = "-".join(parts)
    m["id"] = str(uuid.UUID(m["id"])) if m.get("id") else str(uuid.uuid5(uuid.NAMESPACE_URL, "verbum:catalog:" + m["slug"])) if catalog else str(uuid.uuid4())
    m["access"] = m.get("access", "local")
    m["distribution"] = distribution_info(m)
    if not catalog and m["access"] != "local":
        raise ValueError("VLF imports local sources only")
    m["format_version"] = 2
    if not catalog and m["distribution"]["method"] == "web":
        raise ValueError("Web sources cannot be imported as VLF")
    return m

class ImportCancelled(Exception):
    """Import cancelled before publication."""

class DictionaryAlreadyInstalled(ValueError):
    """The dictionary identity is already registered or its file exists."""

def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ImportCancelled("Importação cancelada")

def default_root():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "verbum"

def connect_read(path, cancel=None):
    check_cancel(cancel)
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    if cancel is not None:
        db.set_progress_handler(lambda: int(cancel.is_set()), 1000)
    return db

def entry_column(manifest):
    return "xml" if manifest.get("format_version") == 3 else "payload"


def decode_entry(manifest, raw):
    if manifest.get("format_version") == 3:
        from .tei_reader import entry_view
        return entry_view(raw)
    return json.loads(raw)


class Registry:
    def __init__(self, root=None, *, vlf3_only=False):
        self.vlf3_only = vlf3_only
        self.root = Path(root or default_root()).expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "registry.sqlite"
        with closing(sqlite3.connect(self.path)) as db:
            existed = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='folder_entries'").fetchone()
            db.executescript(REGISTRY)
            db.execute("BEGIN IMMEDIATE")
            # Migrate release 76 external registrations without touching files.
            db.execute("""INSERT OR IGNORE INTO folder_entries(folder,path,id,slug,manifest)
                          SELECT e.folder,d.path,d.id,d.slug,d.manifest
                          FROM external_dictionaries e JOIN dictionaries d ON d.id=e.id""")
            db.execute("DELETE FROM dictionaries WHERE id IN (SELECT id FROM external_dictionaries)")
            db.execute("DELETE FROM external_dictionaries")
            refresh = [] if existed else [row[0] for row in db.execute("SELECT path FROM dictionary_folders")]
            db.commit()
        # An old registration may have skipped a VLF due to a managed identity
        # conflict. Discover the real folder contents once during migration.
        for path in refresh:
            if Path(path).is_dir():
                self.scan_folder(path)

    def folder_mode(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT 1 FROM dictionary_folders LIMIT 1").fetchone() is not None

    def _active_rows(self, db=None):
        """One source of truth for list, dictionary lookup, browse and search.

        Configured folders are authoritative, even when empty or offline.
        Newer folders have priority across duplicate IDs/slugs. Managed
        registrations are retained but never consulted in folder mode.
        """
        if db is None:
            with closing(sqlite3.connect(self.path)) as conn:
                conn.execute("BEGIN")
                return self._active_rows(conn)
        if not db.execute("SELECT 1 FROM dictionary_folders LIMIT 1").fetchone():
            rows = [(json.loads(raw), Path(path), None) for raw, path in
                    db.execute("SELECT manifest,path FROM dictionaries ORDER BY slug")]
            return [row for row in rows if not self.vlf3_only or row[0].get("format_version") == 3]
        rows = db.execute("""SELECT e.manifest,e.path,e.folder
                             FROM folder_entries e JOIN dictionary_folders f ON e.folder=f.path
                             WHERE NOT EXISTS (SELECT 1 FROM hidden_dictionaries h WHERE h.folder=e.folder AND h.id=e.id)
                             ORDER BY f.rowid DESC,e.path""")
        result, ids, slugs = [], set(), set()
        for raw, path, folder in rows:
            if not Path(path).is_file():
                continue
            manifest = json.loads(raw)
            if manifest.get("format_version") != 3:
                continue
            if manifest["id"] in ids or manifest["slug"] in slugs:
                continue
            ids.add(manifest["id"])
            slugs.add(manifest["slug"])
            result.append((manifest, Path(path), folder))
        return sorted(result, key=lambda row: row[0]["slug"])

    def _selected_rows(self, language=None, origin=None, function=None, *,
                       category=None, language_family=None, allowed_dictionaries=None):
        from .taxonomy import category_for, language_tag
        allowed = None if allowed_dictionaries is None else set(allowed_dictionaries)
        return [(m, path, folder) for m, path, folder in self._active_rows() if
                (allowed is None or m["slug"] in allowed or m["id"] in allowed)
                and (not language or language in [m["language"], *m.get("languages", [])])
                and (not origin or origin == m["origin"])
                and (not function or function in [m["function"], *m.get("functions", [])])
                and (not category or category_for(m) == category)
                and (not language_family or language_family in language_tag(m)[1:-1].split("-"))]

    def list(self, language=None, origin=None, function=None, *, category=None,
             language_family=None, allowed_dictionaries=None):
        return [m for m, _, _ in self._selected_rows(language, origin, function,
                    category=category, language_family=language_family,
                    allowed_dictionaries=allowed_dictionaries)]

    def active_paths(self):
        return [{"slug": m["slug"], "id": m["id"], "format_version": m.get("format_version"),
                 "path": str(path), "folder": folder} for m, path, folder in self._active_rows()]

    def library_snapshot(self):
        """Consistent snapshot for the reader, using serializable path strings."""
        return [(m, str(path), folder) for m, path, folder in self._active_rows()]

    def entry_media(self, *args):
        from .media import entry_media
        return entry_media(self, *args)

    def get_media(self, *args):
        from .media import get_media
        return get_media(self, *args)

    def dictionary(self, identifier):
        for m, path, _ in self._active_rows():
            if identifier in (m["slug"], m["id"]):
                return m, path
        raise ValueError("Unknown dictionary: " + identifier)

    def folders(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT f.path,count(e.path) FROM dictionary_folders f LEFT JOIN folder_entries e ON e.folder=f.path GROUP BY f.path ORDER BY f.rowid DESC").fetchall()
        return [{"path": path, "registered": count, "available": Path(path).is_dir()}
                for path, count in rows]

    def external_ids(self):
        return {m["id"] for m, _, folder in self._active_rows() if folder is not None}

    def scan_folder(self, folder, *, rebuild=False, cancel=None, progress=None):
        from .folders import scan_folder
        return scan_folder(self, folder, rebuild=rebuild, cancel=cancel, progress=progress)

    def refresh_folder(self, folder):
        """Refresh registrations without writing to dictionary files."""
        return self.scan_folder(folder)

    def rebuild_folder_indexes(self, folder, *, cancel=None, progress=None):
        """Rebuild per file, reporting progress and cooperative cancellation."""
        return self.scan_folder(folder, rebuild=True, cancel=cancel, progress=progress)

    def remove_folder(self, folder):
        path = str(Path(folder).expanduser().resolve())
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("DELETE FROM folder_entries WHERE folder=?", (path,)).rowcount
            db.execute("DELETE FROM hidden_dictionaries WHERE folder=?", (path,))
            db.execute("DELETE FROM dictionary_folders WHERE path=?", (path,))
            db.commit()
        return count

    def remove_dictionary(self, identifier):
        """Unregister the active VLF, retaining a private recovery copy."""
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM dictionary_folders LIMIT 1").fetchone():
                for m, path, folder in self._active_rows(db):
                    if identifier in (m["id"], m["slug"]):
                        db.execute("INSERT OR IGNORE INTO hidden_dictionaries VALUES (?,?)", (folder,m["id"]))
                        db.commit()
                        return None
                raise ValueError("Dicionário não encontrado na biblioteca ativa")
            row = db.execute("SELECT id,path FROM dictionaries WHERE slug=? OR id=?", (identifier, identifier)).fetchone()
            if row is None:
                raise ValueError("Dicionário não encontrado")
            path = Path(row[1])
            base = (self.root / "dictionaries").resolve()
            if not path.resolve().is_relative_to(base) or path.suffix != ".vlf" or path.is_symlink():
                raise ValueError("Caminho VLF inválido")
            backup = None
            if path.exists():
                recovery = self.root / "removed"
                recovery.mkdir(mode=0o700, exist_ok=True)
                backup = recovery / (uuid.uuid4().hex + ".vlf")
                os.link(path, backup)
            try:
                db.execute("DELETE FROM dictionaries WHERE id=?", (row[0],))
                db.commit()
            except BaseException:
                if backup:
                    backup.unlink(missing_ok=True)
                raise
            # Registry no longer references this file. Original sources are untouched.
            if backup:
                path.unlink(missing_ok=True)
        return str(backup) if backup else None

    def restore_hidden(self, folder):
        path = str(Path(folder).expanduser().resolve())
        with closing(sqlite3.connect(self.path)) as db:
            count = db.execute("DELETE FROM hidden_dictionaries WHERE folder=?", (path,)).rowcount
            db.commit()
        return count

    def retired_generations(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [{"path":p,"id":i,"created":c} for p,i,c in db.execute("SELECT path,id,created FROM retired_generations ORDER BY created")]

    def import_entries(self, metadata, entries, *, total=None, progress=None, cancel=None, rebuild=None, resource_loader=None):
        check_cancel(cancel)
        if self.folder_mode():
            raise ValueError("Biblioteca externa ativa: a importação nativa VLF 3 ainda não está disponível. Desvincule as pastas para usar o importador VLF 2.")
        m = manifest_info(metadata)
        previous = None
        if rebuild:
            old, previous = self.dictionary(rebuild)
            if old["id"] in self.external_ids():
                raise ValueError("Dicionário externo: reconstrua a fonte separadamente.")
            if old["slug"] != m["slug"]:
                raise ValueError("A fonte selecionada não corresponde à edição instalada.")
            m["id"] = old["id"]
        def report(stage, count):
            if progress:
                progress(stage, count, total)
        with closing(sqlite3.connect(self.path)) as registry:
            if not rebuild and registry.execute("SELECT 1 FROM dictionaries WHERE id=? OR slug=?", (m["id"], m["slug"])).fetchone():
                raise DictionaryAlreadyInstalled("Dicionário já instalado: " + m["title"])
        directory = self.root / "dictionaries" / m["language"] / m["origin"]
        if rebuild:
            directory = directory / "generations" / uuid.uuid4().hex
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = directory / (m["slug"] + ".vlf")
        if target.exists():
            raise DictionaryAlreadyInstalled("Já existe uma base VLF neste caminho: " + str(target))
        fd, name = tempfile.mkstemp(dir=directory, suffix=".tmp")
        os.close(fd)
        temp = Path(name)
        published = False
        try:
            with closing(sqlite3.connect(temp)) as db:
                db.executescript(SCHEMA)
                db.execute("INSERT INTO metadata VALUES (?,?)", ("manifest", json.dumps(m, ensure_ascii=False)))
                count = 0
                resource_cache = {}
                report("index", count)
                for entry in entries:
                    check_cancel(cancel)
                    if not isinstance(entry, dict):
                        raise ValueError("Entry must be an object")
                    lemma = entry.get("lemma")
                    if not isinstance(lemma, str) or not lemma.strip():
                        raise ValueError("Missing lemma")
                    language = entry.get("language", m["language"])
                    token(language)
                    payload = dict(entry, language=language)
                    if resource_loader is not None:
                        from .resources import embed_resources
                        payload = embed_resources(db, payload, resource_loader, resource_cache, cancel)
                    data = json.dumps(payload, ensure_ascii=False, allow_nan=False)
                    cursor = db.execute("INSERT INTO entries(lemma,normalized,language,payload) VALUES (?,?,?,?)",
                                        (lemma, normalize(lemma), language, data))
                    searchable = json.dumps({k:v for k,v in payload.items() if k not in ("source", "media")}, ensure_ascii=False)
                    db.execute("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",
                               (cursor.lastrowid, lemma, searchable))
                    count += 1
                    if count % 128 == 0:
                        report("index", count)
                check_cancel(cancel)
                report("verify", count)
                if not count:
                    raise ValueError("Empty dictionary")
                from .indexes import build_indexes
                build_indexes(db, cancel)
                db.commit()
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Invalid VLF database")
            check_cancel(cancel)
            with closing(sqlite3.connect(self.path)) as registry:
                registry.execute("BEGIN IMMEDIATE")
                check_cancel(cancel)
                if registry.execute("SELECT 1 FROM dictionary_folders LIMIT 1").fetchone():
                    raise ValueError("Biblioteca ativa alterada durante a importação.")
                report("publish", count)
                try:
                    if rebuild:
                        changed = registry.execute("UPDATE dictionaries SET path=?,manifest=? WHERE id=? AND slug=? AND path=?",
                            (str(target), json.dumps(m, ensure_ascii=False), m["id"], m["slug"], str(previous)))
                        if changed.rowcount != 1:
                            raise ValueError("O dicionário foi alterado por outra operação.")
                    else:
                        registry.execute("INSERT INTO dictionaries VALUES (?,?,?,?)",
                                         (m["id"], m["slug"], str(target), json.dumps(m, ensure_ascii=False)))
                except sqlite3.IntegrityError as exc:
                    raise DictionaryAlreadyInstalled("Dicionário já instalado: " + m["title"]) from exc
                # Hard link refuses to overwrite an existing dictionary.
                try:
                    os.link(temp, target)
                except FileExistsError as exc:
                    raise DictionaryAlreadyInstalled("Já existe uma base VLF neste caminho: " + str(target)) from exc
                published = True
                if rebuild:
                    registry.execute("INSERT OR REPLACE INTO retired_generations VALUES (?,?,datetime('now'))", (str(previous),m["id"]))
                registry.commit()
            return dict(m, entries=count, path=str(target))
        except BaseException:
            if published:
                target.unlink(missing_ok=True)
            raise
        finally:
            temp.unlink(missing_ok=True)
            if rebuild and not published:
                try:
                    directory.rmdir()
                except OSError:
                    pass

    def browse_entry(
        self, dictionary, entry_id=None, *, letter=None, direction=0, edge="first"
    ):
        """Return one VLF entry for sequential or dictionary-index navigation."""
        if direction not in (-1, 0, 1):
            raise ValueError("direction must be -1, 0 or 1")
        if edge not in ("first", "last"):
            raise ValueError("edge must be first or last")

        manifest, path = self.dictionary(dictionary)
        column = entry_column(manifest)
        with closing(connect_read(path)) as db:
            row = None

            if letter is not None:
                index = str(letter).strip().upper()
                if index != "#" and (
                    len(index) != 1 or not ("A" <= index <= "Z")
                ):
                    raise ValueError("letter must be # or A..Z")

                order = (
                    "ORDER BY normalized DESC,lemma DESC,id DESC LIMIT 1"
                    if edge == "last"
                    else "ORDER BY normalized,lemma,id LIMIT 1"
                )

                from .indexes import require_indexes
                require_indexes(db)
                order = ("t.normalized DESC,t.lemma DESC,t.entry_id DESC" if edge == "last"
                         else "t.normalized,t.lemma,t.entry_id")
                row = db.execute(f"SELECT e.id,e.{column} FROM vlf_tabs t JOIN entries e ON e.id=t.entry_id WHERE t.tab=? ORDER BY {order} LIMIT 1", (index,)).fetchone()

            elif entry_id is None:
                row = db.execute(
                    f"SELECT id,{column} FROM entries "
                    "ORDER BY normalized,lemma,id LIMIT 1"
                ).fetchone()

            else:
                current = db.execute(
                    "SELECT normalized,lemma,id FROM entries WHERE id=?",
                    (entry_id,),
                ).fetchone()
                if current is None:
                    raise ValueError("Verbete não encontrado no dicionário")
                if direction:
                    op = "<" if direction < 0 else ">"
                    order = "normalized DESC,lemma DESC,id DESC" if direction < 0 else "normalized,lemma,id"
                    row = db.execute(f"SELECT id,{column} FROM entries WHERE (normalized,lemma,id) {op} (?,?,?) ORDER BY {order} LIMIT 1", current).fetchone()
                else:
                    row = db.execute(
                        f"SELECT id,{column} FROM entries WHERE id=?",
                        (entry_id,),
                    ).fetchone()

        if row is None:
            return None
        payload = decode_entry(manifest, row[1])
        return {
            "dictionary": manifest["slug"],
            "entry_id": row[0],
            "entry": payload,
            "index": lexical_index(payload.get("lemma", "")),
            "match": "browse",
        }


    def browse_window(self, dictionary, entry_id=None, *, before=20, after=59):
        """A bounded, ordered window of entries around a full lexical key."""
        if not isinstance(before, int) or not isinstance(after, int) or not (
            0 <= before <= 200 and 0 <= after <= 200
        ):
            raise ValueError("before and after must be 0..200")
        manifest, path = self.dictionary(dictionary)
        column = entry_column(manifest)
        with closing(connect_read(path)) as db:
            fields = f"SELECT normalized,lemma,id,{column} FROM entries "
            if entry_id is None:
                anchor = db.execute(fields + "ORDER BY normalized,lemma,id LIMIT 1").fetchone()
            else:
                anchor = db.execute(fields + "WHERE id=?", (entry_id,)).fetchone()
            if anchor is None:
                return {"hits": [], "entry_id": None, "has_before": False, "has_after": False}
            key = anchor[:3]
            left = db.execute(fields + "WHERE (normalized,lemma,id) < (?,?,?) "
                              "ORDER BY normalized DESC,lemma DESC,id DESC LIMIT ?",
                              (*key, before + 1)).fetchall()
            right = db.execute(fields + "WHERE (normalized,lemma,id) > (?,?,?) "
                               "ORDER BY normalized,lemma,id LIMIT ?",
                               (*key, after + 1)).fetchall()
        rows = list(reversed(left[:before])) + [anchor] + right[:after]
        return {"hits": [
            {"dictionary": manifest["slug"], "entry_id": row[2],
             "entry": decode_entry(manifest, row[3]), "index": lexical_index(row[1]), "match": "browse"}
            for row in rows
        ], "entry_id": anchor[2], "has_before": len(left) > before,
           "has_after": len(right) > after}

    def browse(self, dictionary, page=0, page_size=100, seek=None):
        """Browse one installed dictionary without loading its full index.

        If seek is provided, reposition to the page containing the first
        headword at or after the normalized seek key. The seek is a jump, not
        a filter; subsequent pages continue through the full dictionary.
        """
        if not isinstance(page, int) or page < 0:
            raise ValueError("page must be a non-negative integer")
        if not isinstance(page_size, int) or not 1 <= page_size <= 500:
            raise ValueError("page_size must be 1..500")

        manifest, path = self.dictionary(dictionary)
        column = entry_column(manifest)
        with closing(connect_read(path)) as db:
            total = db.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)

            seek_key = normalize(seek) if isinstance(seek, str) else ""
            seek_entry_id = None
            if seek_key:
                rank = db.execute(
                    "SELECT COUNT(*) FROM entries WHERE normalized < ?",
                    (seek_key,),
                ).fetchone()[0]
                page = min(rank // page_size, pages - 1)
                exact = db.execute(
                    "SELECT id FROM entries WHERE normalized = ? "
                    "ORDER BY lemma,id LIMIT 1",
                    (seek_key,),
                ).fetchone()
                if exact:
                    seek_entry_id = exact[0]
            else:
                page = min(page, pages - 1)

            # Numbered pages remain supported; skip using only the covering
            # index, then load full entries via keyset rather than sorting XML.
            anchor = db.execute("SELECT normalized,lemma,id FROM entries ORDER BY normalized,lemma,id LIMIT 1 OFFSET ?", (page * page_size,)).fetchone()
            rows = db.execute(f"SELECT id,{column} FROM entries WHERE (normalized,lemma,id)>=(?,?,?) ORDER BY normalized,lemma,id LIMIT ?", (*anchor,page_size)).fetchall() if anchor else []

        hits = [
            {
                "dictionary": manifest["slug"],
                "entry_id": row[0],
                "entry": decode_entry(manifest, row[1]),
                "match": "browse",
            }
            for row in rows
        ]
        return {
            "dictionary": manifest["slug"],
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
            "seek": seek_key or None,
            "seek_entry_id": seek_entry_id,
            "hits": hits,
        }

    def search(self, query, language=None, origin=None, function=None, limit=50,
               mode="smart", dictionary=None, cancel=None, *, category=None,
               language_family=None, allowed_dictionaries=None):
        check_cancel(cancel)
        if not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be 1..1000")
        key = normalize(query)
        if not key:
            return []
        if mode not in ("smart", "prefix", "exact", "fulltext"):
            raise ValueError("Invalid search mode")
        rows = self._selected_rows(language, origin, function, category=category,
                                   language_family=language_family,
                                   allowed_dictionaries=allowed_dictionaries)
        if dictionary:
            rows = [row for row in rows if dictionary in (row[0]["slug"], row[0]["id"])]
        selected = [m for m, _, _ in rows]
        paths = {m["id"]: path for m, path, _ in rows}
        if mode == "smart":
            from .search import ranked_search
            return ranked_search(self, query, selected, paths, limit, cancel=cancel)
        result = []
        for m in selected:
            check_cancel(cancel)
            column = entry_column(m)
            with closing(connect_read(paths[m["id"]], cancel=cancel)) as db:
                if mode == "fulltext":
                    expression = '"' + query.replace('"', '""') + '"'
                    rows = db.execute(f"SELECT e.id,e.{column} FROM search_index s JOIN entries e ON e.id=s.rowid WHERE search_index MATCH ? LIMIT ?", (expression, limit)).fetchall()
                elif mode == "exact":
                    rows = db.execute(f"SELECT id,{column} FROM entries WHERE normalized=? ORDER BY id LIMIT ?", (key, limit)).fetchall()
                else:
                    escaped = key.replace("!", "!!").replace("%", "!%").replace("_", "!_")
                    rows = db.execute(f"SELECT id,{column} FROM entries WHERE normalized LIKE ? ESCAPE '!' ORDER BY normalized,id LIMIT ?", (escaped+"%", limit)).fetchall()
                result.extend({"dictionary": m["slug"], "entry_id": row[0], "entry": decode_entry(m, row[1])} for row in rows)
        return result[:limit]
