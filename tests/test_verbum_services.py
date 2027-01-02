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
from urllib.request import Request, urlopen
from urllib.parse import urlencode

from verbum.api import APIHTTPServer, load_token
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

    @contextlib.contextmanager
    def http_server(self, scope=None):
        token = "a" * 43
        with APIHTTPServer(("127.0.0.1", 0), self.client, token, scope) as http:
            thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval": .01})
            thread.start()
            base = f"http://127.0.0.1:{http.server_port}"

            def fetch(path, params=None, *, auth=True, status=200, method="GET"):
                url = base + path + ("?" + urlencode(params) if params else "")
                headers = {"Authorization": "Bearer " + (token if auth is True else auth)} if auth else {}
                req = Request(url, headers=headers, method=method)
                try:
                    response = urlopen(req, timeout=5)
                except HTTPError as err:
                    response = err
                with response:
                    self.assertEqual(response.code, status, url)
                    raw = response.read()
                    self.assertEqual(response.headers["X-Verbum-API-Version"], "1.0")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    if response.headers.get_content_type() == "application/json" and raw:
                        return json.loads(raw), response.headers
                    return raw, response.headers
            try:
                yield fetch, http
            finally:
                http.shutdown()
                thread.join(3)

    def test_http_health_and_auth(self):
        with self.http_server() as (fetch, http):
            health, _ = fetch("/health", auth=False)
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["api_version"], "1.0")
            self.assertEqual(fetch("/v1", auth=False)[0]["api_version"], "1.0")
            self.assertEqual(fetch("/search", {"q":"casa"}, status=404)[0]["error"]["code"], "not_found")
            for auth in (False, "b"*43):
                data, headers = fetch("/v1/search", {"q": "casa"}, auth=auth, status=401)
                self.assertEqual(data["error"]["code"], "unauthorized")
                self.assertIn("Bearer", headers["WWW-Authenticate"])
            data, headers = fetch("/v1/search", status=405, method="POST")
            self.assertEqual(headers["Allow"], "GET, HEAD")
            self.assertEqual(data["error"]["code"], "method_not_allowed")
            http.client = Client(self.root / "missing.sock", activate=False)
            http.api.client = http.client
            self.assertEqual(fetch("/v1/health", auth=False, status=503)[0]["status"], "unavailable")
            err, _ = fetch("/v1/dictionaries", status=503)
            self.assertEqual(err["error"]["code"], "backend_unavailable")
            self.assertNotIn(str(self.root), json.dumps(err))

    def test_http_lexical_routes(self):
        self.client.refresh_folder(self.compiled)
        with self.http_server() as (fetch, _):
            source = fetch("/v1/dictionaries", {"language": "pt", "category": "general"})[0]["items"][0]
            self.assertEqual(source["slug"], self.slug)
            self.assertEqual(source["category"], "general")
            self.assertEqual(source["search_url"], "/v1/dictionaries/"+source["id"]+"/search")
            self.assertEqual(source["language_families"], ["pt"])
            self.assertNotIn(str(self.root), json.dumps(source))
            self.assertNotIn("path", source)
            self.assertEqual(fetch("/v1/dictionaries/"+source["id"])[0], source)
            self.assertEqual(fetch("/v1/dictionaries", {"language": "en"})[0]["count"], 0)
            self.assertEqual(fetch("/v1/languages")[0]["items"], [{"code":"pt","dictionary_count":1}])
            categories = fetch("/v1/categories")[0]["items"]
            self.assertEqual(next(x["dictionary_count"] for x in categories if x["id"]=="general"), 1)
            for mode, q in (("exact","casa"), ("prefix","cas"), ("fulltext","Habitação"), ("smart","casa")):
                data, _ = fetch("/v1/search", {"q":q,"mode":mode,"dictionary":source["id"]})
                self.assertTrue(data["results"], mode)
                self.assertEqual(data["results"][0]["entry"]["lemma"], "casa")
                self.assertEqual(data["scope"], "dictionary")
                self.assertEqual(data["dictionary"], self.slug)
                self.assertEqual(data["dictionary_id"], source["id"])
            p1, _ = fetch(source["search_url"], {"q":"cas","mode":"prefix","limit":1,"window":10})
            self.assertEqual(p1["available_in_window"], 2)
            self.assertEqual(p1["next_offset"], 1)
            p2, _ = fetch(source["search_url"], {"q":"cas","mode":"prefix","limit":1,"window":10,"offset":1})
            self.assertEqual(p2["results"][0]["entry"]["lemma"], "casar")
            self.assertIsNone(p2["next_offset"])
            hit = p1["results"][0]
            item, _ = fetch(hit["url"])
            self.assertEqual(item["entry_id"], hit["entry_id"])
            self.assertEqual(fetch("/v1/entries/"+str(hit["entry_id"]), {"dictionary":source["id"]})[0], item)
            pages = fetch(source["url"]+"/entries", {"page_size":1,"page":1})[0]
            self.assertEqual(pages["total"], 2)
            self.assertEqual(pages["hits"][0]["entry"]["lemma"], "casar")
            jump = fetch(source["url"]+"/entries", {"page_size":1,"seek":"casar"})[0]
            self.assertEqual(jump["page"], 1)
            media = fetch(hit["url"]+"/media")[0]["items"]
            self.assertEqual(media, hit["entry"]["media"])
            self.assertEqual(len(media), 1)
            self.assertNotIn("sha256", media[0])
            raw, headers = fetch(media[0]["url"])
            self.assertEqual(raw, b"ID3synthetic")
            self.assertEqual(headers["Content-Type"], "audio/mpeg")
            raw, headers = fetch(media[0]["url"], method="HEAD")
            self.assertEqual(raw, b"")
            self.assertEqual(int(headers["Content-Length"]), len(b"ID3synthetic"))
            fetch(hit["url"]+"/media/99", status=404)
            fetch(source["url"]+"/entries/999", status=404)
            fetch("/v1/dictionaries/missing", status=404)
            for path, params in (("/v1/search", {}), (source["search_url"], {"q":"casa","limit":0}),
                                 (source["search_url"], {"q":"casa","mode":"invalid"}),
                                 (source["search_url"], {"q":"casa","offset":100}),
                                 (source["search_url"], {"q":"casa","category":"invalid"}),
                                 (source["search_url"]+"?q=casa&q=casar", None),
                                 (source["search_url"]+"?q=%XX", None),
                                 (source["search_url"], {"q":"casa","path":"/tmp"}),
                                 (source["url"]+"/entries", {"page":0,"seek":"casa"})):
                data, _ = fetch(path, params, status=400)
                self.assertEqual(data["error"]["code"], "invalid_request")

    def test_http_category_and_scope(self):
        builder = Registry(self.root / "builder2")
        result = builder.import_entries(
            dict(title="Synonyms", language="pt-br", origin="synonyms", function="synonyms", license="CC0"),
            [{"lemma":"casa","definition":"Morada"}])
        other = result["slug"]
        convert_dictionary(builder, other, self.compiled)
        self.client.refresh_folder(self.compiled)
        with self.http_server() as (fetch, _):
            self.assertEqual(fetch("/v1/dictionaries")[0]["count"], 2)
            # Two real sources contain the same headword. Selecting a
            # dictionary by path, UUID or selector must never mix results.
            sources = {m["slug"]:m for m in fetch("/v1/dictionaries")[0]["items"]}
            for slug in (self.slug, other):
                source = sources[slug]
                for path, params in ((source["search_url"], {"q":"casa","mode":"exact"}),
                                     (source["url"]+"/search", {"q":"casa","mode":"exact"}),
                                     ("/v1/search", {"q":"casa","mode":"exact","dictionary":slug}),
                                     ("/v1/search", {"q":"casa","mode":"exact","dictionary":source["id"]})):
                    data = fetch(path, params)[0]
                    self.assertEqual(data["dictionary"], slug)
                    self.assertEqual(data["dictionary_id"], source["id"])
                    self.assertEqual([hit["dictionary"] for hit in data["results"]], [slug])
                empty = fetch(source["search_url"], {"q":"nonexistent","mode":"exact"})[0]
                self.assertEqual(empty["count"], 0)
                self.assertEqual(empty["dictionary"], slug)
            for path, params in (("/v1/search", {"q":"casa"}),
                                 ("/v1/search", {"q":"casa","scope":"unknown"}),
                                 ("/v1/search", {"q":"casa","dictionary":other,"scope":"all"}),
                                 (sources[other]["search_url"], {"q":"casa","scope":"all"}),
                                 (sources[other]["search_url"], {"q":"casa","dictionary":self.slug}),
                                 ("/v1/synonyms", {"q":"casa"}),
                                 ("/v1/synonyms", {"q":"casa","dictionary":self.slug})):
                with patch.object(self.client, "search", side_effect=AssertionError("unexpected search")):
                    fetch(path, params, status=400)
            all_sources = fetch("/v1/search", {"q":"casa","mode":"exact","scope":"all"})[0]
            self.assertEqual(all_sources["scope"], "all")
            self.assertIsNone(all_sources["dictionary_id"])
            self.assertEqual({hit["dictionary"] for hit in all_sources["results"]}, {self.slug, other})
            fetch("/v1/dictionaries/missing/search", {"q":"casa"}, status=404)
            hits = fetch("/v1/synonyms", {"q":"casa","dictionary":other})[0]["results"]
            self.assertEqual([hit["dictionary"] for hit in hits], [other])
            self.assertEqual(fetch("/v1/regency", {"q":"casa","scope":"all"})[0]["count"], 0)
            fetch("/v1/regency", {"q":"casa","category":"general","scope":"all"}, status=400)
            hidden_url = hits[0]["url"]
        with self.http_server([self.slug]) as (fetch, _):
            self.assertEqual(fetch("/v1/dictionaries")[0]["count"], 1)
            self.assertEqual(fetch("/v1/search", {"q":"casa","mode":"exact","scope":"all"})[0]["count"], 1)
            self.assertEqual(fetch("/v1/synonyms", {"q":"casa","scope":"all"})[0]["count"], 0)
            fetch("/v1/dictionaries/"+other+"/search", {"q":"casa"}, status=404)
            fetch("/v1/dictionaries/"+other, status=404)
            fetch(hidden_url, status=404)
            fetch("/v1/search", {"q":"casa","dictionary":other}, status=404)

    def test_remote_reader(self):
        from verbum.remote import RemoteClient, server_url
        self.client.refresh_folder(self.compiled)
        with self.http_server() as (fetch, http):
            reader = RemoteClient(f"http://127.0.0.1:{http.server_port}", "a"*43)
            sources = reader.connect()
            self.assertEqual([m["slug"] for m in sources], [self.slug])
            hits = reader.search("casa", dictionary=self.slug, mode="exact")
            self.assertEqual(hits[0]["entry"]["lemma"], "casa")
            self.assertEqual(len(reader.search("casa", mode="exact")), 1)
            first = reader.browse_entry(self.slug, letter="C", edge="first")
            self.assertEqual(first["entry"]["lemma"], "casa")
            last = reader.browse_entry(self.slug, letter="C", edge="last")
            self.assertEqual(last["entry"]["lemma"], "casar")
            self.assertEqual(reader.browse_entry(self.slug, first["entry_id"], direction=1)["entry_id"], last["entry_id"])
            self.assertIsNone(reader.browse_entry(self.slug, last["entry_id"], direction=1))
            self.assertIsNone(reader.browse_entry(self.slug, letter="Z"))
            window = reader.browse_window(self.slug, last["entry_id"], before=1, after=0)
            self.assertEqual(window["entry_id"], last["entry_id"])
            self.assertEqual(len(window["hits"]), 2)
            self.assertEqual(reader.get_media(self.slug, first["entry_id"], 0), (b"ID3synthetic", "audio/mpeg"))
            fetch("/v1/dictionaries/"+self.slug+"/navigate", {"letter":"C","entry_id":first["entry_id"]}, status=400)
            fetch("/v1/dictionaries/"+self.slug+"/browse-window", {"before":101}, status=400)
            with self.assertRaises(ValueError):
                RemoteClient(reader.url, "b"*43).connect()
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(ImportCancelled):
                reader.search("casa", cancel=cancel)
        for url in ("http://192.168.1.9:8765", "http://example.org", "https://user:pass@example.org",
                    "https://example.org?token=abc", "file:///tmp"):
            with self.assertRaises(ValueError):
                server_url(url)
        self.assertEqual(server_url("https://nas.local/verbum/"),"https://nas.local/verbum")

    def test_openapi(self):
        with self.http_server() as (fetch, _):
            spec, _ = fetch("/v1/openapi.json", auth=False)
            self.assertEqual(spec["info"]["version"], "1.0")
            self.assertEqual(spec["openapi"], "3.0.3")
            self.assertEqual(len(spec["paths"]), 24)
            self.assertIn("/v1/dictionaries/{dictionary}/search", spec["paths"])
            self.assertIn("/v1/search", spec["paths"])
            self.assertEqual(spec["paths"]["/v1/health"]["get"]["security"], [])
            self.assertNotIn("security", spec["paths"]["/v1/search"]["get"])
            def check_refs(obj):
                if isinstance(obj, dict):
                    if "$ref" in obj:
                        target = spec
                        for part in obj["$ref"][2:].split("/"):
                            target = target[part]
                    for value in obj.values():
                        check_refs(value)
                elif isinstance(obj, list):
                    for value in obj:
                        check_refs(value)
            check_refs(spec)
            for ops in spec["paths"].values():
                self.assertEqual(set(ops), {"get","head"})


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


class TokenTests(unittest.TestCase):
    def test_random_token_and_reject_unsafe_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"config"/"api-token"
            token = load_token(path)
            self.assertGreaterEqual(len(token),32)
            self.assertEqual(load_token(path),token)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                load_token(path)
            path.chmod(0o600)
            symlink = path.with_name("link")
            symlink.symlink_to(path)
            with self.assertRaises(OSError):
                load_token(symlink)
            path.write_text("invalid")
            with self.assertRaises(ValueError):
                load_token(path)
