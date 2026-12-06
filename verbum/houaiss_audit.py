"""Read-only inventory of original Houaiss sources before recompilation."""
from collections import Counter
from pathlib import Path
import os
import re

from lxml import etree as ET

from .importers import _LegacyProxy, _load_legacy_pickle

_AUDIO_SUFFIXES = {".mp3", ".wav", ".ogg", ".oga", ".opus", ".m4a", ".aac",
                   ".flac", ".aiff", ".aif", ".au", ".wma", ".spx", ".amr", ".caf"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tiff", ".bmp", ".svg"}
_AUDIO_HINT = re.compile(r"(?:\.(?:mp3|wav|ogg|oga|opus|m4a|aac|flac|aiff?|au|wma|spx|amr|caf)(?:[?#]|$)|^(?:sound|audio):|^data:audio/)", re.I)
_EXAMPLE_CLASSES = {"exemplo", "exemplos", "example", "examples", "abonacao", "abonação"}
_LINK_ATTRS = {"src", "href", "data", "url", "sound", "audio", "onclick", "data-src"}


def audit_houaiss(source, media_dir=None):
    path = Path(source).expanduser().resolve()
    if not path.exists():
        raise ValueError("Fonte original não encontrada: " + str(path))
    report = {"source": str(path), "source_kind": "directory" if path.is_dir() else "pickle"}
    fields, tags, classes, link_attrs, binary = (Counter() for _ in range(5))
    stats = Counter()
    samples = set()
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)

    def inspect_xml(raw):
        stats["xml_candidates"] += 1
        try:
            root = ET.fromstring(raw, parser)
            if root.getroottree().docinfo.doctype:
                stats["xml_with_doctype"] += 1
                return
        except ET.LxmlError:
            stats["xml_parse_errors"] += 1
            return
        stats["xml_parsed"] += 1
        has_audio = has_examples = False
        for node in root.iter():
            if not isinstance(node.tag, str):
                continue
            tag = ET.QName(node).localname.lower()
            tags[tag] += 1
            tokens = node.get("class", "").split()
            classes.update(tokens)
            if tag in ("example", "exemplo") or any(t.casefold() in _EXAMPLE_CLASSES for t in tokens):
                has_examples = True
                stats["explicit_example_elements"] += 1
            if tag in ("audio", "sound"):
                has_audio = True
                stats["audio_elements"] += 1
            for attr, value in node.attrib.items():
                name = ET.QName(attr).localname.lower()
                if name not in _LINK_ATTRS:
                    continue
                link_attrs[name] += 1
                if _AUDIO_HINT.search(value.strip()) or (tag in ("audio", "sound") and name == "src"):
                    has_audio = True
                    stats["audio_link_candidates"] += 1
                    if len(samples) < 30 and not value.lower().startswith("data:"):
                        samples.add(value[:240])
        stats["xml_with_audio_candidates"] += int(has_audio)
        stats["xml_with_explicit_examples"] += int(has_examples)

    def visit(value, key=""):
        if isinstance(value, _LegacyProxy):
            visit(value.__dict__, key)
        elif isinstance(value, dict):
            for k, item in value.items():
                name = k.decode("utf-8", "replace") if isinstance(k, bytes) else str(k)
                if name in ("xml", "texto", "titulo", "indices", "examples", "exemplos",
                            "example_details", "media", "audio", "sounds", "senses",
                            "pronunciation_indices", "fonetica", "descricao", "etymology"):
                    fields[name] += 1
                visit(item, name)
        elif isinstance(value, (tuple, list, set, frozenset)):
            for item in value:
                visit(item, key)
        elif isinstance(value, bytes):
            stats["byte_values"] += 1
            stats["byte_value_bytes"] += len(value)
            if key == "xml":
                inspect_xml(value)
            elif value.startswith(b"ID3") or value[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
                binary["mp3_candidates"] += 1
            elif value.startswith(b"RIFF") and value[8:12] == b"WAVE":
                binary["wav_candidates"] += 1
            elif value.startswith(b"OggS"):
                binary["ogg_candidates"] += 1
            elif value.startswith(b"fLaC"):
                binary["flac_candidates"] += 1
            else:
                binary["other_bytes"] += 1
        elif key == "xml" and isinstance(value, str):
            inspect_xml(value.encode("utf-8"))

    def inventory_directory(directory):
        directory = Path(directory).expanduser().resolve()
        if not directory.is_dir():
            raise ValueError("Diretório de mídia não encontrado: " + str(directory))
        suffixes, audio, images, other = Counter(), [], [], []
        errors = []
        for root, dirs, files in os.walk(directory, followlinks=False, onerror=lambda exc: errors.append(str(exc))):
            dirs[:] = [d for d in dirs if not Path(root, d).is_symlink()]
            for name in files:
                file = Path(root, name)
                if file.is_symlink() or not file.is_file():
                    continue
                suffix = file.suffix.lower()
                suffixes[suffix or "(sem extensão)"] += 1
                target = audio if suffix in _AUDIO_SUFFIXES else images if suffix in _IMAGE_SUFFIXES else other
                if len(target) < 25:
                    target.append(str(file.relative_to(directory)))
        return {"directory": str(directory), "extensions": dict(suffixes.most_common()),
                "audio_files": sum(suffixes[k] for k in _AUDIO_SUFFIXES),
                "image_files": sum(suffixes[k] for k in _IMAGE_SUFFIXES),
                "audio_samples": audio, "image_samples": images,
                "other_samples": other, "errors": errors}

    if path.is_dir():
        report["directory_inventory"] = inventory_directory(path)
    else:
        # Audit bytes BEFORE the legacy JSON adapter can decode them as text.
        visit(_load_legacy_pickle(path, json_safe=False))
        report.update(fields=dict(fields), xml=dict(stats), tags=dict(tags.most_common(80)),
                      classes=dict(classes.most_common(120)),
                      link_attributes=dict(link_attrs), binary_candidates=dict(binary),
                      audio_reference_samples=sorted(samples))
    if media_dir:
        report["media_inventory"] = inventory_directory(media_dir)
    report["note"] = "Inventário de indícios; não extrai, executa ou baixa mídia e não comprova ausência de recursos em contêineres proprietários."
    return report
