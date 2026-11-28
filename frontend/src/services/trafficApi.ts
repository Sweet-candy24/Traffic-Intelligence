export interface TrafficSummary {
  total_vehicles: number
  active_vehicles: number
  stopped_vehicles: number
  average_speed_kmh: number
  vehicle_density: number
  congestion_index: number
  congestion_level: string
  window_seconds: number
}

export interface ZoneMetrics {
  zone_id: string
  vehicle_count: number
  active_vehicles: number
  stopped_vehicles: number
  average_speed_kmh: number
  density: number
  congestion_index: number
  congestion_level: string
}

export interface Vehicle {
  vehicle_id: string
  vehicle_type: string
  latitude: number
  longitude: number
  speed_kmh: number
  zone_id: string
  event_time: string
  received_at: string
}

export type AlertSeverity = 'INFO' | 'WARNING' | 'CRITICAL'
export type AlertStatus = 'ACTIVE' | 'RESOLVED'
export type AlertType = 'CONGESTION' | 'SUDDEN_SLOWDOWN' | 'STOPPED_VEHICLE'

export interface TrafficAlert {
  alert_id: string
  alert_type: AlertType
  severity: AlertSeverity
  title: string
  description: string
  zone_id: string | null
  vehicle_id: string | null
  created_at: string
  status: AlertStatus
}

export interface TrafficAlertEvent {
  event_type: 'traffic.alert'
  alert: TrafficAlert
}

export interface TrafficMetricsEvent {
  event_type: 'traffic.metrics'
  schema_version: string
  generated_at: string
  summary: TrafficSummary
  zones: ZoneMetrics[]
}

export interface CongestionForecast {
  horizon_minutes: number
  predicted_congestion_index: number | null
  congestion_level: string
  confidence: number
  confidence_type: string
  available: boolean
  reason: string | null
}

export interface ZonePrediction {
  zone_id: string
  current_metrics: ZoneMetrics
  forecasts: CongestionForecast[]
}

export interface TrafficPredictionEvent {
  event_type: 'traffic.predictions'
  schema_version: string
  generated_at: string
  method: string
  is_ml_trained: boolean
  zones: ZonePrediction[]
}

export interface PredictionHorizonEvaluation {
  horizon_minutes: number
  mae: number | null
  sample_count: number
  minimum_samples_required: number
  available: boolean
  reason: string | null
}

export interface PredictionEvaluation {
  generated_at: string
  minimum_samples_required: number
  horizons: PredictionHorizonEvaluation[]
}

const API_BASE_URL = 'http://localhost:8000'
export const METRICS_WEBSOCKET_URL = 'ws://localhost:8000/ws/metrics'

async function getJson(path: string): Promise<unknown> {
  const response = await fetch(`${API_BASE_URL}${path}`)

  if (!response.ok) {
    throw new Error(`Traffic API request failed (${response.status} ${response.statusText})`)
  }

  return response.json()
}

export async function fetchVehicles(): Promise<Vehicle[]> {
  const vehicles: unknown = await getJson('/api/v1/vehicles')
  if (!Array.isArray(vehicles) || !vehicles.every(isVehicle)) {
    throw new Error('Traffic API returned invalid vehicle data.')
  }
  return vehicles
}

export async function fetchTrafficSummary(): Promise<TrafficSummary> {
  const summary: unknown = await getJson('/api/v1/metrics/summary')
  if (!isTrafficSummary(summary)) {
    throw new Error('Traffic API returned an invalid summary response.')
  }
  return summary
}

export async function fetchZoneMetrics(): Promise<ZoneMetrics[]> {
  const zones: unknown = await getJson('/api/v1/metrics/zones')
  if (!Array.isArray(zones) || !zones.every(isZoneMetrics)) {
    throw new Error('Traffic API returned invalid zone metrics.')
  }
  return zones
}

export async function fetchTrafficAlerts(): Promise<TrafficAlert[]> {
  const alerts: unknown = await getJson('/api/v1/alerts')
  if (!Array.isArray(alerts) || !alerts.every(isTrafficAlert)) {
    throw new Error('Traffic API returned invalid alert data.')
  }
  return alerts
}

export async function fetchTrafficPredictions(): Promise<TrafficPredictionEvent> {
  const predictions: unknown = await getJson('/api/v1/predictions')
  if (!isTrafficPredictionEvent(predictions)) {
    throw new Error('Traffic API returned invalid prediction data.')
  }
  return predictions
}

export async function fetchPredictionEvaluation(): Promise<PredictionEvaluation> {
  const evaluation: unknown = await getJson('/api/v1/predictions/evaluation')
  if (!isPredictionEvaluation(evaluation)) {
    throw new Error('Traffic API returned invalid prediction evaluation data.')
  }
  return evaluation
}

export function isTrafficMetricsEvent(value: unknown): value is TrafficMetricsEvent {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const event = value as Partial<TrafficMetricsEvent>
  return (
    event.event_type === 'traffic.metrics' &&
    typeof event.schema_version === 'string' &&
    typeof event.generated_at === 'string' &&
    isTrafficSummary(event.summary) &&
    Array.isArray(event.zones) &&
    event.zones.every(isZoneMetrics)
  )
}

export function isTrafficAlertEvent(value: unknown): value is TrafficAlertEvent {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const event = value as Partial<TrafficAlertEvent>
  return event.event_type === 'traffic.alert' && isTrafficAlert(event.alert)
}

export function isTrafficPredictionEvent(value: unknown): value is TrafficPredictionEvent {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const event = value as Partial<TrafficPredictionEvent>
  return (
    event.event_type === 'traffic.predictions' &&
    typeof event.schema_version === 'string' &&
    typeof event.generated_at === 'string' &&
    typeof event.method === 'string' &&
    typeof event.is_ml_trained === 'boolean' &&
    Array.isArray(event.zones) &&
    event.zones.every(isZonePrediction)
  )
}

function isPredictionEvaluation(value: unknown): value is PredictionEvaluation {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const evaluation = value as Partial<PredictionEvaluation>
  return (
    typeof evaluation.generated_at === 'string' &&
    typeof evaluation.minimum_samples_required === 'number' &&
    Number.isInteger(evaluation.minimum_samples_required) &&
    evaluation.minimum_samples_required > 0 &&
    Array.isArray(evaluation.horizons) &&
    evaluation.horizons.every(isPredictionHorizonEvaluation)
  )
}

function isPredictionHorizonEvaluation(
  value: unknown,
): value is PredictionHorizonEvaluation {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const horizon = value as Partial<PredictionHorizonEvaluation>
  const validMae =
    (typeof horizon.mae === 'number' &&
      Number.isFinite(horizon.mae) &&
      horizon.mae >= 0) ||
    horizon.mae === null
  return (
    typeof horizon.horizon_minutes === 'number' &&
    Number.isInteger(horizon.horizon_minutes) &&
    validMae &&
    typeof horizon.sample_count === 'number' &&
    Number.isInteger(horizon.sample_count) &&
    horizon.sample_count >= 0 &&
    typeof horizon.minimum_samples_required === 'number' &&
    Number.isInteger(horizon.minimum_samples_required) &&
    horizon.minimum_samples_required > 0 &&
    typeof horizon.available === 'boolean' &&
    (horizon.available
      ? horizon.mae !== null && horizon.sample_count >= horizon.minimum_samples_required
      : horizon.mae === null && typeof horizon.reason === 'string') &&
    (typeof horizon.reason === 'string' || horizon.reason === null)
  )
}

function isTrafficAlert(value: unknown): value is TrafficAlert {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const alert = value as Partial<TrafficAlert>
  return (
    typeof alert.alert_id === 'string' &&
    (alert.alert_type === 'CONGESTION' ||
      alert.alert_type === 'SUDDEN_SLOWDOWN' ||
      alert.alert_type === 'STOPPED_VEHICLE') &&
    (alert.severity === 'INFO' ||
      alert.severity === 'WARNING' ||
      alert.severity === 'CRITICAL') &&
    typeof alert.title === 'string' &&
    typeof alert.description === 'string' &&
    (typeof alert.zone_id === 'string' || alert.zone_id === null) &&
    (typeof alert.vehicle_id === 'string' || alert.vehicle_id === null) &&
    typeof alert.created_at === 'string' &&
    (alert.status === 'ACTIVE' || alert.status === 'RESOLVED')
  )
}

function isTrafficSummary(value: unknown): value is TrafficSummary {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const summary = value as Partial<TrafficSummary>
  return (
    typeof summary.total_vehicles === 'number' &&
    typeof summary.active_vehicles === 'number' &&
    typeof summary.stopped_vehicles === 'number' &&
    typeof summary.average_speed_kmh === 'number' &&
    typeof summary.vehicle_density === 'number' &&
    typeof summary.congestion_index === 'number' &&
    typeof summary.congestion_level === 'string' &&
    typeof summary.window_seconds === 'number'
  )
}

function isZoneMetrics(value: unknown): value is ZoneMetrics {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const zone = value as Partial<ZoneMetrics>
  return (
    typeof zone.zone_id === 'string' &&
    typeof zone.vehicle_count === 'number' &&
    typeof zone.active_vehicles === 'number' &&
    typeof zone.stopped_vehicles === 'number' &&
    typeof zone.average_speed_kmh === 'number' &&
    typeof zone.density === 'number' &&
    typeof zone.congestion_index === 'number' &&
    typeof zone.congestion_level === 'string'
  )
}

function isZonePrediction(value: unknown): value is ZonePrediction {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const prediction = value as Partial<ZonePrediction>
  return (
    typeof prediction.zone_id === 'string' &&
    isZoneMetrics(prediction.current_metrics) &&
    Array.isArray(prediction.forecasts) &&
    prediction.forecasts.every(isCongestionForecast)
  )
}

function isCongestionForecast(value: unknown): value is CongestionForecast {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const forecast = value as Partial<CongestionForecast>
  return (
    typeof forecast.horizon_minutes === 'number' &&
    (typeof forecast.predicted_congestion_index === 'number' ||
      forecast.predicted_congestion_index === null) &&
    typeof forecast.congestion_level === 'string' &&
    typeof forecast.confidence === 'number' &&
    forecast.confidence >= 0 &&
    forecast.confidence <= 1 &&
    typeof forecast.confidence_type === 'string' &&
    typeof forecast.available === 'boolean' &&
    (typeof forecast.reason === 'string' || forecast.reason === null)
  )
}

function isVehicle(value: unknown): value is Vehicle {
  if (typeof value !== 'object' || value === null) {
    return false
  }

  const vehicle = value as Partial<Vehicle>
  return (
    typeof vehicle.vehicle_id === 'string' &&
    typeof vehicle.vehicle_type === 'string' &&
    typeof vehicle.latitude === 'number' &&
    Number.isFinite(vehicle.latitude) &&
    vehicle.latitude >= -90 &&
    vehicle.latitude <= 90 &&
    typeof vehicle.longitude === 'number' &&
    Number.isFinite(vehicle.longitude) &&
    vehicle.longitude >= -180 &&
    vehicle.longitude <= 180 &&
    typeof vehicle.speed_kmh === 'number' &&
    Number.isFinite(vehicle.speed_kmh) &&
    typeof vehicle.zone_id === 'string' &&
    typeof vehicle.event_time === 'string' &&
    typeof vehicle.received_at === 'string'
  )
}
