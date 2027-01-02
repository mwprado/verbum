# Verbum services — 0.5.0

One source repository, one SPEC, synchronized RPM releases:

| RPM | Contents | Requires |
| --- | --- | --- |
| verbum | Backward-compatible desktop metapackage | verbum-gui |
| verbum-gui | GTK4/libadwaita local or remote reader | verbum-core (verbumd recommended for local mode) |
| verbumd | Lexical daemon, Unix socket and `verbum` CLI | verbum-core |
| verbum-api | Optional HTTP API 1.0 (read-only) | verbumd |
| verbum-core | Shared lexical engine, VLF3 reader and private IPC client | Python, lxml |
| verbum-tools | Independent dictionary production and repair | verbum-core |

The desktop defaults to the user-scoped daemon used by the normal CLI;
release 93 also permits remote HTTP/HTTPS consultation without a local daemon. The existing
registry and VLF3 files stay at their current locations; no migration of the
dictionary format or registry root is required. No GUI library is required by
the headless packages. Tools still produce and maintain dictionaries offline.

## Fedora

Install the graphical reader with `sudo dnf install verbum-gui` (or the
existing `sudo dnf install verbum`). The private Unix socket is started on
demand by the normal reader client via the systemd user manager. It can also
be activated explicitly:

~~~
systemctl --user start verbumd.socket
verbum list
verbum search casa
systemctl --user status verbumd.service
~~~

Headless local clients can install just `verbumd`. The socket is at
`$XDG_RUNTIME_DIR/verbumd.sock`, mode 0600. No root daemon, public listener,
or permanently enabled background service is needed for local consultation.
The daemon runs in the user's session and reuses the user's XDG data directory.

For development or recovery, pass an explicit root:
`verbum --root /path/to/registry search casa` or
`verbum --root /path/to/registry gui`. This retains the standalone reader.
A manually launched daemon can use `verbumd --root /path/to/registry --socket /path/to/private.sock`
and clients can set `VERBUM_SOCKET=/path/to/private.sock`. Use a private,
user-owned directory for the manual socket.

## Optional HTTP API 1.0

~~~
sudo dnf install verbum-api
systemctl --user start verbum-api.service
curl http://127.0.0.1:8765/health
systemctl --user stop verbum-api.service
~~~

The API is not started by installation and only listens on IPv4 loopback.
For optional automatic startup at user login (release 92 and later):

~~~
systemctl --user enable --now verbum-api.service
systemctl --user disable --now verbum-api.service
~~~

Use start/stop instead for temporary activation without changing its
startup preference.
Health and OpenAPI are public on localhost; lexical routes require a Bearer
token generated in a private file at startup. It calls the same daemon as
the desktop, never opens VLF files directly, and exposes no write operations.
Consult /v1/dictionaries first, then use that source’s search_url. All
searches require a dictionary or an explicit scope=all selector.
See [API 1.0](API.md) for routes, examples, scope, licensing and deployment.
The private local IPC is not a public API contract.
