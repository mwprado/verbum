"""Compile the original coded Houaiss PKLZ directly to VLF3 (TEI P5)."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path

from lxml import etree as ET

from .core import manifest_info, normalize
from .importers import _load_legacy_pickle, _clean_houaiss_markup
from .tei import NS, XML, Q, TEI_VERSION, node, xml_string, tei_document

SENSE = re.compile(r"^-(\d+(?:\.\d+)*)$")
HOMOGRAPH = re.compile(r"^n(\d+)$")
LAYOUT = re.compile(r"^#(?:\\+sp\d+)?$")
LABELS = {"T": "dom", "R": "geo", "r": "geo", "D": "figurative",
          "U": "reg", "I": "time", "E": "freq"}
NOTES = {"0": "grammar", "1": "grammar", "2": "usage", "!": "usage",
         "6": "homonymy", "7": "homophony", "O": "word-formation",
         "9": "related", "c": "cross-reference"}
# The source uses both header-level and sense-level labels.
# Keep abbreviations verbatim (no guessed expansion).
RELATIONS = {"3": "synonyms", "4": "antonyms", "5": "derived"}
UNKNOWN = {"S", "L", "P", "V", "M", "t", "a", "Q", "q"}


def clean(value):
    return _clean_houaiss_markup(value).strip()


def parse_block(lemma, raw, rowid):
    entry = ET.Element(Q("entry"), nsmap={None: NS})
    entry.set("{%s}id" % XML, "e" + str(rowid))
    entry.set("{%s}lang" % XML, "pt-br")
    form = node(entry, "form", type="lemma")
    node(form, "orth", lemma)
    scope, current = entry, None
    numbered = {}
    pending = []
    issues = []
    counts = Counter()
    lines = raw.splitlines()
    def emit(parent, code, value):
        if not value:
            return
        if code in ("C", "v"):
            node(node(parent, "gramGrp"), "pos", value)
        elif code in LABELS:
            node(parent, "usg", value, type=LABELS[code])
        elif code == "d":
            node(parent, "date", value)
        elif code in ("o", "p"):
            # Source pronunciation notation, not necessarily IPA.
            node(form if parent is entry else parent, "pron" if parent is entry else "note",
                 value, **({} if parent is entry else {"type": "pronunciation"}))
        elif code == "&":
            node(parent, "etym", value)
        elif code in RELATIONS:
            node(node(parent, "xr", type=RELATIONS[code]), "ref", value)
        elif code in NOTES:
            node(parent, "note", value, type=NOTES[code])
        else:
            issues.append({"code": code, "text": value})
    def target():
        return current if current is not None else scope
    def flush(parent):
        for code, value in pending:
            emit(parent, code, value)
        pending.clear()
    def implicit():
        nonlocal current
        if current is None:
            current = node(scope, "sense")
            counts["implicit_senses"] += 1
        return current
    for line_no, original in enumerate(lines, 1):
        line = original.strip()
        if not line:
            continue
        code = line[0]
        counts["source_lines"] += 1
        counts["code_" + code] += 1
        hom = HOMOGRAPH.fullmatch(line)
        match = SENSE.fullmatch(line)
        if hom and scope is entry and current is None:
            entry.set("n", hom.group(1))
            continue
        if match:
            number = match.group(1)
            parent_number = number.rpartition(".")[0]
            parent = numbered.get(parent_number, scope)
            if parent_number and parent is scope:
                issues.append({"line": line_no, "code": "missing-parent", "text": number})
            current = node(parent, "sense", n=number)
            numbered[number] = current
            flush(current)
            counts["numbered_senses"] += 1
            continue
        if code == "#":
            if LAYOUT.fullmatch(line):
                counts["layout_controls"] += 1
                continue
            flush(target())
            phrase = clean(line[1:])
            if not phrase:
                issues.append({"line": line_no, "code": "#", "text": line})
                continue
            scope = node(entry, "re", type="phrase")
            node(node(scope, "form", type="lemma"), "orth", phrase)
            current = None
            numbered = {}
            counts["phrases"] += 1
            continue
        value = clean(line[1:])
        if code in ("C", "v", "T", "R", "r", "D", "U", "I", "E", "d"):
            # Labels can precede a numbered sense or occur inside it.
            # A following numbered marker owns immediately preceding labels;
            # initial entry metadata stays attached to the entry.
            if current is None:
                emit(scope, code, value)
            else:
                pending.append((code, value))
            continue
        if code in (":", "<"):
            parent = implicit()
            flush(parent)
            if value:
                if code == ":":
                    node(parent, "def", value)
                    counts["definitions"] += 1
                else:
                    # Preserve the source's complete example line and punctuation.
                    node(node(parent, "cit", type="example"), "quote", value)
                    counts["example_lines"] += 1
            continue
        if code in ("&", "3", "4", "5", "0", "1", "2", "6", "7", "O", "9"):
            flush(target())
            # End-of-entry etymology, paradigms and lexical relations belong
            # to the headword rather than the last locution.
            emit(entry, code, value)
        elif code in ("!", "c"):
            flush(target())
            emit(target(), code, value)
        elif code in ("o", "p"):
            flush(target())
            emit(entry if current is None and scope is entry else target(), code, value)
        elif code in UNKNOWN or not match:
            flush(target())
            issues.append({"line": line_no, "code": code, "text": line})
            if code == "Q":
                counts["image_references"] += 1
            if code == "q" and value:
                node(entry, "note", value, type="illustration-caption")
    flush(target())
    if len(entry) == 1:
        # A metadata-only record is not silently discarded.
        counts["metadata_only"] += 1
    return entry, counts, issues


def compile_houaiss(source, output, schema=None):
    source = Path(source).expanduser().resolve()
    output = Path(output).expanduser().resolve()
    if not source.is_file():
        raise ValueError("Fonte Houaiss não encontrada")
    output.mkdir(parents=True, exist_ok=True)
    manifest = manifest_info({"title": "Houaiss", "display_name": "Houaiss",
        "language": "pt-br", "origin": "houaiss", "function": "general",
        "license": "unverified", "source_path": str(source),
        "source_format": "pickle-houaiss-coded",
        "capabilities": ["definitions", "examples", "grammar", "etymology", "phrases"]})
    manifest.update(format_version=3, tei_version=TEI_VERSION,
                    validation="relaxng-per-entry" if schema else "not-validated")
    target = output / (manifest["slug"] + ".vlf")
    if target.exists():
        raise ValueError("Arquivo de destino já existe: " + str(target))
    original = _load_legacy_pickle(source)
    if not isinstance(original, dict) or not original:
        raise ValueError("Esperado mapa de lemas Houaiss")
    for lemma, record in original.items():
        if (not isinstance(lemma, str) or not lemma.strip() or not isinstance(record, dict)
                or not isinstance(record.get("descricao"), str)
                or not isinstance(record.get("outras_entradas", []), list)
                or any(not isinstance(v, str) for v in record.get("outras_entradas", []))):
            raise ValueError("Estrutura Houaiss inesperada: " + repr(lemma))
    doc, header, body = tei_document(manifest)
    validator = None
    schema_hash = ""
    if schema:
        schema_path = Path(schema)
        validator = ET.RelaxNG(ET.parse(str(schema_path), ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)))
        schema_hash = hashlib.sha256(schema_path.read_bytes()).hexdigest()
    fd, name = tempfile.mkstemp(dir=output, suffix=".tmp")
    os.close(fd)
    temp = Path(name)
    counts = Counter()
    review_codes = Counter()
    rowid = 0
    try:
        with closing(sqlite3.connect(temp)) as db:
            db.executescript("""
                PRAGMA user_version=3;
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE entries(id INTEGER PRIMARY KEY,lemma TEXT NOT NULL,normalized TEXT NOT NULL,language TEXT NOT NULL,xml TEXT NOT NULL);
                CREATE TABLE resources(sha256 TEXT PRIMARY KEY,mime TEXT NOT NULL,content BLOB NOT NULL);
                CREATE TABLE source_records(id INTEGER PRIMARY KEY,lemma TEXT NOT NULL,normalized TEXT NOT NULL,language TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL);
                CREATE TABLE lexical_review(entry_id INTEGER PRIMARY KEY,details TEXT NOT NULL);
                CREATE VIRTUAL TABLE search_index USING fts5(lemma,body,tokenize='unicode61 remove_diacritics 0');
            """)
            for lemma, record in original.items():
                blocks = [record["descricao"], *record.get("outras_entradas", [])]
                for index, raw in enumerate(blocks):
                    rowid += 1
                    entry, stats, issues = parse_block(lemma, raw, rowid)
                    counts.update(stats)
                    if index:
                        counts["additional_entries"] += 1
                    if validator is not None:
                        body.append(entry)
                        if not validator.validate(doc):
                            raise ValueError("TEI inválido para " + repr(lemma) + ": " + str(validator.error_log.last_error))
                        body.remove(entry)
                    normalized = normalize(lemma)
                    db.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (rowid, lemma, normalized, "pt-br", xml_string(entry)))
                    db.execute("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",
                               (rowid, lemma, " ".join(entry.itertext())))
                    # Each original block remains byte-for-byte equivalent
                    # as Unicode. No source line is discarded.
                    payload = {"lemma": lemma, "descricao": raw, "source_block": index}
                    if index == 0:
                        payload["original_record"] = record
                    db.execute("INSERT INTO source_records VALUES (?,?,?,?,?,?)",
                               (rowid, lemma, normalized, "pt-br", json.dumps(payload, ensure_ascii=False), "converted"))
                    if issues:
                        counts["review_entries"] += 1
                        review_codes.update(issue["code"] for issue in issues)
                        db.execute("INSERT INTO lexical_review VALUES (?,?)", (rowid, json.dumps(issues, ensure_ascii=False)))
            db.execute("CREATE INDEX entries_normalized ON entries(normalized)")
            if rowid != len(original) + counts["additional_entries"]:
                raise ValueError("Quantidade de blocos não preservada")
            report = {"keys": len(original), "entries": rowid, "resources": 0,
                      "counts": dict(counts), "review_codes": dict(review_codes)}
            data = {"manifest": json.dumps(manifest, ensure_ascii=False),
                    "source_manifest": json.dumps({"path": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}, ensure_ascii=False),
                    "tei_header": xml_string(header), "tei_schema_sha256": schema_hash,
                    "migration_report": json.dumps(report, ensure_ascii=False)}
            db.executemany("INSERT INTO metadata VALUES (?,?)", data.items())
            from .indexes import build_indexes
            build_indexes(db)
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Falha de integridade")
            if db.execute("SELECT count(*) FROM search_index").fetchone()[0] != rowid:
                raise ValueError("Índice incompleto")
        os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return dict(report, path=str(target), dictionary=manifest["slug"],
                validation=manifest["validation"], activated=False)
