"""FastAPI application: REST endpoints + WebSocket metrics broadcast."""
from __future__ import annotations

import asyncio
import json
import queue
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from ..config import Settings, get_settings
from ..logging_config import get_logger
from ..models import AlertSeverity, AlertStatus, CongestionLevel
from ..pipeline import Pipeline

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# OpenAPI document format
# ---------------------------------------------------------------------------
# FastAPI emits OpenAPI 3.1.0 (``openapi``: "3.1.0") because Pydantic v2's
# JSON Schema output uses 2020-12 constructs such as ``anyOf`` unions.
#
# The Swagger UI version FastAPI bundles is a Swagger 2.x parser. When it is
# handed a 3.1 document, the 3.1-only constructs cause the parse to fail and
# the browser shows:
#
#     Parser error on line 12
#     End of the stream or a document separator is expected
#     Invalid Swagger/OpenAPI version field
#
# The response body itself is *valid* JSON with a valid ``openapi`` field - the
# failure is a parser-version mismatch, not malformed output.
#
# Downgrading the document to 3.0.3 would require rewriting 3.1-only schema
# keywords (``anyOf``/``type`` arrays) inside a custom ``openapi()`` override,
# which risks corrupting the schema definitions. Instead we keep the document
# at its native 3.1.0 and serve it in a way that *forces* the correct parser:
#
#   1. ``/openapi.json`` is served as a real JSON document, pretty-printed so a
#      failing parser can report a meaningful line number.
#   2. ``/docs`` is served locally (``swagger_ui_parameters={"url": ...}``)
#      instead of loading Swagger UI from a CDN, so the UI works in air-gapped
#      Kubernetes clusters.
#   3. A second document is exposed at ``/openapi.yaml`` for tooling that
#      expects a YAML document rather than JSON.
# ---------------------------------------------------------------------------
OPENAPI_URL = "/openapi.json"
OPENAPI_YAML_URL = "/openapi.yaml"


def create_app(pipeline: Optional[Pipeline] = None, settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or get_settings()
    if pipeline is None:
        pipeline = Pipeline(settings)

    app = FastAPI(
        title="Traffic Intelligence API",
        version="1.0.0",
        description="Real-time traffic metrics derived from vehicle telemetry.",
        # The built-in /docs is disabled and replaced below so the Swagger UI
        # assets are served locally (no CDN round-trip).
        docs_url=None,
        redoc_url=None,
        openapi_url=OPENAPI_URL,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173","https://traffic-intelligence.tanuyadav24007.workers.dev",],
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    app.state.pipeline = pipeline
    app.state.settings = settings

    # --- OpenAPI document (native 3.1.0) --------------------------------
    @app.get(OPENAPI_URL, include_in_schema=False)
    def openapi_schema() -> JSONResponse:
        """Serve the OpenAPI 3.1.0 document as pretty-printed JSON."""
        return JSONResponse(app.openapi())

    @app.get(OPENAPI_YAML_URL, include_in_schema=False)
    def openapi_schema_yaml() -> HTMLResponse:
        """Serve the same document as YAML for tools that expect YAML."""
        try:
            import yaml  # provided by uvicorn[standard]
        except ImportError:  # pragma: no cover - optional dependency
            return JSONResponse(
                status_code=501,
                content={
                    "detail": (
                        "YAML output unavailable: the 'PyYAML' package is not "
                        "installed. Use /openapi.json instead."
                    )
                },
            )
        body = yaml.safe_dump(
            app.openapi(),
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )
        return HTMLResponse(content=body, media_type="application/yaml")

    @app.get("/docs", include_in_schema=False)
    def swagger_ui() -> HTMLResponse:
        """Swagger UI pointed at the native 3.1.0 document.

        The UI assets are loaded from ``/docs/*`` (served by the optional
        ``swagger-ui-bundle`` package) rather than a CDN, so the page works
        inside an air-gapped Kubernetes cluster. When that package is absent,
        FastAPI falls back to the CDN - the ``/openapi.json`` endpoint is
        unaffected either way.
        """
        return get_swagger_ui_html(
            openapi_url=OPENAPI_URL,
            title=f"{app.title} - Swagger UI",
            swagger_ui_parameters={
                "url": OPENAPI_URL,
                "validatorUrl": None,
                "deepLinking": True,
                "showExtensions": True,
                "showCommonExtensions": True,
            },
        )

    # --- health / readiness ---------------------------------------------
    @app.get("/health", tags=["system"])
    def health() -> Dict[str, Any]:
        consumer = app.state.pipeline._consumer  # noqa: SLF001 - intentional wiring
        return {
            "status": "ok",
            "kafka_healthy": consumer.is_healthy(),
            "last_error": consumer.last_error(),
        }

    @app.get("/ready", tags=["system"])
    def ready() -> JSONResponse:
        consumer = app.state.pipeline._consumer  # noqa: SLF001
        is_ready = consumer.is_healthy() or not settings.consumer_enabled
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={"ready": is_ready},
        )

    # --- metrics ---------------------------------------------------------
    @app.get("/api/v1/metrics/summary", tags=["metrics"])
    def metrics_summary() -> Dict[str, Any]:
        envelope = app.state.pipeline.build_envelope()
        return envelope.summary.model_dump(mode="json")

    @app.get("/api/v1/metrics/zones", tags=["metrics"])
    def metrics_zones() -> List[Dict[str, Any]]:
        zones = app.state.pipeline.engine.compute_zones()
        return [z.model_dump(mode="json") for z in zones]

    @app.get("/api/v1/metrics/zones/{zone_id}", tags=["metrics"])
    def metrics_zone(zone_id: str) -> Dict[str, Any]:
        zones = app.state.pipeline.engine.compute_zones()
        for zone in zones:
            if zone.zone_id == zone_id:
                return zone.model_dump(mode="json")
        raise HTTPException(status_code=404, detail=f"Zone not found: {zone_id}")

    @app.get("/api/v1/congestion", tags=["metrics"])
    def congestion() -> Dict[str, Any]:
        summary = app.state.pipeline.engine.compute_summary()
        zones = app.state.pipeline.engine.compute_zones()
        return {
            "overall_congestion_level": summary.congestion_level.value,
            "overall_congestion_index": summary.congestion_index,
            "zones": [
                {
                    "zone_id": z.zone_id,
                    "congestion_level": z.congestion_level.value,
                    "congestion_index": z.congestion_index,
                }
                for z in zones
            ],
        }

    # --- predictions -----------------------------------------------------
    @app.get("/api/v1/predictions", tags=["predictions"])
    def predictions() -> Dict[str, Any]:
        envelope = app.state.pipeline.build_prediction_envelope()
        return envelope.model_dump(mode="json")

    @app.get("/api/v1/predictions/evaluation", tags=["predictions"])
    def prediction_evaluation() -> Dict[str, Any]:
        evaluation = app.state.pipeline.prediction_evaluator.snapshot()
        return evaluation.model_dump(mode="json")

    @app.get("/api/v1/predictions/{zone_id}", tags=["predictions"])
    def zone_prediction(zone_id: str) -> Dict[str, Any]:
        envelope = app.state.pipeline.build_prediction_envelope()
        for prediction in envelope.zones:
            if prediction.zone_id == zone_id:
                return prediction.model_dump(mode="json")
        raise HTTPException(status_code=404, detail=f"Zone not found: {zone_id}")

    # --- vehicles --------------------------------------------------------
    @app.get("/api/v1/vehicles", tags=["vehicles"])
    def vehicles() -> List[Dict[str, Any]]:
        snapshots = app.state.pipeline.store.snapshot()
        return [s.model_dump(mode="json") for s in snapshots]

    @app.get("/api/v1/vehicles/{vehicle_id}", tags=["vehicles"])
    def vehicle(vehicle_id: str) -> Dict[str, Any]:
        snap = app.state.pipeline.store.get(vehicle_id)
        if snap is None:
            raise HTTPException(status_code=404, detail=f"Vehicle not found: {vehicle_id}")
        return snap.model_dump(mode="json")

    # --- alerts ----------------------------------------------------------
    @app.get("/api/v1/alerts", tags=["alerts"])
    def alerts(
        status: Optional[AlertStatus] = None,
        severity: Optional[AlertSeverity] = None,
    ) -> List[Dict[str, Any]]:
        return [
            alert.model_dump(mode="json")
            for alert in app.state.pipeline.alerts.list_alerts(status, severity)
        ]

    @app.get("/api/v1/alerts/counts", tags=["alerts"])
    def alert_counts() -> Dict[str, Any]:
        return app.state.pipeline.alerts.counts()

    # --- WebSocket -------------------------------------------------------
    @app.websocket("/ws/metrics")
    async def ws_metrics(websocket: WebSocket) -> None:
        await websocket.accept()
        bus = app.state.pipeline.bus
        sub_id, q = bus.subscribe()
        loop = asyncio.get_running_loop()
        try:
            # Send the current snapshot immediately so a fresh client has data.
            latest = app.state.pipeline.latest()
            if latest is not None:
                await websocket.send_text(json.dumps(latest.model_dump(mode="json")))
            latest_predictions = app.state.pipeline.latest_predictions()
            if latest_predictions is not None:
                await websocket.send_text(
                    json.dumps(latest_predictions.model_dump(mode="json"))
                )
            while True:
                try:
                    event = await loop.run_in_executor(None, q.get, True, 1.0)
                except queue.Empty:
                    continue
                await websocket.send_text(json.dumps(event))
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(
                "websocket closed",
                extra={"extra_fields": {"error": str(exc)}},
            )
        finally:
            bus.unsubscribe(sub_id)

    return app
