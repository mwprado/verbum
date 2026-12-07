"""Headless production CLI. Reader libraries are shared; source adapters are optional."""
import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from lxml import etree
from verbum.compat import tomllib
from verbum.core import Registry
from verbum.importers import import_dictionary
from .compile import compile_sources

def main(argv=None):
    parser = argparse.ArgumentParser(prog="verbum-tools")
    parser.add_argument("--root", help="Registry for legacy import, conversion and repair operations")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("source")
    imp.add_argument("--manifest")
    imp.add_argument("--rebuild", metavar="DICTIONARY", help="Rebuild an installed dictionary by slug or UUID")
    imp.add_argument("--format", choices=["json", "jsonl", "bgl", "longman", "pickle", "pklz"], default="json")
    imp.add_argument("--authorized", action="store_true", help=argparse.SUPPRESS)  # Legacy compatibility; no attestation required.
    repair = sub.add_parser("repair-houaiss", help="Rebuild Apple lexical XML from preserved Houaiss VLF3 source records")
    repair.add_argument("--output", required=True, type=Path)
    repair.add_argument("--dictionary", default="pt-br-houaiss-general")
    phonetic = sub.add_parser("repair-phonetic", help="Rebuild pronunciation TEI without internal source identifiers")
    phonetic.add_argument("--output", required=True, type=Path)
    phonetic.add_argument("--dictionary", default="und-legacy-dicionario-fonetico-general")
    audit = sub.add_parser("audit-houaiss", help="Inventory the original Houaiss source without modifying it")
    audit.add_argument("source", nargs="?", type=Path)
    audit.add_argument("--media-dir", type=Path)
    audit.add_argument("--dictionary", default="pt-br-houaiss-general")
    houaiss = sub.add_parser("compile-houaiss", help="Compile coded original Houaiss directly to VLF3 TEI")
    houaiss.add_argument("source", type=Path)
    houaiss.add_argument("--output", required=True, type=Path)
    houaiss.add_argument("--schema", type=Path)
    tei = sub.add_parser("convert-tei", help="Stage VLF 3 TEI P5 conversions without activating them")
    tei.add_argument("--output", required=True, type=Path)
    tei.add_argument("--dictionary", help="Convert one dictionary by slug or UUID; default: all installed")
    tei.add_argument("--source", type=Path, help="Original PKLZ for recovering one malformed Luft dictionary")
    tei.add_argument("--schema", type=Path, help="Local TEI P5 Relax NG schema for per-entry validation")
    compile_parser = sub.add_parser("compile", help="Compile original sources into separate VLF3 files")
    compile_parser.add_argument("sources", nargs="+", type=Path)
    compile_parser.add_argument("--format", choices=["auto", "json", "jsonl", "bgl", "longman", "pickle", "pklz", "houaiss"], default="auto")
    compile_parser.add_argument("--manifest", type=Path)
    compile_parser.add_argument("--output", required=True, type=Path)
    compile_parser.add_argument("--schema", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            result = compile_sources(args.sources, args.output, args.format, args.manifest, args.schema)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(any("error" in item for item in result))
        if args.command == "compile-houaiss":
            from verbum.houaiss_coded import compile_houaiss
            print(json.dumps(compile_houaiss(args.source, args.output, args.schema), ensure_ascii=False, indent=2))
            return 0
        registry = Registry(args.root)
        if args.command == "import":
            metadata = None
            if args.manifest:
                with Path(args.manifest).open("rb") as f:
                    metadata = tomllib.load(f)
            result = import_dictionary(registry, metadata, args.source, args.format, rebuild=args.rebuild)
        elif args.command == "repair-houaiss":
            from verbum.houaiss_repair import repair_houaiss
            result = repair_houaiss(registry, args.output, args.dictionary)
        elif args.command == "repair-phonetic":
            from verbum.houaiss_repair import repair_phonetic
            result = repair_phonetic(registry, args.output, args.dictionary)
        elif args.command == "audit-houaiss":
            from verbum.houaiss_audit import audit_houaiss
            source = args.source
            if source is None:
                manifest, _ = registry.dictionary(args.dictionary)
                source = manifest.get("source_path")
                if not source:
                    raise ValueError("Informe o caminho da fonte original do Houaiss.")
            result = audit_houaiss(source, args.media_dir)
        elif args.command == "convert-tei":
            from verbum.tei import convert_collection
            result = convert_collection(registry, args.output, args.schema, args.dictionary, args.source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(any("error" in item for item in result))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError, etree.LxmlError) as exc:
        print("verbum-tools: " + str(exc), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
