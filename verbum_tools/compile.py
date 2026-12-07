"""Compile original sources into staged VLF3 files, independently of the reader."""
import json
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from lxml import etree
from verbum.compat import tomllib
from verbum.core import Registry
from verbum.importers import import_dictionary
from verbum.tei import convert_dictionary


def source_format(path, requested):
    if requested != "auto":
        return requested
    if path.is_dir():
        return "longman"
    suffix = path.suffix.lower()
    formats = {".bgl": "bgl", ".pkl": "pickle", ".pickle": "pickle",
               ".pklz": "pklz", ".json": "json", ".jsonl": "jsonl"}
    if suffix not in formats:
        raise ValueError("Formato não reconhecido: " + str(path))
    return formats[suffix]


def compile_sources(sources, output, requested="auto", manifest=None, schema=None):
    output = Path(output).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    metadata = None
    if manifest:
        with Path(manifest).expanduser().open("rb") as stream:
            metadata = tomllib.load(stream)
    results = []
    for source in sources:
        source = Path(source).expanduser().resolve()
        try:
            fmt = source_format(source, requested)
            if fmt == "houaiss":
                if metadata is not None:
                    raise ValueError("Houaiss usa metadados próprios")
                from verbum.houaiss_coded import compile_houaiss
                result = compile_houaiss(source, output, schema)
            else:
                # Until each adapter writes TEI natively, keep the VLF2
                # intermediate in an isolated temporary registry.
                with tempfile.TemporaryDirectory(prefix="verbum-tools-", dir=output) as staging:
                    registry = Registry(staging)
                    imported = import_dictionary(registry, metadata, source, fmt)
                    result = convert_dictionary(registry, imported["slug"], output, schema)
                    for key in ("missing_resources", "corrupt_resources", "corrupt_log_error"):
                        if key in imported:
                            result[key] = imported[key]
                    if imported.get("corrupt_log"):
                        log_dir = output / "logs"
                        log_dir.mkdir(mode=0o700, exist_ok=True)
                        log = Path(imported["corrupt_log"])
                        # Preserve the recovery queue and point at the actual
                        # VLF3 output, not the deleted VLF2 intermediate.
                        rows = log.read_text(encoding="utf-8").splitlines()
                        header = json.loads(rows[0])
                        header["vlf_path"] = result["path"]
                        with (log_dir / log.name).open("x", encoding="utf-8") as stream:
                            stream.write(json.dumps(header, ensure_ascii=False) + "\n")
                            stream.write("\n".join(rows[1:]) + "\n")
                        (log_dir / log.name).chmod(0o600)
                        result["corrupt_log"] = str(log_dir / log.name)
            results.append(dict(result, source=str(source), source_format=fmt))
        except (ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError, etree.LxmlError) as exc:
            results.append({"source": str(source), "error": str(exc), "activated": False})
    return results
