"""Recover Apple DictionaryService Houaiss records without flattening metadata."""
import re
from lxml import etree as ET

APPLE = "http://www.apple.com/DTDs/DictionaryService-1.0.rng"
XHTML = "http://www.w3.org/1999/xhtml"
_CLASS = re.compile(r"^\d+\|([^|\n]+)\|([^|\n]+)$")


def is_apple_record(record):
    if not isinstance(record, dict):
        return False
    xml = record.get("xml")
    return (isinstance(xml, str) and APPLE in xml and "<" in xml
            or isinstance(record.get("titulo"), str)
            and "indices" in record and isinstance(record.get("texto"), str))


def xml_lines(raw):
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = ET.fromstring(raw.encode("utf-8"), parser)
    if root.tag != "{%s}entry" % APPLE or root.getroottree().docinfo.doctype:
        raise ValueError("Esperado verbete Apple sem DTD")
    lines, parts = [], []
    def flush():
        value = " ".join("".join(parts).split())
        if value:
            lines.append(value)
        parts.clear()
    def walk(element):
        if not isinstance(element.tag, str):
            return
        if element.tag in ("{%s}index" % APPLE, "{%s}h1" % XHTML):
            return
        if element.tag == "{%s}br" % XHTML:
            flush()
            return
        block = element.tag in {"{%s}%s" % (XHTML, tag) for tag in ("p", "div", "li", "h2", "h3")}
        if block:
            flush()
        if element.text:
            parts.append(element.text)
        for child in element:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if block:
            flush()
    walk(root)
    flush()
    return lines


def structure_apple(record, lemma):
    """Return lexical fields only; original XML and IDs remain in provenance."""
    if not is_apple_record(record):
        return None
    raw = record.get("xml")
    lines = []
    if isinstance(raw, str):
        try:
            lines = xml_lines(raw)
        except (ET.LxmlError, ValueError):
            pass
    if not lines and isinstance(record.get("texto"), str):
        lines = [" ".join(line.split()) for line in record["texto"].splitlines() if line.strip()]
    if not lines:
        raise ValueError("Houaiss: registro Apple sem conteúdo lexical: " + lemma)
    heading = record.get("titulo")
    if lines and lines[0] in (lemma, heading):
        lines.pop(0)
    labels, definitions, usage = [], [], []
    in_usage = False
    for line in lines:
        if line.casefold() == "uso":
            in_usage = True
            continue
        label = _CLASS.fullmatch(line)
        if label and not in_usage:
            abbreviation, expanded = (v.strip() for v in label.groups())
            # Keep both printed abbreviation and expanded lexical label.
            labels.append(expanded + " (" + abbreviation + ")")
        elif in_usage:
            usage.append(line)
        else:
            definitions.append(line)
    if not definitions and not labels and not usage:
        raise ValueError("Houaiss: registro Apple vazio após interpretação: " + lemma)
    out = {"lemma": lemma, "definitions": definitions, "usage_notes": usage}
    if labels:
        out["grammar"] = {"notes": labels}
    # The Apple markup is not the only possible source of lexical detail.
    # Carry explicit structured examples and existing resource references
    # through unchanged; never silently drop audio index associations.
    import copy
    for key in ("media", "pronunciation_indices", "phonetics", "phonetic",
                "pronunciation", "syllabification", "variants", "etymology",
                "synonyms", "antonyms", "references", "translations", "homograph"):
        if key in record:
            out[key] = copy.deepcopy(record[key])
    details = []
    seen = set()
    def add_examples(container):
        candidates = container.get("example_details", [])
        if not isinstance(candidates, list):
            candidates = []
        plain = container.get("examples", [])
        if isinstance(plain, str):
            plain = [plain]
        if isinstance(plain, list):
            candidates = candidates + [{"text": item} for item in plain if isinstance(item, str)]
        for item in candidates:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str) or not item["text"].strip():
                continue
            indices = item.get("audio_indices", [])
            if not isinstance(indices, list):
                indices = []
            key = (item["text"], tuple(v for v in indices if isinstance(v, int)))
            if key in seen:
                continue
            # Do not duplicate a plain example already supplied with audio.
            if not key[1] and any(other[0] == key[0] for other in seen):
                continue
            seen.add(key)
            details.append(copy.deepcopy(item))
    add_examples(record)
    for sense in record.get("senses", []) if isinstance(record.get("senses"), list) else []:
        if isinstance(sense, dict):
            add_examples(sense)
    for item in record.get("unassigned_examples", []) if isinstance(record.get("unassigned_examples"), list) else []:
        if isinstance(item, dict):
            add_examples({"example_details": [item]})
    if details:
        out["example_details"] = details
    return out
