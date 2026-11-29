# TrafficIQ

TrafficIQ is a real-time traffic intelligence dashboard and processing service. It consumes vehicle telemetry from a configured Kafka topic, maintains a rolling in-memory view of vehicles, calculates network and zone metrics, and serves those results to a React dashboard over HTTP and WebSocket.

## Why TrafficIQ?

Traffic conditions are difficult to understand from individual vehicle reports. TrafficIQ turns incoming vehicle telemetry into a current network snapshot, highlights congestion and incidents, and provides short-horizon trend estimates to help operators explore conditions and compare routes.

TrafficIQ does not fetch or verify a live traffic feed itself. **Live data is available only when an external producer sends real vehicle telemetry to the configured Kafka input topic.** The included simulator is optional and generates synthetic Mumbai-area telemetry; simulator output is not real traffic data.

## Features

- **Live traffic snapshot:** Rolling vehicle state, vehicle counts, average speed, density, and congestion classifications, overall and by zone.
- **Congestion alerts:** In-memory active/resolved alerts for heavy congestion, sudden speed drops, and vehicles stopped beyond a configured duration.
- **Trend-based predictions:** Separate 5-, 10-, and 15-minute congestion estimates based on recent measurements. These are **not ML-trained**; the confidence value is a heuristic support score, not a probability.
- **Forecast evaluation:** In-memory MAE comparisons when enough issued forecasts can be matched to later measured snapshots. Results are not historical analytics or a guarantee of future performance.
- **Vehicle map and registry:** Browse current vehicle positions and their latest reported state.
- **Route comparison:** View up to three provider-generated driving alternatives with estimated duration, distance, and nearby traffic context. Congestion exposure is an estimate based on nearby vehicle GPS samples and their zone-level metrics or available forecasts—not road-level measurements.
- **Kafka resilience:** Manual offset commits after processing, dead-letter handling for malformed telemetry, and reconnect attempts with backoff.
- **Synthetic traffic simulator:** Publish a configurable fleet of simulated vehicles to the same telemetry topic consumed by the backend.


## Architecture

```mermaid
flowchart LR
    Live["External Producer<br/>Real Telemetry"] --> Input["Condense Kafka<br/>Input Topic"]
    Sim["Synthetic Simulator"] --> Input

    Input --> Consumer["Kafka Consumer<br/>Validate and Normalize"]

    Consumer --> State["Vehicle State<br/>In Memory"]
    Consumer -.->|Malformed Data| DLT["Dead-Letter Topic"]

    State --> Metrics["Traffic Metrics<br/>and Congestion"]

    Metrics --> Alerts["Alert Manager"]
    Metrics --> Predict["Trend Predictor<br/>and Evaluator"]
    Metrics --> Output["Kafka Results<br/>Topic"]
    Metrics --> Bus["Event Bus"]

    Alerts --> Bus
    Predict --> Bus

    Bus --> API["FastAPI<br/>REST and WebSocket"]
    API <--> UI["React Dashboard"]

    UI --> Geo["Nominatim<br/>Place Search"]
    UI --> Route["OSRM<br/>Route Alternatives"]
    UI --> Tiles["OpenStreetMap<br/>Map Tiles"]
```

The backend stores vehicle state, alerts, prediction history, and forecast evaluation in memory. These values are cleared when the backend restarts. The metrics endpoints and Analytics page display current snapshots rather than historical analytics.




## Real-Time Data Pipeline

TrafficIQ uses Condense Kafka for real-time vehicle telemetry ingestion and message distribution.

```mermaid
flowchart TD
    A["Synthetic Vehicle Simulator"]
    A --> B["Condense Kafka<br/>Input Topic"]

    B --> C["Kafka Consumer"]
    C --> D["Validation and Normalization"]

    D --> E["Vehicle State Store"]
    E --> F["Traffic Metrics Engine"]

    F --> G["Alert Manager"]
    F --> H["Prediction Engine"]
    F --> I["Kafka Producer"]

    I --> J["Results Topic"]

    F --> K["Event Bus"]
    G --> K
    H --> K

    K --> L["FastAPI<br/>REST and WebSocket"]
    L --> M["React Dashboard"]
```


### Pipeline Stages

1. **Ingestion:** Synthetic vehicles generate telemetry containing location, speed, vehicle type and timestamps, published to `frost-byte_vehicle-telemetry`.
2. **Consumption:** The Python backend consumes, validates and normalizes incoming Kafka messages.
3. **Processing:** Vehicle state and traffic metrics are updated, including speed, density and congestion levels.
4. **Intelligence:** The system generates congestion alerts and 5, 10 and 15-minute trend-based predictions.
5. **Routing:** Aggregated traffic metrics are published to `frost-byte_traffic-results`, while alerts and predictions are distributed through the backend event bus.
6. **Visualization:** FastAPI delivers processed data to the React dashboard through REST APIs and WebSockets.

**Note:** Vehicle data is synthetic, but Kafka ingestion, message processing, transformation and distribution use the actual running pipeline.


## Technology stack

| Area | Technologies |
|---|---|
| Backend and API | Python 3.11, FastAPI, Uvicorn, Pydantic |
| Messaging | Condense Kafka, `kafka-python-ng`, SASL/SCRAM |
| Configuration and logging | `python-dotenv`, environment variables, structured JSON logs |
| Frontend | React, TypeScript, Vite |
| Maps and charts | Leaflet, React Leaflet, OpenStreetMap tiles, Recharts |
| Routing | OpenStreetMap Nominatim geocoding and OSRM routing |
| UI icons and quality tools | Lucide React, ESLint |
| Tests and container | pytest, pytest-asyncio, HTTPX, Docker |

Pinned Python dependencies are listed in [`requirements.txt`](requirements.txt); JavaScript dependencies and scripts are in [`frontend/package.json`](frontend/package.json).

## Repository layout

```text
Traffic-Intelligence/
├── src/
│   ├── api/
│   │   ├── __init__.py
│   │   └── app.py           # FastAPI REST, OpenAPI and WebSocket endpoints
│   ├── simulator/
│   │   ├── __init__.py
│   │   ├── __main__.py
│   │   ├── cli.py
│   │   ├── publisher.py
│   │   └── simulation.py    # Synthetic fleet simulation
│   ├── __init__.py
│   ├── alert_manager.py     # Alert detection and in-memory lifecycle
│   ├── bus.py               # WebSocket event fan-out
│   ├── config.py            # Runtime settings from environment
│   ├── kafka_consumer.py    # Telemetry consumer and dead-letter handling
│   ├── kafka_producer.py    # Results and dead-letter publishers
│   ├── logging_config.py
│   ├── main.py              # Backend entry point
│   ├── metrics_engine.py    # Summary, zone metrics and congestion
│   ├── models.py            # Telemetry and API/event models
│   ├── pipeline.py          # Processing and publishing orchestration
│   ├── prediction_engine.py # Trend-based congestion estimates
│   ├── prediction_evaluator.py
│   ├── state_store.py       # In-memory latest vehicle state
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── components/      # Traffic map
│   │   ├── pages/           # Overview, live map, routes, analytics,
│   │   │                    # predictions, vehicles and alerts
│   │   └── services/        # Traffic API and routing integrations
│   ├── public/
│   ├── README.md
│   ├── package.json
│   └── vite.config.ts
├── tests/
│   ├── test.py
│   ├── test_alerts.py
│   ├── test_predictions.py
│   ├── test_prediction_evaluator.py
│   └── test_simulator.py
├── .env.example             # Example environment configuration
├── .gitignore
├── Dockerfile
├── env_variables.json
├── pytest.ini
├── README.md
├── requirements.txt
├── walkthrough.md
└── ws_test_client.py         # Simple WebSocket client
```

## Prerequisites

- Windows 10/11 with PowerShell
- Python 3.11 (also the version used by the Docker image)
- Node.js and npm
- Access to a Condense Kafka cluster and its telemetry topic if you want to run the Kafka-connected backend or simulator
- Internet access for the frontend’s OpenStreetMap tile, Nominatim, and OSRM requests

## Setup on Windows

Run commands from the repository root (`Traffic-Intelligence`).

### Configure the environment

The repository includes [`.env.example`](.env.example). If you do not already have a project `.env`, create one from the example:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` and set the Condense bootstrap address, SASL username and password, input topic, results topic, and consumer group for your environment. `KAFKA_SASL_PASSWORD` is required and has no default. Keep `.env` private; it is ignored by Git. Do not replace an existing `.env` without first preserving its settings.

The application loads `.env` from the repository root when started with `python -m src.main`. Values already set in the process environment take precedence.

### Start the backend

In PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m src.main
```

The API listens on `http://localhost:8000` by default. Interactive API documentation is at `http://localhost:8000/docs`. To stop the service, press **Ctrl+C**.

### Start the frontend

Open another PowerShell terminal:

```powershell
Set-Location .\frontend
npm ci
npm run dev
```

Open the Vite URL printed in the terminal (normally `http://localhost:5173`). The frontend currently uses `http://localhost:8000` for its REST requests and `ws://localhost:8000/ws/metrics` for its WebSocket connection. The backend CORS configuration allows the Vite development origin `http://localhost:5173`.

### Connect to Condense Kafka

The backend and simulator use the same Kafka settings from `.env` or the process environment:

| Variable | Purpose |
|---|---|
| `KAFKA_BOOTSTRAP_SERVERS` | Condense broker address |
| `KAFKA_SECURITY_PROTOCOL` | Kafka security protocol (default: `SASL_PLAINTEXT`) |
| `KAFKA_SASL_MECHANISM` | SASL mechanism (default: `SCRAM-SHA-512`) |
| `KAFKA_SASL_USERNAME` | Condense SASL username |
| `KAFKA_SASL_PASSWORD` | Condense SASL password; required |
| `KAFKA_TELEMETRY_TOPIC` | Input topic consumed by the backend and written by the simulator |
| `KAFKA_RESULTS_TOPIC` | Topic for aggregated `traffic.metrics` results |
| `KAFKA_DLT_TOPIC` | Dead-letter topic for malformed input (defaults to the results topic plus `-dlt`) |
| `KAFKA_CONSUMER_GROUP_ID` | Consumer group |

Set the endpoint, topic names, username, and password to values provisioned for your Condense cluster. The consumer uses manual commits after processing; malformed telemetry is passed to the dead-letter publisher, and its input offset is committed so the consumer can skip poison records. Result publishing runs at the configured interval (default: 2 seconds); publish failures are logged and do not block telemetry processing. The results topic contains aggregated metrics, while alerts and prediction events are broadcast through the backend WebSocket.

### Run the synthetic traffic simulator

With the Condense settings configured, open a separate terminal at the repository root and activate the same virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
python -m src.simulator
```

By default, the simulator continuously publishes 75 synthetic vehicles at one fleet update per second. It accepts 50–100 vehicles:

```powershell
python -m src.simulator --vehicles 90 --interval 2 --movement-multiplier 3
```

`--vehicles`, `--interval`, and `--movement-multiplier` can be set using `SIMULATOR_VEHICLE_COUNT`, `SIMULATOR_PUBLISH_INTERVAL_SECONDS`, and `SIMULATOR_MOVEMENT_MULTIPLIER` in `.env`; command-line arguments override those values. The simulator models routes and vehicle movement around Mumbai. Its messages are synthetic, even though they are published to the configured telemetry topic. Press **Ctrl+C** to flush and close the producer.

## API reference

All endpoints are served by the backend on port `8000`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Application and Kafka consumer health |
| `GET` | `/ready` | Readiness status |
| `GET` | `/api/v1/metrics/summary` | Current network summary |
| `GET` | `/api/v1/metrics/zones` | Current metrics by zone |
| `GET` | `/api/v1/metrics/zones/{zone_id}` | Current metrics for one zone |
| `GET` | `/api/v1/congestion` | Overall and per-zone congestion |
| `GET` | `/api/v1/vehicles` | Current vehicle snapshots |
| `GET` | `/api/v1/vehicles/{vehicle_id}` | Current snapshot for one vehicle |
| `GET` | `/api/v1/alerts` | Alerts; optional `status` and `severity` filters |
| `GET` | `/api/v1/alerts/counts` | Total, active, resolved and active severity counts |
| `GET` | `/api/v1/predictions` | Current zone metrics with available 5/10/15-minute estimates |
| `GET` | `/api/v1/predictions/{zone_id}` | Prediction for one zone |
| `GET` | `/api/v1/predictions/evaluation` | In-memory forecast evaluation by horizon |
| `WS` | `/ws/metrics` | Live metrics, prediction and alert events |
| `GET` | `/docs` | Swagger UI |
| `GET` | `/openapi.json` | OpenAPI document |
| `GET` | `/openapi.yaml` | OpenAPI document in YAML when PyYAML is available |

The service accepts telemetry with `speed_kmh` and `event_time`; legacy payloads using `speed` and `timestamp` are normalized. A typical payload also contains `vehicle_id`, `vehicle_type`, `latitude`, `longitude`, and `zone_id`. `vehicle_type` and `zone_id` default to `unknown` when omitted.

## WebSocket

Connect to `ws://localhost:8000/ws/metrics`. The socket sends JSON text events:

- `traffic.metrics` — measured current summary and zone metrics
- `traffic.predictions` — separate trend estimates and their availability
- `traffic.alert` — alert creation, update, or resolution

The server sends the latest metrics and prediction snapshots to a new client when available. Each subscriber has a bounded queue; if a client is too slow, older queued events may be dropped to keep newer updates flowing. The frontend reconnects after a dropped connection.

For a simple terminal client, run `python ws_test_client.py` from the repository root while the backend is running.

## Tests and checks

From the repository root, with the Python virtual environment active:

```powershell
python -m pytest -v
```

The backend tests cover telemetry validation, metrics, Kafka behavior, API and WebSocket responses, alerts, predictions and evaluation, simulator output, and pipeline/event-bus behavior.

For frontend type-check/build and lint:

```powershell
Set-Location .\frontend
npm run build
npm run lint
```

## Docker

The included Dockerfile packages the backend. Build and run it from the repository root after creating and configuring `.env`:

```powershell
docker build -t trafficiq .
docker run --env-file .env -p 8000:8000 trafficiq
```

The image starts the backend only; it does not start the frontend, simulator, or Kafka broker.

## Limitations and future improvements

- The backend stores latest vehicle state, alert lifecycle, prediction history, and forecast evaluation only in process memory. It does not persist data across restarts or provide historical analytics.
- The API does not implement authentication or authorization; deploy it only in a suitably protected environment.
- Real traffic depends on an external producer publishing valid telemetry. The bundled simulator is synthetic and should not be presented as a live feed.
- Congestion predictions are short-horizon trend estimates, not ML-trained forecasts. They require recent samples; initial forecasts can be unavailable. The confidence score is heuristic, and evaluation requires enough actual forecast-to-measurement matches.
- Route durations and distances come from OSRM estimates. Traffic exposure is calculated from route samples matched to nearby vehicle GPS points and zone-level metrics/available estimates; it is not measured at road-segment level and can have incomplete coverage.
- Map tiles, place lookup, and routing use external OpenStreetMap-based services and require internet access; availability and usage limits are controlled by those providers.
- Potential next steps include durable time-series storage, historical reporting, access to validated road-level traffic data, a trained and calibrated prediction model, and configurable frontend API origins.
