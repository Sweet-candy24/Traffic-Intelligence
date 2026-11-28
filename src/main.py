"""Entry point: starts the pipeline and serves the FastAPI app with uvicorn."""
from __future__ import annotations

from pathlib import Path

import uvicorn
from dotenv import load_dotenv

# Load .env from the project root (the parent of this ``src`` package) BEFORE
# any configuration is read, so Settings.from_env() sees the values regardless
# of the terminal's current working directory. Existing process environment
# variables always win (override=False), so real deployments are unaffected.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=_PROJECT_ROOT / ".env", override=False)

from .api.app import create_app  # noqa: E402
from .config import get_settings  # noqa: E402
from .logging_config import configure_logging, get_logger  # noqa: E402
from .pipeline import Pipeline  # noqa: E402

logger = get_logger(__name__)


def _assert_port_available(host: str, port: int) -> None:
    """Fail fast with a clear message if the HTTP port is already bound.

    Uvicorn's own ``OSError: [Errno 98] address already in use`` surfaces only
    after the Kafka pipeline has started, and does not say *what* is holding
    the port. Checking first keeps startup ordering safe and gives the operator
    an actionable message.
    """
    import errno
    import socket

    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    try:
        probe.bind((probe_host, port))
        probe.close()

        checker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if checker.connect_ex((probe_host, port)) == 0:
                raise OSError(errno.EADDRINUSE, "address already in use")
        finally:
            checker.close()
    except OSError as exc:
        logger.error(
            "HTTP port already in use - another backend instance is running",
            extra={
                "extra_fields": {
                    "host": host,
                    "port": port,
                    "error": str(exc),
                    "hint": (
                        "Stop the existing instance before starting a new one. "
                        "Find it with: "
                        f"grep -l . /proc/*/cmdline 2>/dev/null | xargs -r grep -l 'src.main'"
                    ),
                }
            },
        )
        raise SystemExit(98) from exc
    finally:
        probe.close()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)

    _assert_port_available(settings.http_server_host, settings.http_server_port)

    pipeline = Pipeline(settings)
    pipeline.install_signal_handlers()
    pipeline.start()

    app = create_app(pipeline=pipeline, settings=settings)
    logger.info(
        "starting HTTP server",
        extra={
            "extra_fields": {
                "host": settings.http_server_host,
                "port": settings.http_server_port,
            }
        },
    )
    try:
        uvicorn.run(
            app,
            host=settings.http_server_host,
            port=settings.http_server_port,
            log_config=None,
        )
    finally:
        pipeline.stop()


if __name__ == "__main__":
    main()
