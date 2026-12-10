"""Persistent, optional VLF lookup accelerators. No canonical data changes."""
import unicodedata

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
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vlf_spell_words'").fetchone() is not None

def build_indexes(db, cancel=None):
    from .core import check_cancel
    # Avoid executescript: keep callers' transactions intact.
    for sql in (
        "DROP TABLE IF EXISTS vlf_spell_grams",
        "DROP TABLE IF EXISTS vlf_spell_words",
        "DROP TABLE IF EXISTS vlf_tabs",
        "CREATE TABLE vlf_spell_words(id INTEGER PRIMARY KEY, normalized TEXT NOT NULL UNIQUE, folded TEXT NOT NULL, size INTEGER NOT NULL)",
        "CREATE TABLE vlf_spell_grams(gram TEXT NOT NULL, word_id INTEGER NOT NULL, PRIMARY KEY(gram,word_id)) WITHOUT ROWID",
        "CREATE TABLE vlf_tabs(entry_id INTEGER PRIMARY KEY, tab TEXT NOT NULL, normalized TEXT NOT NULL, lemma TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS vlf_entry_order ON entries(normalized,lemma,id)"
    ):
        db.execute(sql)
    for i, (word,) in enumerate(db.execute("SELECT DISTINCT normalized FROM entries"), 1):
        check_cancel(cancel)
        key = fold(word)
        # Longer headwords never qualify for the bounded spelling algorithm.
        if not 1 <= len(key) <= 82:
            continue
        db.execute("INSERT INTO vlf_spell_words VALUES (?,?,?,?)", (i, word, key, len(key)))
        db.executemany("INSERT INTO vlf_spell_grams VALUES (?,?)", ((g,i) for g in sorted(grams(key))))
    for rowid, lemma, normalized in db.execute("SELECT id,lemma,normalized FROM entries"):
        check_cancel(cancel)
        letter = tab(lemma)
        if letter is not None:
            db.execute("INSERT INTO vlf_tabs VALUES (?,?,?,?)", (rowid,letter,normalized,lemma))
    db.execute("CREATE INDEX vlf_spell_size ON vlf_spell_words(size,folded)")
    db.execute("CREATE INDEX vlf_tab_order ON vlf_tabs(tab,normalized,lemma,entry_id)")
    db.execute("INSERT OR REPLACE INTO metadata VALUES ('lookup_indexes','1')")
    return db.execute("SELECT count(*) FROM vlf_spell_words").fetchone()[0]
