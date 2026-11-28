# Traffic Intelligence Backend

A real-time traffic intelligence service that consumes vehicle telemetry from
Kafka, computes rolling traffic metrics, publishes aggregated results to Kafka,
and exposes the data over REST + WebSocket.

## Running the tests

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pytest tests/test.py -v
```

`pytest.ini` sets `pythonpath = .` so the top-level `src` package resolves
without an editable install.

### Python 3.12 environment note

`kafka-python==2.0.2` vendors a copy of `six` that uses the legacy
`find_module`/`load_module` import protocol, which Python 3.12 removed. On
3.12 this raises `ModuleNotFoundError: No module named 'kafka.vendor.six.moves'`.
The pinned dependency is left unchanged; instead the vendored file

```
.venv/lib/python3.12/site-packages/kafka/vendor/six.py
```

is patched to add PEP 451 `find_spec` / `create_module` / `exec_module` methods
to `_SixMetaPathImporter`. Re-apply this patch after any fresh `pip install`.

## Architecture

```
Kafka (telemetry) --> TelemetryConsumer --> StateStore (rolling window)
                                               |
                                               v
                                        MetricsEngine
                                         /          \
                          ResultsPublisher            EventBus --> WebSocket
                        (results topic)                (broadcast)
```

- **Consumer**: SASL/SCRAM, manual offset commits **only after successful
  processing**, malformed records routed to a dead-letter topic, reconnects
  with exponential backoff, runs continuously.
- **StateStore**: thread-safe, de-duplicates vehicle updates by `event_time`
  (never inflates counts), expires stale vehicles.
- **MetricsEngine**: total/active/stopped vehicles, average speed, density,
  zone-wise counts & speeds, congestion index and level
  (`FREE_FLOW`, `MODERATE`, `HEAVY`, `GRIDLOCK`, `UNKNOWN`).
- **ResultsPublisher**: publishes a versioned JSON envelope every 2s
  (configurable). Publish failures are **non-fatal** and never block commits.
- **API**: REST + `/ws/metrics` WebSocket, `/health`, `/ready`, Swagger at `/docs`.

## Project layout

```
Traffic-Intelligence/
├── src/
│   ├── config.py            # env-based settings (fast-fail on missing vars)
│   ├── logging_config.py    # structured JSON logging
│   ├── models.py            # Pydantic models (both telemetry formats)
│   ├── bus.py               # in-process pub/sub (slow-client safe)
│   ├── kafka_consumer.py    # telemetry consumer
│   ├── kafka_producer.py    # ResultsPublisher + DeadLetterPublisher
│   ├── metrics_engine.py    # traffic calculations
│   ├── state_store.py       # rolling-window state
│   ├── pipeline.py          # wiring + graceful shutdown
│   ├── main.py              # entry point
│   └── api/app.py           # FastAPI app + WebSocket
├── tests/test.py
├── requirements.txt
├── Dockerfile
├── .env.example
├── env_variables.json
└── .gitignore
```

## Supported telemetry formats

New:

```json
{
  "vehicle_id": "MH12AB1234",
  "vehicle_type": "car",
  "latitude": 19.0760,
  "longitude": 72.8777,
  "speed_kmh": 25,
  "zone_id": "mumbai-test-zone",
  "event_time": "2026-11-28T00:00:00Z"
}
```

Legacy (`speed` + `timestamp` instead of `speed_kmh` + `event_time`) is
normalised automatically.

## Configuration

All configuration is environment-based. See `.env.example`. The SASL password
(`KAFKA_SASL_PASSWORD`) has **no default** and must be supplied securely; it is
never hardcoded.

## Running

```bash
pip install -r requirements.txt
export KAFKA_SASL_PASSWORD=...   # from Condense credentials
python -m src.main
```

Swagger: http://localhost:8000/docs

### API documentation

| Path | Purpose |
|------|---------|
| `/docs` | Swagger UI (assets served locally — no CDN, air-gap safe) |
| `/openapi.json` | OpenAPI **3.1.0** document as JSON |
| `/openapi.yaml` | Same document as YAML (for YAML-expecting tooling) |

> **Note on the OpenAPI version.** FastAPI + Pydantic v2 emit an OpenAPI
> **3.1.0** document. The Swagger UI bundled with FastAPI is a Swagger 2.x
> parser, so a 3.1 document can trigger a parser error in the browser
> ("End of the stream or a document separator is expected" / "Invalid
> Swagger/OpenAPI version field"). The document itself is valid JSON — the
> failure is a parser-version mismatch. `/docs` is therefore declared
> explicitly with `validatorUrl` disabled, and `/openapi.json` is served as a
> JSON object with `content-type: application/json`.

## Endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | App + Kafka health |
| GET | `/ready` | Readiness |
| GET | `/api/v1/metrics/summary` | Overall metrics |
| GET | `/api/v1/metrics/zones` | Zone metrics |
| GET | `/api/v1/metrics/zones/{zone_id}` | Specific zone |
| GET | `/api/v1/congestion` | Congestion data |
| GET | `/api/v1/vehicles` | Vehicle listing |
| GET | `/api/v1/vehicles/{vehicle_id}` | Vehicle details |
| WS | `/ws/metrics` | Live metrics broadcast |

## Testing

```bash
pytest tests/test.py -v
```

## Docker

```bash
docker build -t traffic-intelligence .
docker run --env-file .env -p 8000:8000 traffic-intelligence
```
