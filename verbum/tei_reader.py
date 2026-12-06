"""Read TEI P5 entry fragments into the existing presentation contract.

The XML remains canonical. This adapter is deliberately read-only and
supports the staged Verbum TEI subset, not arbitrary TEI documents.
"""
import re
from lxml import etree as ET

NS = "http://www.tei-c.org/ns/1.0"
XML = "http://www.w3.org/XML/1998/namespace"
Q = lambda name: "{%s}%s" % (NS, name)
RESOURCE = re.compile(r"resources/([0-9a-f]{64})\Z")


def parse_entry(raw):
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = ET.fromstring(raw.encode("utf-8"), parser)
    except ET.LxmlError as exc:
        raise ValueError("Verbete TEI inválido: " + str(exc)) from exc
    if root.tag != Q("entry") or root.getroottree().docinfo.doctype:
        raise ValueError("Esperado um fragmento TEI entry sem DTD")
    return root


def entry_view(raw):
    root = parse_entry(raw)
    def content(node):
        return "".join(node.itertext()).strip()
    def texts(parent, path):
        return [content(e) for e in parent.findall(path) if content(e)]
    form = root.find(Q("form") + "[@type='lemma']")
    if form is None:
        form = root.find(Q("form"))
    lemma = texts(form, Q("orth")) if form is not None else []
    if not lemma:
        raise ValueError("Verbete TEI sem lema")
    out = {"lemma": lemma[0], "language": root.get("{%s}lang" % XML, "und"),
           "media": [], "pronunciation_indices": [], "senses": []}
    if root.get("n", "").isdigit():
        out["homograph"] = int(root.get("n"))
    def media_index(element, archive):
        match = RESOURCE.fullmatch(element.get("url", ""))
        mime = element.get("mimeType", "")
        if not match or not mime.startswith(("audio/", "image/")):
            return None
        index = len(out["media"])
        out["media"].append({"type": mime.split("/", 1)[0], "archive": archive,
                             "name": match.group(1), "sha256": match.group(1), "mime": mime})
        return index
    def audio(parent, archive):
        indices = []
        for e in parent.iter(Q("media")):
            if e.get("mimeType", "").startswith("audio/"):
                index = media_index(e, archive)
                if index is not None:
                    indices.append(index)
        return indices
    if form is not None:
        out["syllabification"] = "-".join(texts(form, Q("hyph")))
        out["pronunciations"] = texts(form, Q("pron"))
        out["regional_variety"] = texts(form, Q("usg") + "[@type='geo']")
        for pron in form.findall(Q("pron")):
            lang = pron.get("{%s}lang" % XML)
            archive = {"en-GB": "gb_hwd_pron", "en-US": "us_hwd_pron"}.get(lang, "sound")
            out["pronunciation_indices"].extend(audio(pron, archive))
    out["variants"] = [content(e) for e in root.findall(Q("form") + "[@type='variant']/" + Q("orth"))]
    def grammar(parent):
        pos, notes, reg = [], [], []
        for group in parent.findall(Q("gramGrp")):
            pos.extend(texts(group, Q("pos")))
            notes.extend(texts(group, Q("gen")) + texts(group, Q("number")))
            for item in group.findall(Q("gram")):
                if item.get("type") == "construction":
                    reg.append(content(item))
                elif content(item):
                    notes.append(content(item))
        return {"pos": pos, "notes": notes}, reg
    out["grammar"], out["regency_labels"] = grammar(root)
    def examples(parent):
        result = []
        for cit in parent.findall(Q("cit") + "[@type='example']"):
            for quote in cit.findall(Q("quote")):
                result.append({"text": content(quote), "audio_indices": audio(cit, "exa_pron")})
        return result
    def notes(parent):
        return [({"usage": "Uso: ", "stress": "Sílaba tônica: "}.get(e.get("type"), "")) + content(e)
                for e in parent.findall(Q("note")) if content(e)]
    def related(parent):
        return texts(parent, Q("xr") + "/" + Q("ref"))
    def translations(parent):
        return texts(parent, Q("cit") + "[@type='translation']/" + Q("quote"))
    def sense_view(sense, depth=0, heading=None, scope=None):
        index = sense.get("n", str(len(out["senses"]) + 1))
        gram, labels = grammar(sense)
        if scope is not None:
            scoped_gram, scoped_labels = grammar(scope)
            labels = scoped_gram["pos"] + scoped_gram["notes"] + scoped_labels + labels
        labels = gram["pos"] + gram["notes"] + labels + texts(sense, Q("usg")) + texts(sense, Q("date"))
        if scope is not None:
            labels = texts(scope, Q("usg")) + texts(scope, Q("date")) + labels
        definitions = texts(sense, Q("def")) + translations(sense)
        out["senses"].append({"index": index, "definitions": definitions,
                              "example_details": examples(sense),
                              "regency_labels": labels,
                              "notes": notes(sense),
                              "heading": heading, "depth": depth})
        for child in sense.findall(Q("sense")):
            sense_view(child, depth + 1)
    for sense in root.findall(Q("sense")):
        sense_view(sense)
    for phrase in root.findall(Q("re")):
        heading = " · ".join(texts(phrase, Q("form") + "/" + Q("orth")))
        for i, sense in enumerate(phrase.findall(Q("sense"))):
            sense_view(sense, heading=heading if i == 0 else None, scope=phrase if i == 0 else None)
        if not phrase.findall(Q("sense")) and heading:
            out["senses"].append({"heading": heading, "definitions": texts(phrase, Q("def")),
                                  "notes": notes(phrase), "example_details": examples(phrase)})
    out["grammar"]["notes"] += texts(root, Q("usg")) + texts(root, Q("date"))
    out["definitions"] = texts(root, Q("def")) + translations(root)
    out["unassigned_examples"] = examples(root)
    out["example_details"] = out["unassigned_examples"]
    out["legacy_entries"] = related(root)
    for sense in root.iter(Q("sense")):
        out["legacy_entries"].extend(related(sense))
    out["etymology"] = "\n".join(texts(root, Q("etym")))
    out["notes"] = notes(root) + texts(root, Q("dictScrap"))
    for figure in root.iter(Q("figure")):
        graphics = [e for e in figure.findall(Q("graphic")) if RESOURCE.fullmatch(e.get("url", "")) and e.get("mimeType", "").startswith("image/")]
        if graphics:
            index = media_index(graphics[0], "picture")
            if len(graphics) == 2 and index is not None:
                ref = out["media"][index]
                ref["fullsize"] = RESOURCE.fullmatch(graphics[1].get("url")).group(1)
                ref["fullsize_sha256"] = ref["fullsize"]
                ref["fullsize_mime"] = graphics[1].get("mimeType")
            elif len(graphics) > 2:
                for graphic in graphics[1:]:
                    media_index(graphic, "picture")
    for note in root.findall(Q("note") + "[@type='resource']"):
        audio(note, "sound")
    return out
