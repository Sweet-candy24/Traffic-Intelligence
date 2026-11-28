# TrafficIQ Frontend

The TrafficIQ dashboard is a React and TypeScript application built with Vite. It displays the backend's current traffic metrics, vehicle positions, alerts, predictions, and route comparisons.

## Requirements

- Node.js and npm
- The TrafficIQ backend running at `http://localhost:8000` for live data

The frontend currently targets the backend at `http://localhost:8000` and its WebSocket at `ws://localhost:8000/ws/metrics`.

## Install and run

From this directory:

```sh
npm ci
npm run dev
```

Open the local URL printed by Vite (normally `http://localhost:5173`). For backend setup and Kafka configuration, see the [root project README](../README.md).

## Build and lint

```sh
npm run build
npm run lint
```

The build command runs the TypeScript project checks and creates a production bundle in `dist/`.
