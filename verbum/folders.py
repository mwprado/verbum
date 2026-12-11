"""Register VLF3 dictionaries; write only during explicit index maintenance."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .core import connect_read, manifest_info, ImportCancelled
from .indexes import has_indexes, rebuild_file


def inspect_vlf(path):
    with closing(connect_read(path)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version != 3:
            raise ValueError("Formato incompatível. O Verbum utiliza exclusivamente VLF 3.")
        objects = dict(db.execute("SELECT name,type FROM sqlite_master WHERE name IN ('metadata','entries','resources','search_index')"))
        if any(objects.get(name) != "table" for name in ("metadata", "entries", "resources", "search_index")):
            raise ValueError("Estrutura VLF incompleta")
        row = db.execute("SELECT value FROM metadata WHERE key='manifest'").fetchone()
        if not row:
            raise ValueError("Manifesto VLF ausente")
        manifest = json.loads(row[0])
        if not isinstance(manifest, dict) or not manifest.get("id") or manifest.get("format_version") != version:
            raise ValueError("Identidade ou versão VLF inválida")
        checked = manifest_info(manifest)
        if checked["id"] != manifest["id"] or checked["slug"] != manifest.get("slug"):
            raise ValueError("Identidade VLF inconsistente")
        column = "xml"
        fields = {row[1] for row in db.execute("PRAGMA table_info(entries)")}
        if not {"id", "lemma", "normalized", "language", column}.issubset(fields):
            raise ValueError("Colunas VLF incompletas")
        first = db.execute(f"SELECT {column} FROM entries LIMIT 1").fetchone()
        if first is None:
            raise ValueError("Dicionário vazio")
        from .core import decode_entry
        if not decode_entry(manifest, first[0]).get("lemma"):
            raise ValueError("Verbete inicial inválido")
        return manifest


def scan_folder(registry, folder, *, rebuild=False, cancel=None, progress=None):
    path = Path(folder).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("Pasta não encontrada: " + str(path))
    result = {"folder": str(path), "added": [], "already_registered": [], "conflicts": [], "errors": [], "reindexed": []}
    result.update(cancelled=False, total=0)
    def cancelled():
        return cancel is not None and cancel.is_set()
    def stop_discovery():
        result["cancelled"] = True
        result["active"] = registry.active_paths()
        return result
    def walk_error(exc):
        result["errors"].append({"path": str(exc.filename), "error": str(exc)})
    candidates = []
    for directory, dirs, files in os.walk(path, followlinks=False, onerror=walk_error):
        if cancelled():
            return stop_discovery()
        dirs[:] = sorted(d for d in dirs if not Path(directory, d).is_symlink())
        candidates.extend(Path(directory, name) for name in sorted(files)
                          if name.lower().endswith(".vlf") and not Path(directory, name).is_symlink())
    valid = []
    for candidate in sorted(candidates):
        if cancelled():
            return stop_discovery()
        try:
            valid.append((candidate, inspect_vlf(candidate)))
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError) as exc:
            result["errors"].append({"path": str(candidate), "error": str(exc)})
    # Do not choose arbitrarily between two editions of the same identity
    # inside one directory tree. Keep neither until the ambiguity is resolved.
    from collections import Counter
    ids = Counter(m["id"] for _, m in valid)
    slugs = Counter(m["slug"] for _, m in valid)
    unique = []
    for candidate, manifest in valid:
        if ids[manifest["id"]] > 1 or slugs[manifest["slug"]] > 1:
            result["conflicts"].append({
                "path": str(candidate), "slug": manifest["slug"],
                "registered_paths": [str(p) for p, m in valid if p != candidate and
                    (m["id"] == manifest["id"] or m["slug"] == manifest["slug"])]})
        else:
            unique.append((candidate, manifest))
    # A missing/unreadable tree is not a successful empty refresh.
    if not path.is_dir() or any(item["path"] == str(path) for item in result["errors"]):
        raise ValueError("Pasta indisponível durante a leitura: " + str(path))
    ready = []
    result["total"] = len(unique)
    for current, (candidate, manifest) in enumerate(unique, 1):
        if cancelled():
            result["cancelled"] = True
        try:
            if rebuild and not result["cancelled"]:
                if progress is not None:
                    progress(current, len(unique), manifest["title"])
                try:
                    count = rebuild_file(candidate, cancel=cancel)
                    result["reindexed"].append({"path":str(candidate),"indexed_words":count})
                except ImportCancelled:
                    result["cancelled"] = True
            with closing(connect_read(candidate)) as vlf:
                if not has_indexes(vlf):
                    if result["cancelled"]:
                        continue
                    raise ValueError("Índices ausentes. Use Reconstruir índices nas Preferências.")
            ready.append((candidate,manifest))
        except (OSError,sqlite3.Error,ValueError) as exc:
            result["errors"].append({"path":str(candidate),"error":str(exc)})
            # A read-only or temporarily locked but already indexed VLF3
            # remains usable; the maintenance failure is still reported.
            try:
                with closing(connect_read(candidate)) as vlf:
                    if has_indexes(vlf):
                        ready.append((candidate,manifest))
            except (OSError,sqlite3.Error,ValueError):
                pass
    with closing(sqlite3.connect(registry.path)) as db:
        db.execute("BEGIN IMMEDIATE")
        previous = {row[0]: (row[1], row[2], row[3]) for row in db.execute(
            "SELECT path,id,slug,manifest FROM folder_entries WHERE folder=?", (str(path),))}
        db.execute("INSERT OR IGNORE INTO dictionary_folders VALUES (?)", (str(path),))
        db.execute("DELETE FROM folder_entries WHERE folder=?", (str(path),))
        for candidate, manifest in ready:
            raw = json.dumps(manifest, ensure_ascii=False)
            db.execute("INSERT INTO folder_entries VALUES (?,?,?,?,?)",
                       (str(path), str(candidate), manifest["id"], manifest["slug"], raw))
            item = {"path": str(candidate), "slug": manifest["slug"], "format_version": manifest["format_version"]}
            target = "already_registered" if previous.get(str(candidate)) == (
                manifest["id"], manifest["slug"], raw) else "added"
            result[target].append(item)
        db.commit()
    result["active"] = registry.active_paths()
    return result
