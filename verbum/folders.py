"""Register compiled dictionaries in place. Never write to external VLF files."""
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .core import connect_read, manifest_info


def inspect_vlf(path):
    with closing(connect_read(path)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (2, 3):
            raise ValueError("Versão VLF não suportada: " + str(version))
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
        column = "xml" if version == 3 else "payload"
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


def scan_folder(registry, folder):
    path = Path(folder).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("Pasta não encontrada: " + str(path))
    result = {"folder": str(path), "added": [], "already_registered": [], "conflicts": [], "errors": []}
    def walk_error(exc):
        result["errors"].append({"path": str(exc.filename), "error": str(exc)})
    candidates = []
    for directory, dirs, files in os.walk(path, followlinks=False, onerror=walk_error):
        dirs[:] = sorted(d for d in dirs if not Path(directory, d).is_symlink())
        candidates.extend(Path(directory, name) for name in sorted(files)
                          if name.lower().endswith(".vlf") and not Path(directory, name).is_symlink())
    with closing(sqlite3.connect(registry.path)) as db:
        db.execute("INSERT OR IGNORE INTO dictionary_folders VALUES (?)", (str(path),))
        db.commit()
    for candidate in candidates:
        try:
            manifest = inspect_vlf(candidate)
            with closing(sqlite3.connect(registry.path)) as db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM dictionary_folders WHERE path=?", (str(path),)).fetchone():
                    raise ValueError("Pasta removida durante a leitura")
                existing = db.execute("SELECT id,slug,path FROM dictionaries WHERE id=? OR slug=? OR path=?",
                                      (manifest["id"], manifest["slug"], str(candidate))).fetchall()
                if existing:
                    item = {"path": str(candidate), "slug": manifest["slug"],
                            "registered_paths": [row[2] for row in existing]}
                    if len(existing) == 1 and existing[0] == (manifest["id"], manifest["slug"], str(candidate)):
                        result["already_registered"].append(item)
                    else:
                        result["conflicts"].append(item)
                    continue
                db.execute("INSERT INTO dictionaries VALUES (?,?,?,?)",
                           (manifest["id"], manifest["slug"], str(candidate), json.dumps(manifest, ensure_ascii=False)))
                db.execute("INSERT INTO external_dictionaries VALUES (?,?)", (manifest["id"], str(path)))
                db.commit()
                result["added"].append({"path": str(candidate), "slug": manifest["slug"],
                                        "format_version": manifest["format_version"]})
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            result["errors"].append({"path": str(candidate), "error": str(exc)})
    return result
