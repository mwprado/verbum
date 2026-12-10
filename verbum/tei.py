"""Non-destructive staging conversion from VLF 2 to TEI P5."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from lxml import etree as ET

from .bgl import plain_text
from .core import connect_read, normalize
from .importers import (
    _structure_legacy_definition, _is_luft_regency_container,
    _luft_regency_entries, _luft_kind, _load_legacy_pickle,
)
from .taxonomy import category_for, display_name_override, language_tag
from .luft import structure as structure_luft, vocabulary as luft_vocabulary

NS = "http://www.tei-c.org/ns/1.0"
XML = "http://www.w3.org/XML/1998/namespace"
TEI_VERSION = "4.12.0"
Q = lambda name: "{%s}%s" % (NS, name)
_CONTROL = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_WI = re.compile(r'\$WI_SOURCE:\s*"([^"]+)"', re.I)
_SECTION = re.compile(r"^###\s*Glossary section:", re.I)
_CONJ = re.compile(r"Para conjuga(?:ç|c)(?:ã|a)o verbal clique aqui", re.I)
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_NEW_SCHEMA = """
CREATE TABLE entries(id INTEGER PRIMARY KEY,lemma TEXT NOT NULL,
 normalized TEXT NOT NULL,language TEXT NOT NULL,xml TEXT NOT NULL);
CREATE INDEX entries_normalized ON entries(normalized);
CREATE VIRTUAL TABLE search_index USING fts5(lemma,body,tokenize='unicode61 remove_diacritics 0');
"""


def text(value):
    return _CONTROL.sub("\ufffd", str(value))


def node(parent, tag, value=None, **attrs):
    element = ET.SubElement(parent, Q(tag), {k: text(v) for k, v in attrs.items()})
    if value is not None:
        element.text = text(value)
    return element


def strings(value):
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str) and v.strip()]
    return []


def xml_string(element):
    return ET.tostring(element, encoding="unicode")


def recover_lemma(lemma, payload):
    """Recover explicit source markers. Unresolved records remain in source_records."""
    source = payload.get("descricao") or payload.get("definition") or ""
    if _SECTION.match(lemma):
        match = _WI.search(source) if isinstance(source, str) else None
        if not match:
            return None, payload
        head = plain_text(match.group(1)).strip().lstrip("→ ").strip()
        if not head:
            return None, payload
        payload = dict(payload, descricao=source[match.end():].strip())
        return head, payload
    if lemma.upper().startswith("$WI_SOURCE:"):
        match = _WI.match(lemma)
        if not match:
            return None, payload
        head = plain_text(match.group(1)).strip().lstrip("→ ").strip()
        return head or None, payload
    return lemma, payload


def prepare_payload(payload):
    """Recover the lexical text before the conjugation block, not its HTML UI."""
    p = dict(payload)
    from .houaiss import structure_apple
    # Old VLF2 records contain the original Apple fields alongside the
    # flattened definition. Prefer those fields, never the flattened dump.
    apple = structure_apple(p, p.get("lemma", "") or p.get("titulo", ""))
    if apple is not None:
        return apple
    from .phonetic import structure_phonetic
    phonetic = structure_phonetic(p, p.get("lemma", ""))
    if phonetic is not None:
        if isinstance(p.get("homograph"), int):
            phonetic["homograph"] = p["homograph"]
        return phonetic
    description = p.get("descricao")
    if not isinstance(description, str) or not description.strip():
        description = None
    if description:
        split = _CONJ.split(description, maxsplit=1)
        if len(split) == 2:
            p["conjugation_text"] = split[1].strip()
        # Reparse the lexical portion when the old importer flattened a
        # conjugation into a sense. Original JSON is kept independently.
        if len(split) == 2 or not p.get("senses"):
            lexical = dict(p, definition=split[0].strip())
            for k in ("senses", "legacy_tail", "legacy_entries", "definitions"):
                lexical.pop(k, None)
            p = _structure_legacy_definition(lexical)
    elif not any(p.get(k) for k in ("senses", "definition", "definitions")):
        original = p.get("definicao_html")
        if isinstance(original, str):
            p["definition"] = plain_text(original)
    return p


def tei_document(manifest):
    doc = ET.Element(Q("TEI"), nsmap={None: NS})
    header = node(doc, "teiHeader")
    fd = node(header, "fileDesc")
    ts = node(fd, "titleStmt")
    node(ts, "title", manifest["title"])
    for author in strings(manifest.get("author")):
        node(ts, "author", author)
    ps = node(fd, "publicationStmt")
    node(ps, "p", "Local VLF conversion. Source license: " + str(manifest.get("license", "unspecified")))
    sd = node(fd, "sourceDesc")
    node(sd, "p", manifest.get("edition_title") or manifest["title"])
    body = node(node(doc, "text"), "body")
    return doc, header, body


def entry_xml(entry_id, lemma, lang, payload, resource_mime):
    p = prepare_payload(payload)
    entry = ET.Element(Q("entry"), nsmap={None: NS})
    entry.set("{%s}id" % XML, "e" + str(entry_id))
    entry.set("{%s}lang" % XML, lang)
    form = node(entry, "form", type="lemma")
    node(form, "orth", lemma)
    for syllable in strings(p.get("syllabification") or p.get("syllables") or p.get("silabacao")):
        node(form, "hyph", syllable)
    for pronunciation in strings(p.get("phonetics") or p.get("phonetic") or p.get("pronunciation")):
        node(form, "pron", pronunciation)
    for value in strings(p.get("regional_variety")):
        node(form, "usg", value, type="geo")
    for value in strings(p.get("stressed_syllable")):
        node(entry, "note", value, type="stress")
    for variant in strings(p.get("variants")):
        node(node(entry, "form", type="variant"), "orth", variant)
    grammar = p.get("grammar")
    if isinstance(grammar, dict):
        group = node(entry, "gramGrp")
        for key, tag in (("pos", "pos"), ("gender", "gen"), ("number", "number")):
            for value in strings(grammar.get(key)):
                node(group, tag, value)
        for value in strings(grammar.get("notes")):
            node(group, "gram", value, type="note")
        if not len(group):
            entry.remove(group)
    for value in strings(p.get("etymology")):
        node(entry, "etym", value)
    if isinstance(p.get("homograph"), int):
        entry.set("n", str(p["homograph"]))
    refs = p.get("media", [])
    if not isinstance(refs, list):
        refs = []
    used = set()
    referenced = set()

    def resource(parent, index, *, picture=False, fullsize=False):
        if not isinstance(index, int) or not 0 <= index < len(refs):
            return
        ref = refs[index]
        if not isinstance(ref, dict):
            return
        key = "fullsize_sha256" if fullsize else "sha256"
        digest = ref.get(key)
        if not isinstance(digest, str) or not _SHA.fullmatch(digest):
            node(parent, "note", str(ref.get("name") or "Resource") + ": not embedded", type="unavailable-resource")
            return
        mime = resource_mime.get(digest)
        if not mime:
            raise ValueError("Referenced resource absent: " + digest)
        tag = "graphic" if mime.startswith("image/") else "media"
        if picture and tag != "graphic":
            raise ValueError("Image reference has non-image MIME: " + digest)
        node(parent, tag, url="resources/" + digest, mimeType=mime)
        referenced.add(digest)

    def audio_indices(parent, indices):
        if not isinstance(indices, list):
            return
        for index in indices:
            if isinstance(index, int) and 0 <= index < len(refs) and isinstance(refs[index], dict) and refs[index].get("type") == "audio":
                resource(parent, index)
                used.add(index)

    indices = p.get("pronunciation_indices")
    if not isinstance(indices, list):
        indices = [i for i, ref in enumerate(refs) if isinstance(ref, dict) and ref.get("archive") in ("gb_hwd_pron", "us_hwd_pron")]
    for index in indices:
        if not isinstance(index, int) or not 0 <= index < len(refs) or not isinstance(refs[index], dict):
            continue
        pron = node(form, "pron")
        archive = refs[index].get("archive")
        if archive in ("gb_hwd_pron", "us_hwd_pron"):
            pron.set("{%s}lang" % XML, "en-GB" if archive == "gb_hwd_pron" else "en-US")
        audio_indices(pron, [index])

    def examples(parent, details, fallback):
        if not isinstance(details, list):
            details = [{"text": x} for x in strings(fallback)]
        for example in details:
            if not isinstance(example, dict) or not strings(example.get("text")):
                continue
            cit = node(parent, "cit", type="example")
            node(cit, "quote", example["text"])
            audio_indices(cit, example.get("audio_indices"))

    def relationships(parent, data):
        for kind in ("synonyms", "antonyms", "references", "legacy_entries"):
            for target in strings(data.get(kind)):
                node(node(parent, "xr", type=kind), "ref", target)
        for target in strings(data.get("translations")):
            node(node(parent, "cit", type="translation"), "quote", target)

    def regency_group(parent, reg):
        if not reg:
            return
        group = node(parent, "gramGrp")
        if isinstance(reg, dict):
            for key, value in reg.items():
                for construction in strings(value):
                    node(group, "gram", construction, type="construction", n=key)
        else:
            for construction in strings(reg):
                node(group, "gram", construction, type="construction")
        if not len(group):
            parent.remove(group)

    senses = p.get("senses")
    if not isinstance(senses, list) or not any(isinstance(x, dict) for x in senses):
        senses = [p]
    for i, sense in enumerate(senses, 1):
        if not isinstance(sense, dict):
            continue
        se = node(entry, "sense", n=sense.get("index", i))
        if sense is not p:
            regency_group(se, sense.get("regency"))
        for value in strings(sense.get("definition")) + strings(sense.get("definitions")):
            node(se, "def", value)
        examples(se, sense.get("example_details"), sense.get("examples"))
        relationships(se, sense)
        for value in strings(sense.get("notes")):
            node(se, "note", value)
        for value in strings(sense.get("usage_notes")):
            node(se, "note", value, type="usage")
        if not len(se):
            entry.remove(se)
    if senses != [p]:
        for value in strings(p.get("usage_notes")):
            node(entry, "note", value, type="usage")
        relationships(entry, p)
        examples(entry, p.get("unassigned_examples"), None)
    regency_group(entry, p.get("regency"))
    for value in strings(p.get("conjugation_text")):
        node(entry, "note", value, type="conjugation")
    for value in strings(p.get("legacy_tail")):
        node(entry, "dictScrap", value)
    for index, ref in enumerate(refs):
        if not isinstance(ref, dict) or index in used:
            continue
        if ref.get("type") == "image":
            figure = node(entry, "figure")
            resource(figure, index, picture=True)
            if ref.get("fullsize_sha256"):
                resource(figure, index, picture=True, fullsize=True)
        else:
            resource(node(entry, "note", type="resource"), index)
    return entry, referenced


_LUFT_CORE_KEYS = {"metadados", "entradas", "estatisticas"}


def _recover_luft(db, manifest, source_override=None):
    # Limit the inspection to five rows, even for very large dictionaries.
    rows = db.execute("SELECT id,lemma FROM source_records LIMIT 5").fetchall()
    names = {row[1] for row in rows}
    if len(rows) != 4 or len(names) != 4 or not _LUFT_CORE_KEYS.issubset(names):
        return None
    index_key = next(iter(names - _LUFT_CORE_KEYS))
    if category_for(manifest) != "regency":
        raise ValueError("Contêiner importado como quatro verbetes; fonte não reconhecida")
    # Legacy index maps could contain a lexical field named "palavra",
    # causing the old importer to promote an index value to the row lemma.
    # Accept the observed numeric-list alias only within this container.
    if index_key != "indice" and not re.fullmatch(r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]", index_key):
        raise ValueError("Luft: quarto registro do contêiner não reconhecido: " + index_key)
    source = source_override or manifest.get("source_path")
    expected = _luft_kind(manifest.get("title")) or _luft_kind(manifest.get("slug"))
    if source and Path(source).expanduser().is_file():
        container = _load_legacy_pickle(source)
        if not _is_luft_regency_container(container, Path(source).name):
            raise ValueError("PKLZ não contém um contêiner Luft reconhecido")
        actual = _luft_kind(container.get("metadados")) or _luft_kind(Path(source).name)
        if expected and actual != expected:
            raise ValueError("Não foi possível confirmar a edição Luft " + expected)
    else:
        if source_override:
            raise ValueError("Arquivo original não encontrado: " + str(source_override))
        container = {}
        for lemma, raw in db.execute("SELECT lemma,payload FROM source_records"):
            payload = json.loads(raw)
            container["indice" if lemma == index_key else lemma] = {k: v for k, v in payload.items() if k not in
                ("lemma", "language", "definition", "raw_definition", "senses",
                 "grammar", "legacy_tail", "legacy_entries", "homograph", "source_lemma")}
        records = container["entradas"]
        if not records or not all(isinstance(v, dict) for v in records.values()):
            raise ValueError("Luft: entradas achatadas no VLF legado; use --source com o PKLZ original")
        if not _is_luft_regency_container(container, manifest["title"]):
            raise ValueError("Contêiner Luft não recuperável")
    entries = list(_luft_regency_entries(container, strict=True))
    if not entries or len(entries) != len(container["entradas"]):
        raise ValueError("Luft: quantidade de entradas recuperadas diverge da fonte")
    parent_id = next(row[0] for row in rows if row[1] == "entradas")
    return entries, parent_id


def convert_dictionary(registry, identifier, output, schema=None, source_override=None):
    """Create a separate staged VLF 3. Never change the active registry."""
    manifest, source = registry.dictionary(identifier)
    output = Path(output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / (manifest["slug"] + ".vlf")
    if target.exists():
        raise ValueError("Output already exists: " + str(target))
    validator = None
    schema_hash = None
    if schema:
        parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        schema_path = Path(schema)
        validator = ET.RelaxNG(ET.parse(str(schema_path), parser))
        schema_hash = hashlib.sha256(schema_path.read_bytes()).hexdigest()
    fd, temp_name = tempfile.mkstemp(dir=output, suffix=".tmp")
    os.close(fd)
    temp = Path(temp_name)
    converted = unresolved = resources = expanded = 0
    quality = {"review_required": 0, "mixed_headwords": 0, "segmented": 0,
               "joined_hyphens": 0, "ambiguous_hyphens": 0}
    try:
        with closing(connect_read(source)) as src, closing(sqlite3.connect(temp)) as dst:
            if src.execute("PRAGMA user_version").fetchone()[0] != 2:
                raise ValueError("Expected VLF 2: " + str(source))
            src.backup(dst)
            dst.executescript("""
                ALTER TABLE entries RENAME TO source_records;
                ALTER TABLE source_records ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
                DROP INDEX entries_normalized;
                DROP TABLE search_index;
            """ + _NEW_SCHEMA)
            resource_mime = {}
            for digest, mime, content in dst.execute("SELECT sha256,mime,content FROM resources"):
                if hashlib.sha256(content).hexdigest() != digest:
                    raise ValueError("Corrupt resource: " + digest)
                resource_mime[digest] = mime
                resources += 1
            doc, header, body = tei_document(manifest)
            langs = language_tag(manifest)[1:-1].split("-")
            recovered = _recover_luft(dst, manifest, source_override)
            if source_override and recovered is None:
                raise ValueError("--source destina-se à recuperação de contêineres Luft")
            if recovered is not None:
                records, parent_id = recovered
                dst.execute("CREATE TABLE recovered_records(entry_id INTEGER PRIMARY KEY, source_record_id INTEGER NOT NULL, payload TEXT NOT NULL)")
                first = dst.execute("SELECT max(id) FROM source_records").fetchone()[0] + 1
                dst.execute("UPDATE source_records SET status='container-expanded'")
                expanded = len(records)
                def lexical_rows():
                    for offset, record in enumerate(records):
                        rowid = first + offset
                        raw = json.dumps(record, ensure_ascii=False)
                        dst.execute("INSERT INTO recovered_records VALUES (?,?,?)", (rowid, parent_id, raw))
                        yield rowid, record["lemma"], "pt-br", raw
                rows = lexical_rows()
            else:
                rows = dst.execute("SELECT id,lemma,language,payload FROM source_records ORDER BY id")
            is_luft = recovered is not None or (
                category_for(manifest) == "regency" and (
                    "luft" in str(manifest.get("origin", "")).casefold()
                    or manifest.get("source_format") == "pickle-luft-regency"))
            if is_luft:
                dst.execute("CREATE TABLE lexical_review(entry_id INTEGER PRIMARY KEY, details TEXT NOT NULL)")
                vocabulary_rows = records if recovered is not None else (
                    json.loads(raw) for (raw,) in dst.execute("SELECT payload FROM source_records"))
                heads, intact = luft_vocabulary(vocabulary_rows)
            for rowid, lemma, lang, raw in rows:
                payload = json.loads(raw)
                head, p = recover_lemma(lemma, payload)
                if not head:
                    dst.execute("UPDATE source_records SET status='unresolved' WHERE id=?", (rowid,))
                    unresolved += 1
                    continue
                if lang in ("und", "mul") and langs[0] not in ("und", "mul"):
                    lang = langs[0]
                if is_luft:
                    p, issues = structure_luft(dict(p, lemma=head), heads, intact)
                    if issues:
                        dst.execute("INSERT INTO lexical_review VALUES (?,?)",
                                    (rowid, json.dumps(issues, ensure_ascii=False)))
                        quality["review_required"] += int(any(k in issues for k in
                            ("foreign_headword", "ambiguous_hyphens", "unassigned_regency",
                             "empty_after_segmentation", "nonsequential_sense_marker")))
                        quality["mixed_headwords"] += int("foreign_headword" in issues)
                        quality["segmented"] += int("segmented_senses" in issues)
                        quality["joined_hyphens"] += issues.get("joined_hyphens", 0)
                        quality["ambiguous_hyphens"] += issues.get("ambiguous_hyphens", 0)
                entry, _ = entry_xml(rowid, head, lang, p, resource_mime)
                if validator is not None:
                    body.append(entry)
                    if not validator.validate(doc):
                        raise ValueError("TEI validation failed for " + repr(head) + ": " + str(validator.error_log.last_error))
                    body.remove(entry)
                dst.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (rowid, head, normalize(head), lang, xml_string(entry)))
                dst.execute("INSERT INTO search_index(rowid,lemma,body) VALUES (?,?,?)",
                            (rowid, head, " ".join(entry.itertext())))
                dst.execute("UPDATE source_records SET status='converted' WHERE id=?", (rowid,))
                converted += 1
            total = dst.execute("SELECT count(*) FROM source_records").fetchone()[0]
            if converted + unresolved != (expanded if recovered is not None else total):
                raise ValueError("Source record count mismatch")
            if recovered is not None and unresolved:
                raise ValueError("Luft: entradas recuperadas não resolvidas")
            if converted != dst.execute("SELECT count(*) FROM entries").fetchone()[0]:
                raise ValueError("Entry count mismatch")
            m = dict(manifest, format_version=3, tei_version=TEI_VERSION,
                     lexicographic_category=category_for(manifest),
                     display_name=display_name_override(manifest) or manifest.get("display_name") or manifest["title"],
                     staging=True, validation="relaxng-per-entry" if validator is not None else "not-validated")
            data = {"source_manifest": json.dumps(manifest, ensure_ascii=False),
                    "manifest": json.dumps(m, ensure_ascii=False),
                    "tei_header": xml_string(header),
                    "tei_schema_sha256": schema_hash or "",
                    "lexical_quality_report": json.dumps(quality) if is_luft else "{}",
                    "migration_report": json.dumps({"converted": converted, "unresolved": unresolved, "resources": resources,
                                                    "source_records": total, "expanded": expanded})}
            dst.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", data.items())
            dst.execute("PRAGMA user_version=3")
            from .indexes import build_indexes
            build_indexes(dst)
            dst.commit()
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("VLF 3 integrity check failed")
        os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return {"dictionary": manifest["slug"], "path": str(target), "converted": converted,
            "unresolved": unresolved, "resources": resources, "expanded": expanded,
            "quality": quality if is_luft else {}, "activated": False,
            "validation": "relaxng-per-entry" if validator is not None else "not-validated"}


def convert_collection(registry, output, schema=None, dictionary=None, source_override=None):
    """Keep independent results so one malformed dictionary cannot erase the others."""
    if source_override and not dictionary:
        raise ValueError("--source requer --dictionary")
    identifiers = [dictionary] if dictionary else [m["slug"] for m in registry.list()]
    results = []
    for ident in identifiers:
        try:
            results.append(convert_dictionary(registry, ident, output, schema, source_override))
        except (ValueError, OSError, sqlite3.Error, ET.LxmlError) as exc:
            results.append({"dictionary": ident, "error": str(exc), "activated": False})
    return results
