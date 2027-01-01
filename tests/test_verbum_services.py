"""Test actual cross-process reader calls without GTK/systemd/display."""
import concurrent.futures
import contextlib
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen
from http.server import ThreadingHTTPServer

from verbum.api import Handler
from verbum.client import Client
from verbum.core import Registry, ImportCancelled
from verbum.daemon import LexicalServer, RequestHandler
from verbum.tei import convert_dictionary


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        builder = Registry(self.root / "builder")
        result = builder.import_entries(
            dict(title="Test", language="pt-br", origin="test", function="general", license="CC0"),
            [{"lemma": "casa", "definition": "Habitação",
              "media": [{"type": "audio", "archive": "demo", "name": "sample.mp3"}]},
             {"lemma": "casar", "definition": "Unir"}],
            resource_loader=lambda *_: (b"ID3synthetic", "audio/mpeg"))
        self.slug = result["slug"]
        self.compiled = self.root / "compiled"
        convert_dictionary(builder, self.slug, self.compiled)
        self.path = self.root / "verbumd.sock"
        self.registry = Registry(self.root / "reader", vlf3_only=True)
        self.client = Client(self.path, activate=False)
        try:
            self.server = LexicalServer(self.registry, self.path)
        except PermissionError:
            if os.environ.get("VERBUM_IPC_TEST_REQUIRED") == "1":
                raise
            # Some restricted runners forbid creating a named Unix listener but
            # permit socketpair. Exercise the same wire protocol in that case.
            self.server = None
            threads = []
            server = SimpleNamespace(registry=self.registry, mutation_lock=threading.Lock())

            def connect():
                client, peer = socket.socketpair()
                def handle():
                    with peer:
                        RequestHandler(peer, None, server)
                thread = threading.Thread(target=handle, daemon=True)
                threads.append(thread)
                thread.start()
                return client

            self.client._connect = connect
            self.addCleanup(lambda: [thread.join(5) for thread in threads])
        else:
            self.addCleanup(self.server.server_close)
            self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
            self.thread.start()
            self.addCleanup(self.thread.join, 5)
            self.addCleanup(self.server.shutdown)

    def test_queries_and_cli(self):
        self.assertEqual(self.client.path, str(self.path))
        if self.server is not None:
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.client.health()["status"], "ok")
        self.assertEqual(self.client.list(), [])
        report = self.client.refresh_folder(self.compiled)
        self.assertFalse(report["errors"])
        self.assertEqual(self.client.library_snapshot()[0][0]["slug"], self.slug)
        self.assertEqual(self.client.folders()[0]["registered"], 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self.client.search, "casa", mode="exact") for _ in range(8)]
            for future in futures:
                self.assertEqual(future.result()[0]["entry"]["lemma"], "casa")
        hit = self.client.browse_entry(self.slug, letter="C")
        self.assertEqual(hit["entry"]["lemma"], "casa")
        self.assertEqual(len(self.client.browse_window(self.slug)["hits"]), 2)
        manifest, media = self.client.entry_media(self.slug, hit["entry_id"])
        self.assertEqual(manifest["slug"], self.slug)
        self.assertEqual(len(media), 1)
        self.assertEqual(self.client.get_media(self.slug, hit["entry_id"], 0),
                         (b"ID3synthetic", "audio/mpeg"))
        code = """
import sys
from verbum.__main__ import main
assert main(['search', 'casa', '--mode', 'exact']) == 0
assert 'gi' not in sys.modules
assert 'verbum.importers' not in sys.modules
"""
        if self.server is not None:
            proc = subprocess.run([sys.executable, "-c", code], capture_output=True, check=True,
                                  env=dict(os.environ, VERBUM_SOCKET=str(self.path)))
            cli_output = proc.stdout
        else:
            from verbum.__main__ import main
            with patch("verbum.__main__.reader", return_value=self.client), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["search", "casa", "--mode", "exact"]), 0)
                cli_output = output.getvalue()
        self.assertEqual(json.loads(cli_output)[0]["entry"]["lemma"], "casa")
        self.client.remove_dictionary(self.slug)
        self.assertFalse(self.client.list())
        self.client.restore_hidden(self.compiled)
        self.assertTrue(self.client.list())
        self.client.remove_folder(self.compiled)
        self.assertFalse(self.client.list())

    def test_rebuild_progress_and_search_cancellation(self):
        self.client.refresh_folder(self.compiled)
        progress = []
        result = self.client.rebuild_folder_indexes(self.compiled, progress=lambda *p: progress.append(p))
        self.assertEqual(len(result["reindexed"]), 1)
        self.assertEqual(progress[0][:2], (1, 1))
        started = threading.Event()
        cancelled = threading.Event()

        def search(*args, cancel, **kwargs):
            started.set()
            if cancel.wait(3):
                raise ImportCancelled("cancelled")
            raise RuntimeError("cancellation did not arrive")

        with patch.object(self.registry, "search", side_effect=search):
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.client.search, "casa", cancel=cancelled)
                self.assertTrue(started.wait(3))
                cancelled.set()
                with self.assertRaises(ImportCancelled):
                    future.result(5)

    def test_invalid_calls_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown local operation"):
            self.client._call("import_entries")
        with self.assertRaisesRegex(ValueError, "Unknown dictionary"):
            self.client.browse_entry("missing")

    def test_http_health_does_not_publish_entries(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
            http.client = self.client
            thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .01})
            thread.start()
            try:
                url = f"http://127.0.0.1:{http.server_port}"
                with urlopen(url+"/health", timeout=3) as response:
                    self.assertEqual(json.load(response)["status"], "ok")
                with self.assertRaises(HTTPError) as error:
                    urlopen(url+"/search?q=casa", timeout=3)
                self.assertEqual(error.exception.code, 404)
                http.client = Client(self.root / "missing.sock", activate=False)
                with self.assertRaises(HTTPError) as error:
                    urlopen(url+"/health", timeout=3)
                self.assertEqual(error.exception.code, 503)
            finally:
                http.shutdown()
                thread.join(3)

    def test_external_daemon_process(self):
        if self.server is None:
            self.skipTest("restricted runner does not permit Unix listeners")
        path = self.root / "other.sock"
        proc = subprocess.Popen([sys.executable, "-m", "verbum.daemon", "--root",
                                 str(self.root / "other"), "--socket", str(path)])
        try:
            client = Client(path, activate=False)
            deadline = time.monotonic() + 5
            while True:
                try:
                    self.assertEqual(client.health()["status"], "ok")
                    break
                except OSError:
                    if proc.poll() is not None or time.monotonic() > deadline:
                        raise
                    time.sleep(.05)
            self.assertEqual(client.list(), [])
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(path.exists())
