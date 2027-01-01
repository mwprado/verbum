"""Private local transport for the reader; not the public HTTP API."""
import base64
import json
import os
import socket
import subprocess
import threading
from pathlib import Path

from .core import ImportCancelled

MAX_REQUEST = 1024 * 1024


def socket_path():
    override = os.environ.get("VERBUM_SOCKET")
    if override:
        return override
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        raise OSError("XDG_RUNTIME_DIR ausente; inicie verbumd --socket ou use --root para consulta local.")
    return str(Path(runtime) / "verbumd.sock")


class Client:
    """Each call has its own Unix connection, so concurrent reads stay independent."""

    def __init__(self, path=None, *, activate=True):
        self.path = os.fspath(path) if path is not None else socket_path()
        self.activate = activate and path is None and not os.environ.get("VERBUM_SOCKET")

    def _connect(self):
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            conn.settimeout(5)
            try:
                conn.connect(self.path)
            except (FileNotFoundError, ConnectionRefusedError):
                if not self.activate:
                    raise
                subprocess.run(["systemctl", "--user", "start", "verbumd.socket"],
                               check=True, timeout=15, capture_output=True)
                conn.connect(self.path)
            return conn
        except (OSError, subprocess.SubprocessError) as exc:
            conn.close()
            raise OSError("Não foi possível conectar ao verbumd: " + str(exc)) from exc

    def _call(self, method, *args, cancel=None, progress=None, timeout=None, **kwargs):
        payload = (json.dumps({"method": method, "args": args, "kwargs": kwargs},
                              ensure_ascii=False, default=os.fspath) + "\n").encode("utf-8")
        if len(payload) > MAX_REQUEST:
            raise ValueError("Requisição local muito grande")
        with self._connect() as conn:
            conn.settimeout(timeout)
            conn.sendall(payload)
            finished = threading.Event()

            def forward_cancel():
                while not finished.wait(0.05):
                    if cancel.is_set():
                        try:
                            conn.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        return

            watcher = None
            if cancel is not None:
                watcher = threading.Thread(target=forward_cancel, daemon=True)
                watcher.start()
            try:
                with conn.makefile("rb") as responses:
                    for line in responses:
                        message = json.loads(line)
                        if "progress" in message:
                            if progress is not None:
                                progress(*message["progress"])
                        elif "result" in message:
                            return message["result"]
                        elif "error" in message:
                            if message.get("cancelled"):
                                raise ImportCancelled(message["error"])
                            raise ValueError(message["error"])
                    raise OSError("O verbumd encerrou a conexão sem responder.")
            finally:
                finished.set()
                if watcher is not None:
                    watcher.join()

    def health(self):
        return self._call("health", timeout=5)

    def list(self, **filters):
        return self._call("list", **filters)

    def active_paths(self):
        return self._call("active_paths")

    def library_snapshot(self):
        return self._call("library_snapshot")

    def folders(self):
        return self._call("folders")

    def search(self, query, **kwargs):
        return self._call("search", query, **kwargs)

    def browse_entry(self, *args, **kwargs):
        return self._call("browse_entry", *args, **kwargs)

    def browse_window(self, *args, **kwargs):
        return self._call("browse_window", *args, **kwargs)

    def browse(self, *args, **kwargs):
        return self._call("browse", *args, **kwargs)

    def refresh_folder(self, folder):
        return self._call("refresh_folder", folder)

    def rebuild_folder_indexes(self, folder, **kwargs):
        return self._call("rebuild_folder_indexes", folder, **kwargs)

    def restore_hidden(self, folder):
        return self._call("restore_hidden", folder)

    def remove_folder(self, folder):
        return self._call("remove_folder", folder)

    def remove_dictionary(self, identifier):
        return self._call("remove_dictionary", identifier)

    def entry_media(self, *args, **kwargs):
        return self._call("entry_media", *args, **kwargs)

    def get_media(self, *args, **kwargs):
        data, mime = self._call("get_media", *args, **kwargs)
        return base64.b64decode(data, validate=True), mime


def reader(root=None):
    """Explicit custom roots retain the standalone/test reader, as before."""
    if root is not None:
        from .core import Registry
        return Registry(root, vlf3_only=True)
    return Client()
