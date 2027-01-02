"""Verbum HTTP API 1.0 — read-only, authenticated, local gateway to verbumd."""
import argparse
import hmac
import json
import os
import re
import secrets
import stat
import sys
import threading
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__
from .client import Client
from .core import ImportCancelled
from .taxonomy import CATEGORIES, CATEGORY_NAMES, category_for, language_tag

API_VERSION = "1.0"
DEFAULT_PORT = 8765
RPC_TIMEOUT = 30
MAX_WINDOW = 1000
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")
IDENTIFIER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
MEDIA_TYPE = re.compile(r"(?:audio|image)/[A-Za-z0-9.+-]+\Z")
FILTERS = {"language", "origin", "function", "category"}
SPECIALIZED = {"synonyms": "synonyms", "etymology": "etymological",
               "phonetics": "phonetic", "regency": "regency",
               "orthography": "orthographic", "translations": "bilingual"}
MODES = {"smart", "exact", "prefix", "fulltext"}


def token_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "verbum" / "api-token"


def load_token(path):
    """Create a private random token if absent; reject unsafe existing files."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(32) + "\n")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("API token file must be a regular file owned by this user, mode 0600")
        raw = file.read(130)
    try:
        value = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        raise ValueError("Invalid API token file") from None
    if not TOKEN_PATTERN.fullmatch(value):
        raise ValueError("Invalid API token file: expected a 32–128 character URL-safe token")
    return value


class APIError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def bad(message):
    raise APIError(400, "invalid_request", message)


def not_found(message="Resource not found"):
    raise APIError(404, "not_found", message)


def backend_error():
    return APIError(503, "backend_unavailable", "The lexical service is unavailable or could not complete the request")


def identifier(value, name="dictionary"):
    if not isinstance(value, str) or len(value) > 200 or not IDENTIFIER.fullmatch(value):
        bad(f"Invalid {name}")
    return value


def number(value, name, low, high):
    if not isinstance(value, str) or len(value) > 19 or not re.fullmatch(r"[0-9]+", value):
        bad(f"{name} must be an integer between {low} and {high}")
    n = int(value)
    if not low <= n <= high:
        bad(f"{name} must be an integer between {low} and {high}")
    return n


def query_text(value, name):
    value = value.strip()
    if not value or len(value) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        bad(f"{name} must contain 1–256 printable characters")
    return value


def only(params, allowed):
    unknown = set(params) - allowed
    if unknown:
        bad("Unknown query parameter: " + sorted(unknown)[0])


def filter_args(params, scope=None):
    result = {}
    if "language" in params:
        lang = identifier(params["language"].lower(), "language")
        result["language" if "-" in lang else "language_family"] = lang
    for name in ("origin", "function"):
        if name in params:
            result[name] = identifier(params[name], name)
    if "category" in params:
        if params["category"] not in CATEGORY_NAMES:
            bad("Unknown lexical category")
        result["category"] = params["category"]
    if scope is not None:
        result["allowed_dictionaries"] = scope
    return result


def families(manifest):
    return language_tag(manifest)[1:-1].split("-")


def dictionary_url(slug):
    return "/v1/dictionaries/" + quote(slug, safe="")


def entry_url(slug, entry_id):
    return dictionary_url(slug) + f"/entries/{entry_id}"


def dictionary_view(m):
    """Do not expose storage paths, import settings, or arbitrary manifest fields."""
    extra = m.get("languages", [])
    if isinstance(extra, str):
        extra = [extra]
    if not isinstance(extra, (list, tuple)):
        extra = []
    declared = list(dict.fromkeys(x for x in [m.get("language"), *extra] if isinstance(x, str)))
    result = {k: m.get(k) for k in ("id", "slug", "title", "language", "origin", "function",
                                    "format_version", "license")}
    for key in ("edition", "edition_title", "license_type", "display_name"):
        if isinstance(m.get(key), str):
            result[key] = m[key]
    reference = m.get("license_reference")
    if isinstance(reference, str):
        try:
            parsed = urlsplit(reference)
            if parsed.scheme in ("http", "https") and parsed.netloc:
                result["license_reference"] = reference
        except ValueError:
            pass
    result.update(languages=declared, language_families=families(m), category=category_for(m),
                  redistributable=m.get("distribution", {}).get("redistributable") is True,
                  url=dictionary_url(m["slug"]),
                  search_url=dictionary_url(m["id"]) + "/search")
    return result


def media_view(ref, index, url):
    result = {"index": index, "type": ref.get("type"), "mime": ref.get("mime"),
              "url": f"{url}/media/{index}"}
    if ref.get("archive") in {"gb_hwd_pron", "us_hwd_pron", "exa_pron", "sfx", "sound", "picture"}:
        result["archive"] = ref["archive"]
    if ref.get("fullsize_sha256"):
        result["fullsize_url"] = result["url"] + "?fullsize=true"
        result["fullsize_mime"] = ref.get("fullsize_mime")
    return result


def hit_view(hit, default_match):
    slug, entry_id = hit["dictionary"], hit["entry_id"]
    url = entry_url(slug, entry_id)
    entry = dict(hit["entry"])
    entry["media"] = [media_view(ref, i, url) for i, ref in enumerate(entry.get("media", []))]
    result = {"dictionary": slug, "entry_id": entry_id, "match": hit.get("match", default_match),
              "entry": entry, "url": url}
    if "index" in hit:
        result["index"] = hit["index"]
    return result


class LexicalAPI:
    """Explicit HTTP-to-IPC adapter; no file paths, arbitrary RPCs or write operations."""
    def __init__(self, client, scope=None):
        self.client = client
        self.scope = scope

    def rpc(self, method, *args, **kwargs):
        try:
            return method(*args, timeout=RPC_TIMEOUT, **kwargs)
        except (OSError, ImportCancelled):
            raise backend_error() from None
        except ValueError as exc:
            # The private IPC protocol predates typed errors. Map only known
            # missing-resource errors; never relay a raw exception over HTTP.
            message = str(exc)
            if message.startswith("Unknown dictionary:") or message in {
                    "Verbete não encontrado no dicionário", "Unknown entry ID",
                    "Unknown media index", "Missing VLF resource",
                    "Recurso não incorporado; reconstrua o dicionário para incorporar a mídia.",
                    "Recurso não incorporado; converta a base original para VLF."}:
                not_found()
            raise backend_error() from None

    def dictionaries(self, params):
        return self.rpc(self.client.list, **filter_args(params, self.scope))

    def dictionary(self, value):
        identifier(value)
        for m in self.dictionaries({}):
            if value in (m["slug"], m["id"]):
                return m
        not_found("Dictionary not found")

    def search(self, params, category=None, *, manifest=None):
        # Never silently search every dictionary. A scoped path or an explicit
        # query selector is required; an all-sources search is opt-in.
        selectors = {"dictionary", "scope"}
        allowed = FILTERS | {"q", "mode", "limit", "offset", "window"}
        only(params, allowed | selectors if manifest is None else allowed)
        if manifest is None:
            if "dictionary" in params and "scope" in params:
                bad("Use dictionary or scope=all, not both")
            if "dictionary" in params:
                manifest = self.dictionary(params["dictionary"])
            elif params.get("scope") != "all":
                bad("Select a dictionary by slug or UUID, or explicitly use scope=all")
        if category and manifest is not None and category_for(manifest) != category:
            bad("Selected dictionary does not belong to this lexical category")
        if "q" not in params:
            bad("Missing q")
        query = query_text(params["q"], "q")
        mode = params.get("mode", "exact" if category else "smart")
        if mode not in MODES:
            bad("Unknown search mode")
        limit = number(params.get("limit", "20"), "limit", 1, 100)
        offset = number(params.get("offset", "0"), "offset", 0, MAX_WINDOW - 1)
        window = number(params.get("window", "100"), "window", 1, MAX_WINDOW)
        if offset >= window or limit > window:
            bad("offset must be smaller than window, and limit must not exceed window")
        filters = filter_args(params, self.scope)
        if category:
            if "category" in filters and filters["category"] != category:
                bad("category conflicts with specialized endpoint")
            filters["category"] = category
        if manifest is not None:
            # Use the unique ID for the RPC, so an edition replaced during
            # lookup cannot be accessed under a reused slug.
            filters["dictionary"] = manifest["id"]
        hits = self.rpc(self.client.search, query, mode=mode, limit=window, **filters)
        end = min(offset + limit, len(hits))
        results = [hit_view(hit, mode) for hit in hits[offset:end]]
        return {"query": query, "mode": mode, "limit": limit, "offset": offset, "window": window,
                "scope": "dictionary" if manifest is not None else "all",
                "dictionary": manifest["slug"] if manifest is not None else None,
                "dictionary_id": manifest["id"] if manifest is not None else None,
                "count": len(results), "available_in_window": len(hits),
                "window_full": len(hits) == window,
                "next_offset": end if end < len(hits) else None, "results": results}

    def entry(self, manifest, entry_id):
        hit = self.rpc(self.client.browse_entry, manifest["id"], entry_id)
        if hit is None:
            not_found("Entry not found")
        return hit_view(hit, "browse")

    def browse(self, manifest, params):
        only(params, {"page", "page_size", "seek"})
        page = number(params.get("page", "0"), "page", 0, 10**7)
        size = number(params.get("page_size", "20"), "page_size", 1, 100)
        seek = query_text(params["seek"], "seek") if "seek" in params else None
        if seek is not None and "page" in params:
            bad("Use either page or seek")
        data = self.rpc(self.client.browse, manifest["id"], page=page, page_size=size, seek=seek)
        return {**data, "hits": [hit_view(hit, "browse") for hit in data["hits"]]}

    def browse_window(self, manifest, params):
        only(params, {"entry_id", "before", "after"})
        entry_id = number(params["entry_id"], "entry_id", 1, 2**63-1) if "entry_id" in params else None
        before = number(params.get("before", "20"), "before", 0, 100)
        after = number(params.get("after", "59"), "after", 0, 100)
        data = self.rpc(self.client.browse_window, manifest["id"], entry_id, before=before, after=after)
        return {**data, "hits": [hit_view(hit, "browse") for hit in data["hits"]]}

    def navigate(self, manifest, params):
        only(params, {"entry_id", "direction", "letter", "edge"})
        if "letter" in params:
            if "entry_id" in params or "direction" in params:
                bad("Use letter or entry_id/direction, not both")
            letter = params["letter"].upper()
            edge = params.get("edge", "first")
            if not re.fullmatch(r"[A-Z#]", letter) or edge not in ("first", "last"):
                bad("Invalid letter or edge")
            hit = self.rpc(self.client.browse_entry, manifest["id"], letter=letter, edge=edge)
        else:
            if "edge" in params:
                bad("edge requires letter")
            direction = params.get("direction", "0")
            if direction not in ("-1", "0", "1") or direction != "0" and "entry_id" not in params:
                bad("Invalid direction; an adjacent entry requires entry_id")
            entry_id = number(params["entry_id"], "entry_id", 1, 2**63-1) if "entry_id" in params else None
            hit = self.rpc(self.client.browse_entry, manifest["id"], entry_id, direction=int(direction))
        return {"hit": hit_view(hit, "browse") if hit else None}

    def route(self, parts, params):
        """Return (JSON result, optional MIME) or (binary result, MIME)."""
        if parts == ["v1", "dictionaries"]:
            only(params, FILTERS)
            items = [dictionary_view(m) for m in self.dictionaries(params)]
            return {"count": len(items), "items": items}, None
        if parts == ["v1", "languages"]:
            only(params, set())
            counts = Counter(code for m in self.dictionaries({}) for code in set(families(m)))
            items = [{"code": code, "dictionary_count": count} for code, count in sorted(counts.items())]
            return {"count": len(items), "items": items}, None
        if parts == ["v1", "categories"]:
            only(params, set())
            counts = Counter(category_for(m) for m in self.dictionaries({}))
            items = [{"id": key, "name": title, "dictionary_count": counts[key]} for key, title in CATEGORIES]
            return {"count": len(items), "items": items}, None
        if parts == ["v1", "search"]:
            return self.search(params), None
        if len(parts) == 2 and parts[0] == "v1" and parts[1] in SPECIALIZED:
            return self.search(params, SPECIALIZED[parts[1]]), None
        if len(parts) == 3 and parts[:2] == ["v1", "entries"]:
            only(params, {"dictionary"})
            if "dictionary" not in params:
                bad("Missing dictionary")
            m = self.dictionary(params["dictionary"])
            return self.entry(m, number(parts[2], "entry_id", 1, 2**63-1)), None
        if len(parts) >= 3 and parts[:2] == ["v1", "dictionaries"]:
            m = self.dictionary(parts[2])
            if len(parts) == 3:
                only(params, set())
                return dictionary_view(m), None
            if len(parts) == 4 and parts[3] == "search":
                return self.search(params, manifest=m), None
            if len(parts) == 4 and parts[3] == "browse-window":
                return self.browse_window(m, params), None
            if len(parts) == 4 and parts[3] == "navigate":
                return self.navigate(m, params), None
            if parts[3] == "entries":
                if len(parts) == 4:
                    return self.browse(m, params), None
                entry_id = number(parts[4], "entry_id", 1, 2**63-1)
                if len(parts) == 5:
                    only(params, set())
                    return self.entry(m, entry_id), None
                if parts[5] == "media" and len(parts) in (6, 7):
                    if len(parts) == 6:
                        only(params, set())
                        resources = self.entry(m, entry_id)["entry"]["media"]
                        return {"count": len(resources), "items": resources}, None
                    only(params, {"fullsize"})
                    index = number(parts[6], "media_index", 0, 2**31-1)
                    flag = params.get("fullsize", "false")
                    if flag not in ("true", "false"):
                        bad("fullsize must be true or false")
                    refs = self.entry(m, entry_id)["entry"]["media"]
                    if index >= len(refs) or flag == "true" and "fullsize_url" not in refs[index]:
                        not_found("Media not found")
                    data, mime = self.rpc(self.client.get_media, m["id"], entry_id, index, flag == "true")
                    if not isinstance(mime, str) or not MEDIA_TYPE.fullmatch(mime):
                        raise APIError(415, "unsupported_media_type", "Unsupported VLF resource type")
                    return data, mime
        not_found()


class Handler(BaseHTTPRequestHandler):
    server_version = "VerbumAPI/1.0"
    sys_version = ""
    timeout = 10

    def log_message(self, *_):
        # The request URL may contain private search terms. Never log it.
        pass

    def log_request(self, code="-", size="-"):
        print(f"verbum-api HTTP {code}", file=sys.stderr)

    def send_payload(self, status, body, mime=None, headers=()):
        data = body if mime else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime or "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Verbum-API-Version", API_VERSION)
        if mime:
            self.send_header("Content-Disposition", "attachment")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def error_payload(self, error):
        headers = []
        if error.status == 401:
            headers.append(("WWW-Authenticate", 'Bearer realm="Verbum"'))
        if error.status == 405:
            headers.append(("Allow", "GET, HEAD"))
        self.send_payload(error.status, {"error": {"code": error.code, "message": error.message}}, headers=headers)

    def send_error(self, code, message=None, explain=None):
        # BaseHTTPRequestHandler uses this for unrecognized HTTP methods.
        if code == 501:
            self.error_payload(APIError(405, "method_not_allowed", "Only GET and HEAD are supported"))
        else:
            self.error_payload(APIError(code, "http_error", "Invalid HTTP request"))

    def authorized(self):
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1:
            return False
        scheme, sep, credential = values[0].partition(" ")
        return (scheme.lower() == "bearer" and bool(sep) and
                TOKEN_PATTERN.fullmatch(credential) is not None and
                hmac.compare_digest(credential, self.server.token))

    def target(self):
        if len(self.path) > 8192:
            raise APIError(414, "uri_too_long", "Request target too long")
        if re.search(r"%(?![0-9a-fA-F]{2})", self.path):
            bad("Invalid URL encoding")
        try:
            url = urlsplit(self.path)
            if url.scheme or url.netloc or url.fragment or not url.path.startswith("/"):
                bad("Invalid request target")
            parts = [unquote(p, encoding="utf-8", errors="strict") for p in url.path[1:].split("/")]
            # Python 3.9 strict parsing rejects an empty query string.
            parsed = (parse_qs(url.query, keep_blank_values=True, strict_parsing=True,
                               encoding="utf-8", errors="strict", max_num_fields=16)
                      if url.query else {})
        except (ValueError, UnicodeError):
            bad("Invalid URL or query string")
        if any(len(values) != 1 for values in parsed.values()):
            bad("Repeated query parameter")
        return parts, {key: values[0] for key, values in parsed.items()}

    def do_GET(self):
        try:
            parts, params = self.target()
            if parts in (["health"], ["v1", "health"]):
                only(params, set())
                try:
                    health = self.server.client.health()
                    if health.get("status") != "ok":
                        raise OSError("unhealthy")
                    body = {"status": "ok", "version": health.get("version", __version__),
                            "api_version": API_VERSION}
                    self.send_payload(200, body)
                except (OSError, ValueError):
                    self.send_payload(503, {"status": "unavailable", "api_version": API_VERSION})
                return
            if parts in (["openapi.json"], ["v1", "openapi.json"]):
                only(params, set())
                self.send_payload(200, self.server.openapi)
                return
            if parts == ["v1"]:
                only(params, set())
                self.send_payload(200, {"api_version": API_VERSION, "version": __version__,
                                        "openapi": "/v1/openapi.json", "health": "/v1/health"})
                return
            if parts[0] != "v1":
                not_found()
            if not self.authorized():
                raise APIError(401, "unauthorized", "A valid Bearer token is required")
            data, mime = self.server.api.route(parts, params)
            self.send_payload(200, data, mime)
        except APIError as error:
            self.error_payload(error)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            # Unexpected internal failures are intentionally opaque to clients.
            self.error_payload(APIError(500, "internal_error", "Internal server error"))

    do_HEAD = do_GET

    def method_not_allowed(self):
        self.error_payload(APIError(405, "method_not_allowed", "Only GET and HEAD are supported"))

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = method_not_allowed


class APIHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, client, token, scope=None):
        self.client = client
        self.token = token
        self.api = LexicalAPI(client, scope)
        self.openapi = json.loads(Path(__file__).with_name("openapi.json").read_text(encoding="utf-8"))
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            # Bound concurrent request threads even for unauthenticated callers.
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="verbum-api")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--token-file", type=Path, default=token_path())
    parser.add_argument("--allow-dictionary", action="append", metavar="SLUG_OR_UUID",
                        help="Restrict access to these registered dictionaries (repeatable)")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.allow_dictionary:
        try:
            for value in args.allow_dictionary:
                identifier(value)
        except APIError as exc:
            parser.error(exc.message)
    try:
        token = load_token(args.token_file)
        # Loopback-only. External access must use an explicitly configured
        # authenticated TLS reverse proxy or SSH tunnel.
        with APIHTTPServer(("127.0.0.1", args.port), Client(), token, args.allow_dictionary) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError) as exc:
        parser.exit(1, f"verbum-api: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
