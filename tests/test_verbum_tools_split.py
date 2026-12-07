import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from verbum.core import Registry
from verbum_tools.compile import compile_sources
from verbum_tools.__main__ import main

class ToolsSplitTests(unittest.TestCase):
    def test_headless_compile_isolated_and_non_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reader = Registry(root / "reader")
            reader.import_entries(dict(title="Existing", language="pt-br", origin="existing",
                function="general", license="CC0"), [{"lemma":"casa","definition":"habitação"}])
            before = reader.active_paths()
            manifest = root / "source.toml"
            manifest.write_text('title="Demo"\nlanguage="en"\norigin="demo"\nfunction="general"\nlicense="CC0"\n', encoding="utf-8")
            source = root / "source.json"
            source.write_text(json.dumps([{"lemma":"sample","definition":"example"}]), encoding="utf-8")
            out = root / "compiled"
            results = compile_sources([source], out, manifest=manifest)
            self.assertNotIn("error", results[0], results)
            path = Path(results[0]["path"])
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(reader.active_paths(), before)
            self.assertEqual(list(out.iterdir()), [path])
            self.assertIn("error", compile_sources([source], out, manifest=manifest)[0])
            self.assertEqual(reader.active_paths(), before)
            reader.scan_folder(out)
            self.assertEqual(reader.search("sample", mode="exact")[0]["entry"]["lemma"], "sample")

    def test_reader_does_not_load_source_adapters(self):
        code = '''import sys, tempfile
from verbum.__main__ import main
with tempfile.TemporaryDirectory() as root:
    assert main(["--root", root, "list"]) == 0
assert "verbum.importers" not in sys.modules
assert "verbum.tei" not in sys.modules
assert "verbum_tools" not in sys.modules
'''
        subprocess.run([sys.executable, "-c", code], check=True, capture_output=True)

    def test_tools_cli_batch_reports_failure(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()) as output:
            code = main(["compile", "--output", directory, str(Path(directory)/"bad.xyz")])
            self.assertEqual(code, 1)
            self.assertIn("error", json.loads(output.getvalue())[0])
