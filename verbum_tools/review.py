"""Local review queue and LLM export for compiled VLF3, never edit originals."""
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from verbum.core import connect_read, normalize
from verbum.folders import inspect_vlf
from verbum.tei_reader import parse_entry, entry_view, XML, Q

def digest(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

def table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None

def open_manifest(path):
    m = inspect_vlf(path)
    if m.get("format_version") != 3:
        raise ValueError("A revisão exige VLF3")
    return m

@contextmanager
def staged_output(path):
    path = Path(path).expanduser().resolve()
    if path.exists():
        raise ValueError("Destino já existe: " + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    try:
        yield temp
        with temp.open("rb") as stream:
            os.fsync(stream.fileno())
        os.link(temp, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        temp.unlink(missing_ok=True)

def json_line(stream, data):
    stream.write(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n")

def review_state(db, rowid, raw):
    if table(db, "entry_review"):
        row = db.execute("SELECT decision,xml_sha256 FROM entry_review WHERE entry_id=?", (rowid,)).fetchone()
        if row and row[1] == digest(raw):
            return row[0]
    if table(db, "lexical_review") and db.execute("SELECT 1 FROM lexical_review WHERE entry_id=?", (rowid,)).fetchone():
        return "needs-review"
    return "unreviewed"

def source_details(db, rowid):
    flags = {}
    if table(db, "lexical_review"):
        row = db.execute("SELECT details FROM lexical_review WHERE entry_id=?", (rowid,)).fetchone()
        if row:
            flags = json.loads(row[0])
    # Derived multilingual views refer to an original concept via source_id.
    # Use that mapping only when explicitly recorded. For ordinary one-to-one
    # VLF records, the canonical and source row IDs coincide.
    sid = flags.get("source_id", rowid) if isinstance(flags, dict) else rowid
    original = None
    if table(db, "source_records"):
        row = db.execute("SELECT payload FROM source_records WHERE id=?", (sid,)).fetchone()
        if row:
            original = json.loads(row[0])
    return sid, flags, original

def review_queue(source, output, limit=100, after_id=0):
    if limit < 1 or after_id < 0:
        raise ValueError("Limite e cursor inválidos")
    manifest = open_manifest(source)
    count, last = 0, after_id
    with closing(connect_read(source)) as db, staged_output(output) as temp:
        db.execute("BEGIN")
        with temp.open("w", encoding="utf-8") as stream:
            for rowid, lemma, lang, raw in db.execute(
                    "SELECT id,lemma,language,xml FROM entries WHERE id>? ORDER BY id", (after_id,)):
                state = review_state(db, rowid, raw)
                if state in ("approved", "rejected"):
                    continue
                sid, flags, original = source_details(db, rowid)
                json_line(stream, {"dictionary_id": manifest["id"], "dictionary": manifest["slug"],
                                   "entry_id": rowid, "source_id": sid, "lemma": lemma, "language": lang,
                                   "xml_sha256": digest(raw), "status": state, "xml": raw,
                                   "source_record": original, "flags": flags,
                                   "decision": None, "reviewer": "", "evidence": "", "revised_xml": None})
                count += 1
                last = rowid
                if count == limit:
                    break
    return {"path": str(output), "queued": count, "after_id": last, "dictionary": manifest["slug"]}

def resource_links(root):
    # Never let a textual review lose audio/illustration associations or
    # introduce a resource reference not present in the original entry.
    return sorted((node.tag, node.get("url", ""), node.get("mimeType", ""))
                  for node in root.iter() if node.tag in (Q("media"), Q("graphic")))

def apply_reviews(source, reviews, output):
    manifest = open_manifest(source)
    pending = []
    seen = set()
    with Path(reviews).expanduser().open(encoding="utf-8") as stream:
        for lineno, line in enumerate(stream, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            decision = record.get("decision")
            if decision is None:
                continue
            if decision not in ("approved", "rejected"):
                raise ValueError("Decisão inválida na linha " + str(lineno))
            rowid = record.get("entry_id")
            if type(rowid) is not int or rowid < 1 or rowid in seen:
                raise ValueError("ID repetido ou inválido na linha " + str(lineno))
            if record.get("dictionary_id") != manifest["id"]:
                raise ValueError("Revisão pertence a outra base")
            if not all(isinstance(record.get(key), str) and record[key].strip() for key in ("reviewer", "evidence")):
                raise ValueError("Informe revisor e evidência para cada decisão")
            if decision == "rejected" and record.get("revised_xml") is not None:
                raise ValueError("Rejeição não pode alterar o XML")
            pending.append(record)
            seen.add(rowid)
    if not pending:
        raise ValueError("Nenhuma decisão explícita de revisão")
    edited = 0
    with staged_output(output) as temp:
        with closing(connect_read(source)) as src, closing(sqlite3.connect(temp)) as db:
            src.backup(db)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS entry_review(entry_id INTEGER PRIMARY KEY,decision TEXT NOT NULL,xml_sha256 TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS review_history(id INTEGER PRIMARY KEY,entry_id INTEGER NOT NULL,
                    decision TEXT NOT NULL,reviewer TEXT NOT NULL,evidence TEXT NOT NULL,
                    created_at TEXT NOT NULL,previous_xml TEXT NOT NULL,xml_sha256 TEXT NOT NULL);
            """)
            for record in pending:
                rowid = record["entry_id"]
                row = db.execute("SELECT lemma,language,xml FROM entries WHERE id=?", (rowid,)).fetchone()
                if not row or digest(row[2]) != record.get("xml_sha256"):
                    raise ValueError("Revisão desatualizada ou ID ausente: " + str(rowid))
                lemma, lang, raw = row
                revised = record.get("revised_xml")
                if revised is not None and not isinstance(revised, str):
                    raise ValueError("revised_xml deve ser texto")
                new = raw if revised is None else revised
                old_root, root = parse_entry(raw), parse_entry(new)
                if root.get("{%s}id" % XML) != old_root.get("{%s}id" % XML) or root.get("{%s}lang" % XML) != old_root.get("{%s}lang" % XML):
                    raise ValueError("A revisão não pode alterar ID ou idioma")
                if resource_links(root) != resource_links(old_root):
                    raise ValueError("A revisão textual não pode alterar referências de mídia")
                # Reader contract checks that a lexical form still exists.
                new_lemma = entry_view(new)["lemma"]
                if not new_lemma.strip():
                    raise ValueError("Lema vazio")
                if raw != new:
                    db.execute("UPDATE entries SET lemma=?,normalized=?,xml=? WHERE id=?",
                               (new_lemma, normalize(new_lemma), new, rowid))
                    db.execute("DELETE FROM search_index WHERE rowid=?", (rowid,))
                    db.execute("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",
                               (rowid, new_lemma, " ".join(root.itertext())))
                    edited += 1
                sha = digest(new)
                db.execute("INSERT OR REPLACE INTO entry_review VALUES (?,?,?)",
                           (rowid, record["decision"], sha))
                db.execute("INSERT INTO review_history(entry_id,decision,reviewer,evidence,created_at,previous_xml,xml_sha256) VALUES (?,?,?,?,?,?,?)",
                           (rowid, record["decision"], record["reviewer"], record["evidence"],
                            datetime.now(timezone.utc).isoformat(), raw, sha))
            m = dict(manifest)
            m["entry_review"] = "partial"
            if edited:
                m["validation"] = "not-validated"
                db.execute("INSERT OR REPLACE INTO metadata VALUES ('tei_schema_sha256','')")
            db.execute("UPDATE metadata SET value=? WHERE key='manifest'", (json.dumps(m, ensure_ascii=False),))
            if edited:
                from verbum.indexes import build_indexes
                build_indexes(db)
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Falha de integridade")
            if db.execute("SELECT count(*) FROM entries").fetchone()[0] != db.execute("SELECT count(*) FROM search_index").fetchone()[0]:
                raise ValueError("Índice FTS incompleto")
    return {"path": str(output), "decisions": len(pending), "edited": edited, "activated": False}

def export_llm(source, output, include_unreviewed=False):
    manifest = open_manifest(source)
    counts = {"approved": 0, "unreviewed": 0, "needs-review": 0, "rejected": 0}
    exported = 0
    with closing(connect_read(source)) as db, staged_output(output) as temp:
        db.execute("BEGIN")
        with temp.open("w", encoding="utf-8") as stream:
            for rowid, lemma, lang, raw in db.execute("SELECT id,lemma,language,xml FROM entries ORDER BY id"):
                state = review_state(db, rowid, raw)
                counts[state] += 1
                if state == "rejected" or (state != "approved" and not include_unreviewed):
                    continue
                root = parse_entry(raw)
                # Preserve canonical hierarchy and language-marked translations.
                # The text field is intended for indexing, not a replacement
                # for the canonical TEI or a fabricated instruction dataset.
                json_line(stream, {"schema": "verbum.lexical.v1", "dictionary": manifest["slug"],
                    "dictionary_id": manifest["id"], "title": manifest["title"],
                    "entry_id": rowid, "lemma": lemma, "language": lang, "review_status": state,
                    "tei_validation": manifest.get("validation", "not-validated"),
                    "license": manifest.get("license"), "redistributable": manifest.get("distribution", {}).get("redistributable", False),
                    "xml_sha256": digest(raw), "text": " ".join(" ".join(root.itertext()).split()), "tei": raw})
                exported += 1
    return {"path": str(output), "exported": exported, "quality": counts, "includes_unreviewed": include_unreviewed}
