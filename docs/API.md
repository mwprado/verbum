# Verbum HTTP API 1.0

A read-only HTTP/JSON gateway to the existing user-scoped verbumd service.
It uses the Python standard library, the existing VLF3 reader and the
same registered dictionaries as the GUI. Installing the API does not
install GTK or duplicate dictionary data. API version 1.0 is independent
of the RPM version.

## Start on Fedora

~~~sh
sudo dnf install verbum-api
systemctl --user start verbum-api.service
curl http://127.0.0.1:8765/v1/health
~~~

On first start the service creates a random private Bearer token at
$XDG_CONFIG_HOME/verbum/api-token (default ~/.config/verbum/api-token).
The token file must be owned by the service user and accessible only by
that user (0600). To stop the API, run
systemctl --user stop verbum-api.service. It is not started by installation.

~~~sh
TOKEN=$(cat ~/.config/verbum/api-token)
printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" |
  curl --config - -G --data-urlencode 'q=casa' --data-urlencode 'language=pt' \
    http://127.0.0.1:8765/v1/search
unset TOKEN
~~~

Use the XDG path instead if configured. Passing the header through stdin
avoids placing the credential in the curl command line. Other clients
send the same Authorization header. Do not put the token in URLs or logs.

## Endpoints

All lexical endpoints require authentication; health, version discovery
and OpenAPI do not. All endpoints accept GET and HEAD only. Responses
are UTF-8 JSON except binary media. The contract can be downloaded
from /v1/openapi.json or /openapi.json (OpenAPI 3.0.3).

| Path | Purpose |
| --- | --- |
| /v1 | Version and discovery |
| /health or /v1/health | Check whether verbumd responds |
| /v1/dictionaries | Registered sources and their licensing metadata |
| /v1/dictionaries/{dictionary} | One dictionary, by slug or UUID |
| /v1/languages | Language families and counts |
| /v1/categories | Lexical categories and counts |
| /v1/search?q=casa | Search across installed sources |
| /v1/synonyms?q=casa | Search synonym/antonym dictionaries |
| /v1/regency?q=assistir | Search regency dictionaries |
| /v1/phonetics?q=casa | Search phonetic dictionaries |
| /v1/orthography?q=casa | Search orthographic dictionaries |
| /v1/etymology?q=casa | Search etymological dictionaries |
| /v1/translations?q=house | Search bilingual/multilingual sources |
| /v1/dictionaries/{dictionary}/entries | Browse alphabetically |
| /v1/dictionaries/{dictionary}/entries/{entry_id} | Retrieve an entry |
| /v1/entries/{entry_id}?dictionary=... | Alternative entry lookup |
| /v1/dictionaries/{dictionary}/entries/{entry_id}/media | List embedded resources |
| /v1/dictionaries/{dictionary}/entries/{entry_id}/media/{media_index} | Retrieve audio or image |

A specialized endpoint selects dictionaries by their primary lexical
category; it does not infer synonyms, translations or grammatical data
from arbitrary definitions. It returns empty results if no matching
source is installed.

### Search

- q: required, 1–256 characters; URL-encode UTF-8.
- mode: smart (default), exact, prefix or fulltext. Specialized searches
  default to exact. Ranking and normalization are those of the reader.
- language: base language (pt, en) or exact declared tag (pt-br).
- origin, function: exact manifest identifiers.
- category: category ID from /v1/categories, not its display title.
- dictionary: slug or UUID, optional.
- limit: 1–100, default 20.
- offset: zero-based, default 0.
- window: bounded search window, 1–1000, default 100. Limit cannot
  exceed window; offset must be smaller than window.

Use next_offset and keep the same query, filters and window across
pages. Available_in_window is the number found within that bounded
window, not the global total; window_full signals possible truncation.
A query does not create a persistent snapshot, so a concurrent rebuild
or source change can change the results.

Each result contains dictionary, entry_id, match, entry and url.
Entry IDs are local to a dictionary edition, not global. Use the
supplied URL or the combination of dictionary UUID and entry ID.
Reimporting/converting a dictionary may change its entry IDs.
The entry retains the structured VLF3 lexical fields. Media objects
contain index, type, MIME and API URLs rather than storage paths.

The dictionaries endpoint accepts the same language, origin, function
and category filters, and returns count and items. Metadata includes
the original source identity, category, language families, and license
information when present. No filesystem paths are published.

### Alphabetical browsing and media

Use ?page=0&page_size=20 for paging (page_size 1–100). The response
includes page, page_size, total, pages and hits. An out-of-range page
is clamped to the final page. Use ?seek=casa&page_size=20 to jump to
the page containing or nearest the normalized headword, not to filter
the result set; do not combine seek with page.

Media indexes start at zero. Fetch ?fullsize=true only when the
resource advertises fullsize_url. Only embedded audio and image media
are served. Binary content is returned as an attachment; HTTP byte
ranges and external resource paths are not supported.

### Errors

Errors use a JSON object with error.code and error.message: 400 for
invalid parameters, 401 for absent/incorrect credentials, 404 for an
unknown or unavailable resource, 405 for unsupported methods, 414
for an oversized request target, 415 for an unsupported media type,
500 for an unexpected failure, and 503 if the backend is unavailable.
The health route instead returns status "unavailable" when the daemon
cannot be reached. HEAD sends the same headers/status as GET without
a body. The server bounds concurrency and may close excess connections.

## Deployment and access control

The service listens only on 127.0.0.1:8765, with no CORS and no built-in
TLS. For access from another machine, prefer an SSH tunnel to that host:

~~~sh
ssh -N -L 8765:127.0.0.1:8765 user@verbum-host
~~~

Alternatively configure a trusted authenticated TLS reverse proxy;
do not publish unrestricted dictionary content. The API has one
service-level token, not per-user accounts or granular permissions.
By default the token grants lexical reads of all registered sources.
For a narrower scope, configure a user-systemd service override:

~~~ini
[Service]
ExecStart=
ExecStart=/usr/bin/verbum-api --port 8765 --allow-dictionary YOUR_DICTIONARY_UUID
~~~

Repeat --allow-dictionary for additional sources; use UUIDs rather than
slugs if you must pin access to a particular source identity. Run
systemctl --user edit verbum-api.service to set the override, then
systemctl --user restart verbum-api.service. A custom private token
path can be specified with --token-file. To rotate the default token,
stop the API, delete its current token file and start it again; update
clients. Keep the token private. The service performs no import,
registration, modification, or arbitrary private IPC calls over HTTP.

Only share dictionary content when you have permission to do so. The
redistributable metadata flag is informational, not an automatic
license grant or enforcement rule. The RPMs contain software, not
dictionary contents.
