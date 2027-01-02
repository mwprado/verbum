"""Command-line interface: python3 -m verbum."""
import argparse
import json
import sys
import sqlite3
import subprocess
from pathlib import Path
from .client import reader
from .catalog import catalog_list

PRODUCTION_COMMANDS = {"import", "compile", "compile-houaiss", "convert-tei",
                       "repair-houaiss", "repair-phonetic", "audit-houaiss"}

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Old scripts keep working when the optional tools package is installed.
    # No production module is imported on ordinary reader invocations.
    command = next((a for a in argv[2:] if not a.startswith("-")), None) if argv[:1] == ["--root"] else next((a for a in argv if not a.startswith("-")), None)
    if command in PRODUCTION_COMMANDS:
        try:
            from verbum_tools.__main__ import main as tools_main
        except ModuleNotFoundError as exc:
            if exc.name != "verbum_tools":
                raise
            print("Este comando pertence ao verbum-tools. Instale o pacote verbum-tools.", file=sys.stderr)
            return 1
        return tools_main(argv)
    parser = argparse.ArgumentParser(prog="verbum")
    parser.add_argument("--root")
    sub = parser.add_subparsers(dest="command", required=True)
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
    for name in ("add-folder", "refresh-folder", "rebuild-indexes", "remove-folder"):
        folder = sub.add_parser(name)
        folder.add_argument("directory")
    restore = sub.add_parser("restore-hidden", help="Restore hidden dictionaries in a registered folder")
    restore.add_argument("directory")
    sub.add_parser("folders", help="List registered compiled VLF folders")
    sub.add_parser("active-paths", help="Show the actual VLF files used for reading")
    gui = sub.add_parser("gui", help="Launch the native GNOME interface")
    gui.add_argument("--server")
    gui.add_argument("--token-file")
    sub.add_parser("install-desktop", help="Register the Verbum reader for this user")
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
            return gui_main(args.root, server=args.server, token_file=args.token_file)
        if args.command == "install-desktop":
            from .desktop import install_desktop
            install_desktop()
            return 0
        registry = reader(args.root)
        if args.command in ("add-folder", "refresh-folder", "rebuild-indexes"):
            operation = registry.rebuild_folder_indexes if args.command == "rebuild-indexes" else registry.refresh_folder
            result = operation(args.directory)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(bool(result["errors"]))
        elif args.command == "remove-folder":
            result = {"unregistered": registry.remove_folder(args.directory)}
        elif args.command == "restore-hidden":
            result = {"restored":registry.restore_hidden(args.directory)}
        elif args.command == "folders":
            result = registry.folders()
        elif args.command == "active-paths":
            result = registry.active_paths()
        elif args.command == "media":
            if args.index is None:
                if args.output or args.fullsize:
                    parser.error("--output and --fullsize require --index")
                _, result = registry.entry_media(args.dictionary, args.entry_id)
            else:
                if args.output is None:
                    parser.error("--index requires --output")
                data, mime = registry.get_media(args.dictionary, args.entry_id, args.index, args.fullsize)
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
