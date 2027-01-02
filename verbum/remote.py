"""Read-only HTTP reader for an explicitly selected Verbum API server."""
import ipaddress
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .core import ImportCancelled

TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")
MAX_RESPONSE = 64 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward an Authorization header to another origin.
        return None


def server_url(value):
    try:
        url = urlsplit(value.strip())
        if not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
            raise ValueError
        port = url.port
        if url.scheme not in ("https", "http"):
            raise ValueError
        if url.scheme == "http":
            host = url.hostname.lower()
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host == "localhost"
            if not local:
                raise ValueError("Use HTTPS para acessar um servidor remoto; HTTP só é permitido no loopback (ou túnel SSH).")
        if any(ord(c) < 32 or c.isspace() for c in value.strip()):
            raise ValueError
        # A reverse proxy may expose Verbum under an explicit path prefix.
        return urlunsplit((url.scheme, url.netloc, url.path.rstrip("/"), "", ""))
    except (ValueError, AttributeError) as exc:
        if str(exc).startswith("Use HTTPS"):
            raise
        raise ValueError("Informe a URL base do servidor, por exemplo https://nas.local/verbum.") from None


class RemoteClient:
    remote = True

    def __init__(self, url, token):
        self.url = server_url(url)
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError("Informe o token Bearer do servidor Verbum.")
        self._token = token
        self._ids = {}
        # No environment forwarding proxy, no redirects; HTTPS verifies
        # the host and certificate using the system trust store.
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    def _get(self, path, params=None, *, binary=False, cancel=None, timeout=35):
        if cancel is not None and cancel.is_set():
            raise ImportCancelled("Consulta cancelada")
        request = Request(self.url + path + ("?" + urlencode(params) if params else ""),
                          headers={"Authorization": "Bearer " + self._token,
                                   "Accept": "*/*" if binary else "application/json"})
        try:
            with self._opener.open(request, timeout=timeout) as response:
                mime = response.headers.get_content_type()
                data = response.read(MAX_RESPONSE + 1)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code == 401:
                raise ValueError("Token inválido ou não autorizado pelo servidor Verbum.") from None
            raise OSError(f"Servidor Verbum retornou HTTP {code}.") from None
        except (URLError, OSError):
            raise OSError("Não foi possível conectar ao servidor Verbum. Verifique a URL, a rede e o certificado HTTPS.") from None
        if cancel is not None and cancel.is_set():
            raise ImportCancelled("Consulta cancelada")
        if len(data) > MAX_RESPONSE:
            raise ValueError("Resposta do servidor excede o limite do cliente.")
        if binary:
            if not mime.startswith(("audio/", "image/")):
                raise ValueError("Tipo de mídia inesperado.")
            return data, mime
        if mime != "application/json":
            raise ValueError("O servidor não retornou JSON.")
        try:
            return json.loads(data)
        except (ValueError, UnicodeError):
            raise ValueError("Resposta JSON inválida do servidor.") from None

    def health(self):
        data = self._get("/v1/health", timeout=8)
        if not isinstance(data, dict) or data.get("status") != "ok" or data.get("api_version") != "1.0":
            raise ValueError("O servidor não oferece a API Verbum 1.0.")
        return data

    def connect(self):
        self.health()
        schema = self._get("/v1/openapi.json", timeout=8)
        paths = schema.get("paths", {}) if isinstance(schema, dict) else {}
        if not all("/v1/dictionaries/{dictionary}/"+name in paths for name in ("browse-window", "navigate")):
            raise ValueError("Atualize o servidor Verbum para a revisão com navegação remota (0.5.0-93 ou posterior).")
        return self.list()

    def list(self, **filters):
        data = self._get("/v1/dictionaries", {k:v for k,v in filters.items() if v is not None})
        items = data["items"]
        if not isinstance(items, list) or not all(isinstance(m, dict) and isinstance(m.get("slug"), str)
                                                 and isinstance(m.get("id"), str) for m in items):
            raise ValueError("Catálogo remoto inválido.")
        if not filters:
            self._ids = {m["slug"]: m["id"] for m in items}
        return items

    def _dictionary(self, dictionary):
        return "/v1/dictionaries/" + quote(self._ids.get(dictionary, dictionary), safe="")

    @staticmethod
    def _hit(hit):
        if hit is not None:
            for ref in hit["entry"].get("media", []):
                if ref.get("fullsize_url"):
                    ref["fullsize"] = True
        return hit

    def search(self, query, *, dictionary=None, mode="smart", limit=100, cancel=None, **filters):
        if not 1 <= limit <= 100:
            raise ValueError("O cliente remoto aceita até 100 resultados por consulta.")
        path = self._dictionary(dictionary) + "/search" if dictionary else "/v1/search"
        params = {"q":query,"mode":mode,"limit":limit,"window":max(100,limit)}
        if not dictionary:
            params["scope"] = "all"
        params.update({k:v for k,v in filters.items() if v is not None})
        return [self._hit(hit) for hit in self._get(path, params, cancel=cancel)["results"]]

    def browse_entry(self, dictionary, entry_id=None, *, letter=None, direction=0, edge="first"):
        params = {"letter":letter,"edge":edge} if letter is not None else {"direction":direction}
        if entry_id is not None:
            params["entry_id"] = entry_id
        return self._hit(self._get(self._dictionary(dictionary)+"/navigate", params)["hit"])

    def browse_window(self, dictionary, entry_id=None, *, before=20, after=59):
        params = {"before":before,"after":after}
        if entry_id is not None:
            params["entry_id"] = entry_id
        data = self._get(self._dictionary(dictionary)+"/browse-window", params)
        data["hits"] = [self._hit(hit) for hit in data["hits"]]
        return data

    def get_media(self, dictionary, entry_id, index, fullsize=False):
        path = self._dictionary(dictionary)+f"/entries/{int(entry_id)}/media/{int(index)}"
        return self._get(path, {"fullsize":"true" if fullsize else "false"}, binary=True)
