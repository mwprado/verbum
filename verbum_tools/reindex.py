"""Rebuild lookup and text indexes of VLF3 without recompilation."""
import sqlite3
from contextlib import closing
from pathlib import Path
from verbum.core import connect_read
from verbum.folders import inspect_vlf
from verbum.indexes import build_indexes, rebuild_file, rebuild_search_index
from .review import staged_output

def reindex(source, output=None):
    source = Path(source).expanduser().resolve()
    manifest = inspect_vlf(source)
    if manifest["format_version"] != 3:
        raise ValueError("Somente VLF 3 pode ser reindexado.")
    if output is None:
        count = rebuild_file(source)
        target = source
    else:
        target = Path(output).expanduser().resolve()
        with staged_output(target) as temp:
            with closing(connect_read(source)) as src, closing(sqlite3.connect(temp)) as db:
                src.backup(db)
                db.execute("BEGIN IMMEDIATE")
                count = build_indexes(db)
                rebuild_search_index(db)
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("Falha de integridade")
                db.commit()
    return {"path":str(target),"dictionary":manifest["slug"],"indexed_words":count,"format_version":manifest["format_version"]}
