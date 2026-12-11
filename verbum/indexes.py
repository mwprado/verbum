"""Persistent VLF lookup indexes; no changes to canonical entries or resources."""
import unicodedata
import sqlite3
from pathlib import Path
from contextlib import closing

def fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.casefold())
                   if not unicodedata.combining(c))

def grams(text):
    return {text[i:i+2] for i in range(len(text)-1)}

def tab(text):
    key = unicodedata.normalize("NFC", text).casefold().strip()
    if not key:
        return None
    first = key[0]
    if first.isdigit() or not first.isalpha():
        return "#"
    base = fold(first)
    return base.upper() if len(base) == 1 and "a" <= base <= "z" else None

def has_indexes(db):
    required = {"vlf_spell_words", "vlf_spell_grams", "vlf_tabs", "vlf_spell_size", "vlf_tab_order", "vlf_entry_order"}
    objects = {name: owner for name, owner in db.execute(
        "SELECT name,tbl_name FROM sqlite_master WHERE name LIKE 'vlf_%'")}
    return required.issubset(objects) and objects["vlf_entry_order"] == "entries"

def require_indexes(db):
    if not has_indexes(db):
        raise ValueError("Índices VLF ausentes ou desatualizados. Use Reconstruir índices nas Preferências.")

def build_indexes(db, cancel=None):
    from .core import check_cancel
    # Avoid executescript: keep callers' transactions intact.
    for sql in (
        "DROP TABLE IF EXISTS vlf_spell_grams",
        "DROP TABLE IF EXISTS vlf_spell_words",
        "DROP TABLE IF EXISTS vlf_tabs",
        "DROP INDEX IF EXISTS vlf_entry_order",
        "CREATE TABLE vlf_spell_words(id INTEGER PRIMARY KEY, normalized TEXT NOT NULL UNIQUE, folded TEXT NOT NULL, size INTEGER NOT NULL)",
        "CREATE TABLE vlf_spell_grams(gram TEXT NOT NULL, word_id INTEGER NOT NULL, PRIMARY KEY(gram,word_id)) WITHOUT ROWID",
        "CREATE TABLE vlf_tabs(entry_id INTEGER PRIMARY KEY, tab TEXT NOT NULL, normalized TEXT NOT NULL, lemma TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS entries_normalized ON entries(normalized)",
        "CREATE INDEX vlf_entry_order ON entries(normalized,lemma,id)"
    ):
        db.execute(sql)
    words, bigrams = [], []
    def flush():
        db.executemany("INSERT INTO vlf_spell_words VALUES (?,?,?,?)", words)
        db.executemany("INSERT INTO vlf_spell_grams VALUES (?,?)", bigrams)
        words.clear()
        bigrams.clear()
    for i, (word,) in enumerate(db.execute("SELECT DISTINCT normalized FROM entries"), 1):
        check_cancel(cancel)
        key = fold(word)
        if not 1 <= len(key) <= 82:
            continue
        words.append((i, word, key, len(key)))
        bigrams.extend((g,i) for g in sorted(grams(key)))
        if len(words) >= 2048 or len(bigrams) >= 32768:
            flush()
    flush()
    tabs = []
    for rowid, lemma, normalized in db.execute("SELECT id,lemma,normalized FROM entries"):
        check_cancel(cancel)
        letter = tab(lemma)
        if letter is not None:
            tabs.append((rowid,letter,normalized,lemma))
        if len(tabs) >= 4096:
            db.executemany("INSERT INTO vlf_tabs VALUES (?,?,?,?)", tabs)
            tabs.clear()
    db.executemany("INSERT INTO vlf_tabs VALUES (?,?,?,?)", tabs)
    db.execute("CREATE INDEX vlf_spell_size ON vlf_spell_words(size,folded)")
    db.execute("CREATE INDEX vlf_tab_order ON vlf_tabs(tab,normalized,lemma,entry_id)")
    db.execute("INSERT OR REPLACE INTO metadata VALUES ('lookup_indexes','1')")
    return db.execute("SELECT count(*) FROM vlf_spell_words").fetchone()[0]

def rebuild_search_index(db, cancel=None):
    from .core import check_cancel
    from .tei_reader import parse_entry
    db.execute("DROP TABLE IF EXISTS search_index")
    db.execute("CREATE VIRTUAL TABLE search_index USING fts5(lemma,body,tokenize='unicode61 remove_diacritics 0')")
    batch = []
    for rowid, lemma, xml in db.execute("SELECT id,lemma,xml FROM entries ORDER BY id"):
        check_cancel(cancel)
        root = parse_entry(xml)
        batch.append((rowid,lemma," ".join(root.itertext())))
        if len(batch) >= 1024:
            db.executemany("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",batch)
            batch.clear()
    db.executemany("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",batch)
    if db.execute("SELECT count(*) FROM search_index").fetchone()[0] != db.execute("SELECT count(*) FROM entries").fetchone()[0]:
        raise ValueError("Índice de texto incompleto")

def rebuild_file(path, cancel=None):
    """Explicit maintenance of a VLF3 file, atomic per dictionary."""
    from .core import check_cancel
    path = Path(path).expanduser().resolve()
    check_cancel(cancel)
    with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True)) as db:
        if cancel is not None:
            db.set_progress_handler(lambda: int(cancel.is_set()), 1000)
        try:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] != 3:
                raise ValueError("Somente VLF 3 pode ser atualizado.")
            count = build_indexes(db, cancel)
            rebuild_search_index(db, cancel)
            check_cancel(cancel)
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Falha de integridade VLF")
            check_cancel(cancel)
            db.commit()
            return count
        except sqlite3.OperationalError:
            check_cancel(cancel)
            raise
        finally:
            db.set_progress_handler(None, 0)
            if db.in_transaction:
                db.rollback()
