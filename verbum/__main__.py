"""Command-line interface: python3 -m verbum."""
import argparse
import json
import sys
import sqlite3
import subprocess
from .compat import tomllib
from pathlib import Path
from .core import Registry
from .catalog import catalog_list
from .importers import import_dictionary

def main(argv=None):
    parser = argparse.ArgumentParser(prog="verbum")
    parser.add_argument("--root")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("source")
    imp.add_argument("--manifest")
    imp.add_argument("--rebuild", metavar="DICTIONARY", help="Rebuild an installed dictionary by slug or UUID")
    imp.add_argument("--format", choices=["json", "jsonl", "bgl", "longman", "pickle", "pklz"], default="json")
    imp.add_argument("--authorized", action="store_true", help=argparse.SUPPRESS)  # Legacy compatibility; no attestation required.
    for name in ("list", "search", "catalog"):
        p = sub.add_parser(name)
        for key in ("language", "origin", "function"):
            p.add_argument("--" + key)
        if name == "catalog":
            p.add_argument("--catalog-file")
            p.add_argument("--method", choices=["import", "download", "web"])
        if name == "search":
            p.add_argument("query")
            p.add_argument("--mode", choices=["smart", "prefix", "exact", "fulltext"], default="smart")
            p.add_argument("--limit", type=int, default=50)
    for name in ("add-folder", "refresh-folder", "remove-folder"):
        folder = sub.add_parser(name)
        folder.add_argument("directory")
    sub.add_parser("folders", help="List registered compiled VLF folders")
    sub.add_parser("active-paths", help="Show the actual VLF files used for reading")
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
    gui = sub.add_parser("gui", help="Launch the native GNOME interface")
    gui.add_argument("files", nargs="*", help="Local BGL files to confirm importing")
    desktop = sub.add_parser("install-desktop", help="Register Verbum and its BGL MIME type for this user")
    desktop.add_argument("--default-bgl", action="store_true", help="Set Verbum as the default BGL application")
    media = sub.add_parser("media", help="List or retrieve embedded VLF media")
    media.add_argument("dictionary")
    media.add_argument("entry_id", type=int)
    media.add_argument("--index", type=int)
    media.add_argument("--fullsize", action="store_true")
    media.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "gui":
            try:
                from .gtk import main as gui_main
            except (ImportError, ValueError) as exc:
                raise ValueError("GTK4, libadwaita and PyGObject are required: " + str(exc)) from exc
            return gui_main(args.root, args.files)
        if args.command == "install-desktop":
            from .desktop import install_desktop
            install_desktop(default_bgl=args.default_bgl)
            return 0
        registry = Registry(args.root)
        if args.command == "import":
            metadata = None
            if args.manifest:
                with Path(args.manifest).open("rb") as f:
                    metadata = tomllib.load(f)
            result = import_dictionary(registry, metadata, args.source, args.format, rebuild=args.rebuild)
        elif args.command in ("add-folder", "refresh-folder"):
            result = registry.scan_folder(args.directory)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(bool(result["errors"]))
        elif args.command == "remove-folder":
            result = {"unregistered": registry.remove_folder(args.directory)}
        elif args.command == "folders":
            result = registry.folders()
        elif args.command == "active-paths":
            result = registry.active_paths()
        elif args.command == "repair-houaiss":
            from .houaiss_repair import repair_houaiss
            result = repair_houaiss(registry, args.output, args.dictionary)
        elif args.command == "repair-phonetic":
            from .houaiss_repair import repair_phonetic
            result = repair_phonetic(registry, args.output, args.dictionary)
        elif args.command == "audit-houaiss":
            from .houaiss_audit import audit_houaiss
            source = args.source
            if source is None:
                manifest, _ = registry.dictionary(args.dictionary)
                source = manifest.get("source_path")
                if not source:
                    raise ValueError("Informe o caminho da fonte original do Houaiss.")
            result = audit_houaiss(source, args.media_dir)
        elif args.command == "compile-houaiss":
            from .houaiss_coded import compile_houaiss
            result = compile_houaiss(args.source, args.output, args.schema)
        elif args.command == "convert-tei":
            from .tei import convert_collection
            result = convert_collection(registry, args.output, args.schema, args.dictionary, args.source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(any("error" in item for item in result))
        elif args.command == "media":
            from .media import entry_media, get_media
            if args.index is None:
                if args.output or args.fullsize:
                    parser.error("--output and --fullsize require --index")
                _, result = entry_media(registry, args.dictionary, args.entry_id)
            else:
                if args.output is None:
                    parser.error("--index requires --output")
                data, mime = get_media(registry, args.dictionary, args.entry_id, args.index, args.fullsize)
                with args.output.open("xb") as out:
                    out.write(data)
                result = {"mime":mime, "bytes":len(data), "output":str(args.output)}
        else:
            filters = {key: getattr(args, key) for key in ("language", "origin", "function")}
            if args.command == "catalog":
                result = catalog_list(registry, path=args.catalog_file, method=args.method, **filters)
            elif args.command == "list":
                result = registry.list(**filters)
            else:
                result = registry.search(args.query, **filters, mode=args.mode, limit=args.limit)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as exc:
        print("verbum: " + str(exc), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
