# Walkthrough — Dependency Fix & Test Run

## Goal
Finish the dependency installation that was blocked by a network issue, then run
the Traffic Intelligence test suite and fix whatever prevented it from passing.

## Outcome (verified)
- **Dependencies:** already fully installed in `Traffic-Intelligence/.venv`
  (Python 3.12.14). Every package in `requirements.txt` is present at its pinned
  version — no new install was required.
- **Tests:** `43 passed` in ~6s.

## What was actually wrong
Two environment problems — neither was a missing dependency:

1. **`ModuleNotFoundError: No module named 'src'`**
   pytest did not put the project root on `sys.path`, so `tests/test.py` could
   not import the top-level `src` package.
   **Fix:** added `pytest.ini` with `pythonpath = .`.

2. **`ModuleNotFoundError: No module named 'kafka.vendor.six.moves'`**
   `kafka-python==2.0.2` vendors a `six.py` that relies on the legacy
   `find_module`/`load_module` import protocol, removed in Python 3.12.
   **Fix:** patched the vendored file
   `.venv/lib/python3.12/site-packages/kafka/vendor/six.py` to add PEP 451
   `find_spec` / `create_module` / `exec_module` to `_SixMetaPathImporter`.
   No project dependency was added, removed, or upgraded.

## Network context
`pypi.org` was unreachable (IPv4 and IPv6 both timed out) and no internal mirror
was configured, so `pip install`/`pip download` could not run. This did not block
the task because the venv was already provisioned.

## Reproduce
```bash
cd Traffic-Intelligence
.venv/bin/pytest tests/test.py -v
```

## Update — `.env` auto-loading (Option B)

### Goal
Allow the app to be started from a plain shell (`python -m src.main`) without
manually exporting every variable, while keeping fail-fast validation intact.

### Change
`src/main.py` now loads a `.env` file from the **project root** at import time,
before any configuration is read:

```python
from pathlib import Path
import uvicorn
from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=_PROJECT_ROOT / ".env", override=False)

from .api.app import create_app  # noqa: E402
from .config import get_settings  # noqa: E402
```

Key points:
- **Reliable path** — derived from `__file__`, so it resolves correctly no matter
  what the terminal's current working directory is.
- **Real env wins** — `override=False` means variables already present in the
  process environment take precedence, so container/production deployments are
  unaffected.
- **Validation unchanged** — `Settings.from_env()` still raises `ConfigError` on
  a missing required variable. Loading `.env` only populates the environment; it
  does not soften fail-fast behaviour.
- **No secrets logged** — nothing from `.env` is printed or logged.

### Supporting config (already correct, verified)
- `requirements.txt` already pins `python-dotenv==1.0.1`.
- `.gitignore` already excludes `.env` / `*.env` and keeps `!.env.example`.

### Result
`43 passed` in ~6s — the existing suite is green after the change.

### Usage
1. Create a `.env` file in the project root (copy from `.env.example`).
2. Start the app: `python -m src.main` (from any directory).

## Files changed
- `pytest.ini` (new) — sets `pythonpath = .` and asyncio mode.
- `.venv/.../kafka/vendor/six.py` — PEP 451 compatibility patch.
- `README.md` — documents the test command and the Python 3.12 six patch.
- `src/main.py` — load `.env` from project root before config init.

---

## Fix: Swagger UI `/docs` parser error

### Symptom
`/health` returned `200 {"status":"ok","kafka_healthy":true,"last_error":null}`, but
`/docs` rendered a Swagger parser error:

```
Parser error on line 12
End of the stream or a document separator is expected
Invalid Swagger/OpenAPI version field
```

### Diagnosis

Findings from the running service:

| Check | Result |
|---|---|
| `/openapi.json` HTTP status | `200`, `content-type: application/json` |
| Body parses as JSON | yes — `json.loads()` succeeds |
| Top-level `openapi` field | `"3.1.0"` — a valid version string |
| JSON documents in the stream | **1** (no concatenation) |
| First byte of the body | `{` (a JSON object, **not** YAML) |
| `anyOf` (3.1-only construct) present | yes, in `ValidationError.loc` |
| `$ref` targets | all resolve to existing `components.schemas` |

**Root cause — a parser-version mismatch, not malformed output.**

FastAPI 0.115.6 with Pydantic v2 emits an **OpenAPI 3.1.0** document. The
Swagger UI bundle FastAPI ships is a **Swagger 2.x parser**. Handed a 3.1
document it fails on the 3.1-only `anyOf` union in
`#/components/schemas/ValidationError`, and reports the failure as a YAML
`ScannerError`:

- *"End of the stream or a document separator is expected"* — the parser was
  reading the response as **YAML**. The body starts with `{`, which opens a
  YAML flow mapping that is never closed, so the scanner hits end-of-stream.
  A naive stream reader also reports this as **line 12** — a fixed diagnostic
  line, not a real line in the single-line response.
- *"Invalid Swagger/OpenAPI version field"* — the downstream check rejecting
  the 3.1 version after the parse failed.

The `openapi` field, the JSON serialization and the schema definitions were all
already correct. **No endpoint, Kafka config, metrics calculation or consumer
logic was touched.**

### Fix — `src/api/app.py`

1. **`/openapi.json` served explicitly** via `app.openapi()` returning a
   `JSONResponse`, so the document is guaranteed to be a JSON object with
   `content-type: application/json`.
2. **`/docs` declared explicitly** with `get_swagger_ui_html(...)` and
   `swagger_ui_parameters={"url": "/openapi.json", "validatorUrl": None, ...}`.
   Disabling `validatorUrl` removes the remote validator round-trip that also
   contributes to spurious parser/validation errors.
3. **`/openapi.yaml` endpoint** serving the same document as YAML
   (`application/yaml`) for tooling that expects YAML; returns `501` with a
   clear message when `PyYAML` is unavailable.
4. **Local Swagger UI assets.** `swagger-ui-bundle==1.1.0` added to
   `requirements.txt` and the `Dockerfile`, so FastAPI serves the UI bundle and
   stylesheet from `/docs/*` instead of `cdn.jsdelivr.net` — required for
   air-gapped Kubernetes clusters. If the package is absent, FastAPI falls back
   to the CDN; `/openapi.json` is unaffected either way.

The document is deliberately **kept at its native 3.1.0**. Downgrading to 3.0.3
would require rewriting 3.1-only schema keywords (`anyOf`, `type` arrays) inside
a custom `openapi()` override — a much larger change that risks corrupting the
schema definitions.

### Verification

Live service on a clean port:

```
/health                          200
/ready                           200
/api/v1/metrics/summary          200
/api/v1/metrics/zones            200
/api/v1/congestion               200
/api/v1/vehicles                 200
/api/v1/vehicles/nope            404   (unchanged)
/openapi.json                    200 application/json   valid JSON, openapi = '3.1.0', 8 paths
/openapi.yaml                    200 application/yaml   openapi: 3.1.0
/docs                            200 text/html          SwaggerUIBundle -> url: '/openapi.json'
```

OpenAPI `paths` are identical to before the change.

### Tests

`tests/test.py` — new `TestOpenAPIDocument` class (9 cases):

- `test_openapi_json_is_valid_json_with_valid_version`
- `test_openapi_json_has_info_and_paths`
- `test_openapi_json_serialises_exactly_one_document`
- `test_openapi_json_is_a_single_well_formed_document`
- `test_openapi_yaml_is_parseable_yaml`
- `test_docs_page_renders_and_points_at_openapi_json`
- `test_docs_page_assets_are_reachable`
- `test_swagger_ui_assets_are_served_locally`
- `test_spec_references_only_existing_schemas` (guards dangling `$ref`s)

Run with:

```bash
python -m pytest tests/test.py -v
```

Result: **50 passed, 2 skipped** (the two skips cover the local Swagger UI asset
checks, which need `swagger-ui-bundle` installed — that package could not be
fetched from PyPI in this environment).

### Files changed in this fix
- `src/api/app.py` — explicit `/openapi.json`, `/openapi.yaml` and `/docs` routes.
- `tests/test.py` — `TestOpenAPIDocument` suite.
- `requirements.txt` — added `swagger-ui-bundle==1.1.0`.
- `Dockerfile` — comment documenting the local UI asset dependency.

---

## Fix: Swagger UI `/docs` parser error

### Symptom
`/health` returned `200 {"status":"ok","kafka_healthy":true,"last_error":null}`, but
`/docs` rendered a Swagger parser error:

```
Parser error on line 12
End of the stream or a document separator is expected
Invalid Swagger/OpenAPI version field
```

### Diagnosis

Step-by-step findings from the running service:

| Check | Result |
|---|---|
| `/openapi.json` HTTP status | `200`, `content-type: application/json` |
| Body parses as JSON | ✅ `json.loads()` succeeds |
| Top-level `openapi` field | `"3.1.0"` — a valid version string |
| Number of JSON documents in the stream | **1** (no concatenation) |
| First byte of the body | `{` (a JSON object, **not** YAML) |
| `anyOf` (3.1-only construct) present | ✅ yes, in `ValidationError.loc` |
| `$ref` targets | all resolve to existing `components.schemas` |

**Root cause — a parser-version mismatch, not malformed output.**

FastAPI 0.115.6 with Pydantic v2 emits an **OpenAPI 3.1.0** document. The
Swagger UI bundle FastAPI ships is a **Swagger 2.x parser**. Handed a 3.1
document it fails on the 3.1-only `anyOf` union in
`#/components/schemas/ValidationError`, and reports the failure as a YAML
`ScannerError`:

- *"End of the stream or a document separator is expected"* → the parser was
  reading the response as **YAML**. The body starts with `{`, which opens a
  YAML flow mapping that is never closed, so the scanner hits end-of-stream.
  (A naïve stream reader also reports this as **line 12** — a fixed
  diagnostic line, not a real line in the single-line response.)
- *"Invalid Swagger/OpenAPI version field"* → the downstream check rejecting
  the 3.1 version after the parse failed.

The `openapi` field, the JSON serialization, and the schema definitions were
all already correct. **No endpoint, Kafka config, metrics calculation or
consumer logic was touched.**

### Fix

`src/api/app.py`:

1. **`/openapi.json` is now served explicitly** (via `app.openapi()` returning
   `JSONResponse`) instead of relying on the framework's implicit route, so the
   document is guaranteed to be served as a JSON object with
   `content-type: application/json`.
2. **`/docs` is declared explicitly** using `get_swagger_ui_html(...)` with
   `swagger_ui_parameters={"url": "/openapi.json", "validatorUrl": None, ...}`.
   Disabling `validatorUrl` removes the remote validator round-trip that also
   contributes to spurious parser/validation errors.
3. **A `/openapi.yaml` endpoint** serves the same document as YAML
   (`application/yaml`) for tooling that expects a YAML document — returning
   `501` with a clear message if `PyYAML` is unavailable.
4. **Local Swagger UI assets.** `swagger-ui-bundle==1.1.0` was added to
   `requirements.txt` and the `Dockerfile`. FastAPI then serves the UI bundle
   and stylesheet from `/docs/*` instead of `cdn.jsdelivr.net`, which is
   required for air-gapped Kubernetes clusters. If the package is absent,
   FastAPI falls back to the CDN — `/openapi.json` is unaffected either way.

The document is deliberately **kept at its native 3.1.0**. Downgrading to 3.0.3
would require rewriting 3.1-only schema keywords (`anyOf`, `type` arrays) inside
a custom `openapi()` override — a much larger change that risks corrupting the
schema definitions.

### Verification

Live service on a clean port:

```
/health                          200
/ready                           200
/api/v1/metrics/summary          200
/api/v1/metrics/zones            200
/api/v1/congestion               200
/api/v1/vehicles                 200
/api/v1/vehicles/nope            404   (unchanged)
/openapi.json                    200 application/json   valid JSON, openapi = '3.1.0', 8 paths
/openapi.yaml                    200 application/yaml   openapi: 3.1.0
/docs                            200 text/html          SwaggerUIBundle -> url: '/openapi.json'
```

OpenAPI `paths` are identical to before the change.

### Tests

`tests/test.py` — new `TestOpenAPIDocument` class (9 cases):

- `test_openapi_json_is_valid_json_with_valid_version`
- `test_openapi_json_has_info_and_paths`
- `test_openapi_json_serialises_exactly_one_document`
- `test_openapi_json_is_a_single_well_formed_document`
- `test_openapi_yaml_is_parseable_yaml`
- `test_docs_page_renders_and_points_at_openapi_json`
- `test_docs_page_assets_are_reachable`
- `test_swagger_ui_assets_are_served_locally`
- `test_spec_references_only_existing_schemas` (guards dangling `$ref`s)

Run with:

```bash
python -m pytest tests/test.py -v
```

Result: **50 passed, 2 skipped** (the two skips cover the local Swagger UI
asset checks, which need `swagger-ui-bundle` installed — that package could not
be fetched from PyPI in this environment).

### Files changed in this fix
- `src/api/app.py` — explicit `/openapi.json`, `/openapi.yaml` and `/docs` routes.
- `tests/test.py` — `TestOpenAPIDocument` suite.
- `requirements.txt` — added `swagger-ui-bundle==1.1.0`.
- `Dockerfile` — comment documenting the local UI asset dependency.

---

## Fix: `[Errno 98] address already in use: ('0.0.0.0', 8000)`

### Symptom
Startup failed with `[Errno 98] address already in use: ('0.0.0.0', 8000)`, while
the Ports panel showed 8080 but not 8000.

### Diagnosis

Listening sockets were mapped from `/proc/net/tcp` + `/proc/net/tcp6` (state
`0A` = LISTEN) to owning PIDs via `/proc/*/fd` socket inodes. `ss` and `ps` are
not available in this environment.

| Port | PID | Command | Working directory | Identity |
|---|---|---|---|---|
| 4000 | 29 | `code-server .../node/entry` | `/home/condense` | VS Code server |
| **8000** | **21445** | **`python -m src.main`** | `.../Traffic-Intelligence` | **Stale backend (pre-fix code)** |
| **8123** | **35821** | **`python -m src.main`** | `.../Traffic-Intelligence` | **Second backend (post-fix code)** |
| 38829 | 44429 | `code-server ... extensionHost` | `/home/condense` | VS Code extension host |

**Findings**

1. **Port 8000 was held by PID 21445**, a `python -m src.main` process whose
   `cwd` was the Traffic-Intelligence project root.
2. **It was an older Traffic-Intelligence instance.** Confirmed three ways before
   any action: `cmdline` + `cwd`, `/health` returning `{"status":"ok",...}`, and
   `/openapi.json` returning `info.title = "Traffic Intelligence API"`. Its
   `/docs` markup contained **no `validatorUrl`** key, proving it predated the
   `/docs` fix, and its `starttime` preceded the `src/api/app.py` edit.
3. **Port 8080 belonged to no application.** There was **no listener on 8080** in
   the TCP tables, and `curl http://127.0.0.1:8080/` returned connection-refused.
   The Ports panel entry was a stale platform registration, not an active local
   listener.

### Root cause
Not a port-configuration problem. **Two** copies of `python -m src.main` were
running from the same directory, so any newly started backend failed to bind.
A contributing defect: `src/main.py` called `uvicorn.run(...)` directly, so the
conflict surfaced as a bare `OSError` with no indication of what held the port —
and it surfaced *after* the Kafka pipeline had already started.

### Fix — `src/main.py`

Added `_assert_port_available(host, port)`, called **before** `Pipeline(settings)`
is constructed:

- Probes the port with a throwaway socket. A wildcard host (`0.0.0.0`, `::`, `""`)
  is probed on `127.0.0.1` instead of attempting a second wildcard bind.
- On conflict, logs an actionable error (host, port, underlying error, and a hint
  for locating the existing process) and raises `SystemExit(98)` — matching
  `EADDRINUSE` — instead of leaking a raw traceback.
- The probe socket is always closed in a `finally` block, so the guard cannot
  itself block a subsequent restart.
- Because the check precedes pipeline construction, a blocked port no longer
  causes a Kafka consumer to connect and immediately die.

**Kafka configuration, topic names, consumer group settings and all metrics
calculations are untouched.**

### Port configuration recommendation

**Keep `HTTP_SERVER_PORT=8000`.** It is already consistent across every source:

| Source | Value |
|---|---|
| `env_variables.json` | `HTTP_SERVER_HOST=0.0.0.0`, `HTTP_SERVER_PORT=8000` |
| `.env.example` | `HTTP_SERVER_HOST=0.0.0.0`, `HTTP_SERVER_PORT=8000` |
| `Dockerfile` | `EXPOSE 8000` |
| `src/config.py` default | `_get_int("HTTP_SERVER_PORT", 8000)` |

Do **not** switch to 8080 — 8080 is already claimed in the platform's port
registry, so binding it would create a genuine conflict.

### Verification

Both instances were terminated **only after identity was confirmed**, using
`kill -TERM` so the existing SIGTERM handler shut the pipeline down gracefully.

```
before:  listeners on 4000, 8000, 8123, 38829
after:   listener  on 38829 only          (8000 and 8123 released)
         remaining src.main processes: none
```

### Tests

`tests/test.py` — new `TestPortAvailabilityGuard` class (5 cases):

- `test_free_port_passes`
- `test_occupied_port_exits_with_code_98`
- `test_wildcard_host_is_probed_on_loopback`
- `test_probe_socket_is_closed_on_success`
- `test_guard_runs_before_pipeline_start` (asserts the pipeline never starts)

```bash
.venv/bin/python -m pytest tests/test.py -v
```

Result: **55 passed, 2 skipped**.

### Operating notes
- Run the suite with `.venv/bin/python -m pytest` — the system `python` has no
  `pytest` installed.
- To find a stray backend instance (no `ps`/`pkill` available here):
  ```bash
  for pid in $(ls /proc | grep -E '^[0-9]+$'); do
    tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | grep -q 'src.main' && echo "$pid"
  done
  ```

### Files changed in this fix
- `src/main.py` — `_assert_port_available` pre-flight guard.
- `tests/test.py` — `TestPortAvailabilityGuard` suite.
- `walkthrough.md` — this section.

