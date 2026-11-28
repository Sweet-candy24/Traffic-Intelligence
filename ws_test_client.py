import json

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


WEBSOCKET_URL = "ws://localhost:8000/ws/metrics"


def main() -> None:
    print(f"Connecting to {WEBSOCKET_URL}...")

    try:
        with connect(WEBSOCKET_URL, open_timeout=5) as websocket:
            print("Connected. Waiting for messages (Ctrl+C to disconnect).")

            while True:
                message = websocket.recv()

                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    print(f"\nReceived non-JSON message: {message}")
                    continue

                print("\nReceived JSON:")
                print(json.dumps(payload, indent=2, ensure_ascii=False))

    except KeyboardInterrupt:
        print("\nCtrl+C received. Disconnecting.")
    except (ConnectionError, OSError, WebSocketException) as exc:
        print(f"Connection error: {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
