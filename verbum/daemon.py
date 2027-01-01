"""User-scoped lexical daemon, activated by the systemd Unix socket."""
import argparse
import base64
import json
import os
import select
import signal
import socket
import socketserver
import threading
from pathlib import Path

from . import __version__
from .client import MAX_REQUEST
from .core import ImportCancelled, Registry

METHODS = frozenset({
    "list", "active_paths", "library_snapshot", "folders", "search",
    "browse_entry", "browse_window", "browse", "refresh_folder", "rebuild_folder_indexes",
    "restore_hidden", "remove_folder", "remove_dictionary", "entry_media", "get_media",
})
MUTATIONS = frozenset({
    "refresh_folder", "rebuild_folder_indexes", "restore_hidden", "remove_folder",
    "remove_dictionary",
})


class RequestHandler(socketserver.StreamRequestHandler):
    def send(self, **message):
        self.wfile.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))

    def handle(self):
        self.request.settimeout(10)
        cancel = threading.Event()
        done = threading.Event()
        watcher = None
        try:
            line = self.rfile.readline(MAX_REQUEST + 1)
            if not line or len(line) > MAX_REQUEST or not line.endswith(b"\n"):
                raise ValueError("Invalid local request")
            self.request.settimeout(None)
            request = json.loads(line)
            method = request["method"]
            args = request.get("args", [])
            kwargs = request.get("kwargs", {})
            if not isinstance(args, list) or not isinstance(kwargs, dict):
                raise ValueError("Invalid arguments")
            if "cancel" in kwargs or "progress" in kwargs:
                raise ValueError("Reserved arguments")
            if method == "health":
                self.send(result={"status": "ok", "version": __version__})
                return
            if method not in METHODS:
                raise ValueError("Unknown local operation")

            def watch_cancel():
                # A half-close or disconnect cancels the SQLite operation;
                # the write half remains available for final progress/result.
                while not done.is_set():
                    try:
                        if select.select([self.request], [], [], 0.1)[0]:
                            cancel.set()
                            return
                    except OSError:
                        cancel.set()
                        return

            if method in ("search", "rebuild_folder_indexes"):
                kwargs["cancel"] = cancel
                watcher = threading.Thread(target=watch_cancel, daemon=True)
                watcher.start()
            if method == "rebuild_folder_indexes":
                def progress(*values):
                    try:
                        self.send(progress=values)
                    except OSError:
                        cancel.set()
                kwargs["progress"] = progress
            operation = getattr(self.server.registry, method)
            if method in MUTATIONS:
                with self.server.mutation_lock:
                    result = operation(*args, **kwargs)
            else:
                result = operation(*args, **kwargs)
            if method == "get_media":
                data, mime = result
                result = [base64.b64encode(data).decode("ascii"), mime]
            self.send(result=result)
        except Exception as exc:
            try:
                self.send(error=str(exc), cancelled=isinstance(exc, ImportCancelled))
            except OSError:
                pass
        finally:
            done.set()
            if watcher is not None:
                watcher.join()


class LexicalServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, registry, path=None, *, listener=None):
        self.registry = registry
        self.mutation_lock = threading.Lock()
        if listener is not None:
            super().__init__(listener.getsockname(), RequestHandler, bind_and_activate=False)
            self.socket.close()
            self.socket = listener
        else:
            # Do not remove an existing socket: it may belong to a live daemon.
            old_umask = os.umask(0o177)
            try:
                super().__init__(str(path), RequestHandler)
            finally:
                os.umask(old_umask)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="verbumd")
    parser.add_argument("--root", help="Custom local registry (for standalone use)")
    parser.add_argument("--socket", help="Private Unix socket for standalone use")
    args = parser.parse_args(argv)
    registry = Registry(args.root, vlf3_only=True)
    if args.socket:
        path = Path(args.socket)
        server = LexicalServer(registry, path)
    elif int(os.environ.get("LISTEN_PID", "0")) == os.getpid() and os.environ.get("LISTEN_FDS") == "1":
        path = None
        server = LexicalServer(registry, listener=socket.socket(fileno=3))
    else:
        parser.error("Use systemctl --user start verbumd.socket or supply --socket.")
    def stop(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        with server:
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
