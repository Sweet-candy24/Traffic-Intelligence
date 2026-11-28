import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  CircleMarker,
  MapContainer,
  Marker,
  Polyline,
  TileLayer,
  Tooltip,
  useMap,
} from 'react-leaflet'
import { divIcon, latLngBounds, type LatLngTuple } from 'leaflet'
import { AlertTriangle, ArrowRight, Clock3, MapPin, Route, Search } from 'lucide-react'

import {
  fetchAlternativeRoutes,
  geocodeAddress,
  type RouteLocation,
  type RoutedAlternative,
} from '../services/routingApi'
import {
  fetchVehicles,
  type TrafficPredictionEvent,
  type Vehicle,
  type ZoneMetrics,
  type ZonePrediction,
} from '../services/trafficApi'
import './RoutePlanner.css'

interface RoutePlannerProps {
  zones: ZoneMetrics[] | null
  predictions: TrafficPredictionEvent | null
}

interface RouteSample {
  position: LatLngTuple
  congestionIndex: number | null
  congestionLevel: string | null
}

interface AnalyzedRoute extends RoutedAlternative {
  samples: RouteSample[]
  trafficCoverage: number
  congestionExposure: number | null
  congestedZones: string[] | null
  predictedSampleCount: number
}

const MUMBAI_CENTER: LatLngTuple = [19.076, 72.8777]
const ROUTE_SAMPLE_SPACING_METERS = 300
const NEARBY_VEHICLE_RADIUS_METERS = 500
const ROUTE_COLORS = ['#38bdf8', '#a78bfa', '#f59e0b']
const numberFormatter = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 })

function RouteMap({
  routes,
  selectedRouteId,
  origin,
  destination,
  onSelectRoute,
}: {
  routes: AnalyzedRoute[]
  selectedRouteId: number | null
  origin: RouteLocation | null
  destination: RouteLocation | null
  onSelectRoute: (routeId: number) => void
}) {
  const selectedRoute = routes.find((route) => route.id === selectedRouteId)
  const routePositions = useMemo(
    () => routes.flatMap((route) =>
      route.coordinates.map(([longitude, latitude]) => [latitude, longitude] as LatLngTuple),
    ),
    [routes],
  )

  return (
    <div className="route-map">
      <MapContainer
        center={MUMBAI_CENTER}
        zoom={11}
        scrollWheelZoom
        className="route-map__leaflet"
      >
        <RouteMapBounds positions={routePositions} />
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {routes.map((route, index) => {
          const selected = route.id === selectedRouteId
          return (
            <Polyline
              key={route.id}
              positions={route.coordinates.map(
                ([longitude, latitude]) => [latitude, longitude] as LatLngTuple,
              )}
              pathOptions={{
                color: ROUTE_COLORS[index % ROUTE_COLORS.length],
                weight: selected ? 7 : 4,
                opacity: selected ? 0.95 : 0.55,
              }}
              eventHandlers={{ click: () => onSelectRoute(route.id) }}
            />
          )
        })}
        {selectedRoute?.samples.map((sample, index) => (
          <CircleMarker
            key={`${selectedRoute.id}-${index}`}
            center={sample.position}
            radius={3}
            pathOptions={{
            color: sampleColor(sample.congestionLevel),
            fillColor: sampleColor(sample.congestionLevel),
              fillOpacity: 0.9,
              weight: 1,
            }}
          >
            <Tooltip>
              {sample.congestionIndex === null
                ? 'Traffic information unavailable nearby'
                : `Nearby zone congestion index: ${sample.congestionIndex.toFixed(2)}`}
            </Tooltip>
          </CircleMarker>
        ))}
        {origin && <LocationMarker location={origin} label="Origin" />}
        {destination && <LocationMarker location={destination} label="Destination" />}
      </MapContainer>
      <div className="route-map__legend" aria-label="Map legend">
        <span><i className="route-map__legend-dot route-map__legend-dot--low" />Free flow</span>
        <span><i className="route-map__legend-dot route-map__legend-dot--medium" />Moderate</span>
        <span><i className="route-map__legend-dot route-map__legend-dot--high" />Heavy / gridlock</span>
        <span><i className="route-map__legend-dot route-map__legend-dot--unknown" />No nearby data</span>
      </div>
    </div>
  )
}

function RouteMapBounds({ positions }: { positions: LatLngTuple[] }) {
  const map = useMap()

  useEffect(() => {
    if (positions.length > 1) {
      map.fitBounds(latLngBounds(positions), { padding: [40, 40], maxZoom: 14 })
    }
  }, [map, positions])

  return null
}

function LocationMarker({ location, label }: { location: RouteLocation; label: string }) {
  const icon = useMemo(
    () =>
      divIcon({
        className: 'route-location-icon',
        html: `<span class="route-location-marker route-location-marker--${label.toLowerCase()}"></span>`,
        iconSize: [20, 20],
        iconAnchor: [10, 10],
      }),
    [label],
  )

  return (
    <Marker position={[location.latitude, location.longitude]} icon={icon}>
      <Tooltip>{label}: {location.displayName}</Tooltip>
    </Marker>
  )
}

function RoutePlanner({ zones, predictions }: RoutePlannerProps) {
  const [originInput, setOriginInput] = useState('')
  const [destinationInput, setDestinationInput] = useState('')
  const [origin, setOrigin] = useState<RouteLocation | null>(null)
  const [destination, setDestination] = useState<RouteLocation | null>(null)
  const [routes, setRoutes] = useState<AnalyzedRoute[]>([])
  const [selectedRouteId, setSelectedRouteId] = useState<number | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const requestId = useRef(0)

  const metricByZone = useMemo(() => {
    const metrics = new Map((zones ?? []).map((zone) => [zone.zone_id, zone]))
    for (const prediction of predictions?.zones ?? []) {
      if (!metrics.has(prediction.zone_id)) {
        metrics.set(prediction.zone_id, prediction.current_metrics)
      }
    }
    return metrics
  }, [predictions, zones])

  const sortedRoutes = useMemo(
    () => [...routes].sort(compareRoutes),
    [routes],
  )
  const recommendedRouteId = sortedRoutes[0]?.id ?? null

  useEffect(() => () => {
    requestId.current += 1
  }, [])

  const findRoutes = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const originQuery = originInput.trim()
    const destinationQuery = destinationInput.trim()
    if (!originQuery || !destinationQuery) {
      setError('Enter both an origin and a destination.')
      return
    }

    const currentRequestId = ++requestId.current
    setLoading(true)
    setError(null)
    setRoutes([])
    setOrigin(null)
    setDestination(null)
    setSelectedRouteId(null)

    try {
      const start = await geocodeAddress(originQuery)
      const end = await geocodeAddress(destinationQuery)
      const [alternatives, vehicleResult] = await Promise.all([
        fetchAlternativeRoutes(start, end),
        fetchVehicles().then(
          (vehicles) => ({ vehicles, error: null as string | null }),
          (requestError: unknown) => ({
            vehicles: null,
            error: requestError instanceof Error
              ? requestError.message
              : 'Unable to load vehicle locations.',
          }),
        ),
      ])

      if (requestId.current !== currentRequestId) {
        return
      }

      setOrigin(start)
      setDestination(end)
      const analyzed = alternatives.map((route, index) => ({
        ...route,
        id: index,
        ...analyzeRoute(route, vehicleResult.vehicles, metricByZone, predictions?.zones ?? []),
      }))
      setRoutes(analyzed)
      setSelectedRouteId(analyzed[0]?.id ?? null)
      if (vehicleResult.error) {
        setError(`Routes loaded, but traffic context is unavailable: ${vehicleResult.error}`)
      } else if (analyzed.every((route) => route.trafficCoverage === 0)) {
        setError('Routes loaded, but no nearby vehicle samples matched the available zone metrics.')
      }
    } catch (requestError) {
      if (requestId.current === currentRequestId) {
        setError(
          requestError instanceof Error
            ? requestError.message
            : 'Unable to calculate route alternatives.',
        )
      }
    } finally {
      if (requestId.current === currentRequestId) {
        setLoading(false)
      }
    }
  }

  const recommendation = sortedRoutes.find((route) => route.id === recommendedRouteId)
  const hasTrafficContext = sortedRoutes.some((route) => route.congestionExposure !== null)

  return (
    <div className="route-planner">
      <section className="route-planner__intro">
        <div>
          <h2>Plan a smarter trip</h2>
          <p>Compare provider travel estimates with nearby zone-level traffic intelligence.</p>
        </div>
        <span><Route size={15} /> Up to 3 alternatives</span>
      </section>

      <div className="route-planner__layout">
        <section className="route-planner__map-column">
          <form className="route-planner__form" onSubmit={(event) => void findRoutes(event)}>
            <label>
              <span><MapPin size={15} /> Origin</span>
              <input
                value={originInput}
                onChange={(event) => setOriginInput(event.target.value)}
                placeholder="e.g. Bandra West, Mumbai"
                required
              />
            </label>
            <ArrowRight className="route-planner__form-arrow" size={18} />
            <label>
              <span><MapPin size={15} /> Destination</span>
              <input
                value={destinationInput}
                onChange={(event) => setDestinationInput(event.target.value)}
                placeholder="e.g. Fort, Mumbai"
                required
              />
            </label>
            <button type="submit" disabled={loading}>
              <Search size={16} />
              {loading ? 'Finding routes...' : 'Compare routes'}
            </button>
          </form>

          {error && (
            <p className="route-planner__message" role="status">
              <AlertTriangle size={15} /> {error}
            </p>
          )}

          <RouteMap
            routes={sortedRoutes}
            selectedRouteId={selectedRouteId}
            origin={origin}
            destination={destination}
            onSelectRoute={setSelectedRouteId}
          />
        </section>

        <aside className="route-planner__results">
          <div className="route-planner__results-heading">
            <div>
              <h3>Route comparison</h3>
              <p>{sortedRoutes.length ? `${sortedRoutes.length} option${sortedRoutes.length === 1 ? '' : 's'} found` : 'Enter locations to compare'}</p>
            </div>
            <Clock3 size={17} />
          </div>

          {!sortedRoutes.length ? (
            <div className="route-planner__empty">
              <Route size={23} />
              <p>Route distance and travel times come from OpenStreetMap-compatible routing services.</p>
            </div>
          ) : (
            <div className="route-planner__route-list">
              {sortedRoutes.map((route, index) => (
                <RouteCard
                  key={route.id}
                  route={route}
                  rank={index + 1}
                  selected={route.id === selectedRouteId}
                  recommended={route.id === recommendedRouteId}
                  hasTrafficContext={hasTrafficContext}
                  onSelect={() => setSelectedRouteId(route.id)}
                />
              ))}
            </div>
          )}
          {recommendation && (
            <div className="route-planner__recommendation">
              <strong>Recommendation</strong>
              <p>{recommendationText(recommendation, hasTrafficContext)}</p>
            </div>
          )}
        </aside>
      </div>

      <p className="route-planner__disclaimer">
        Routing distance and duration are provider estimates, not live traffic measurements.
        Traffic exposure uses the mean congestion index of monitored zones within 500 m of
        vehicle GPS samples; it is not road-level traffic. Forecasts are used for matched
        zones when an available horizon is near the trip time. Unmatched route portions are
        explicitly shown as unavailable.
      </p>
    </div>
  )
}

function RouteCard({
  route,
  rank,
  selected,
  recommended,
  hasTrafficContext,
  onSelect,
}: {
  route: AnalyzedRoute
  rank: number
  selected: boolean
  recommended: boolean
  hasTrafficContext: boolean
  onSelect: () => void
}) {
  const unavailablePercent = Math.round((1 - route.trafficCoverage) * 100)
  const recommendationLabel = route.congestionExposure === null
    ? 'No nearby traffic data'
    : `${route.congestionExposure.toFixed(2)} mean exposure index`

  return (
    <button
      type="button"
      className={`route-card${selected ? ' route-card--selected' : ''}`}
      onClick={onSelect}
      aria-pressed={selected}
    >
      <span className="route-card__topline">
        <span className="route-card__title">
          <i style={{ backgroundColor: ROUTE_COLORS[(rank - 1) % ROUTE_COLORS.length] }} />
          Route {rank}
        </span>
        {recommended && <span className="route-card__recommended">Recommended</span>}
      </span>
      <span className="route-card__metrics">
        <span><strong>{formatDuration(route.durationSeconds)}</strong><small>routing estimate</small></span>
        <span><strong>{numberFormatter.format(route.distanceMeters / 1000)} km</strong><small>distance</small></span>
      </span>
      <span className="route-card__exposure">
        <span>Congestion exposure</span>
        <strong>{recommendationLabel}</strong>
      </span>
      <span className="route-card__zones">
        Congested observed zones nearby: <strong>{route.congestedZones?.length ?? 'Unavailable'}</strong>
      </span>
      <span className="route-card__coverage">
        Nearby traffic sample coverage: {Math.round(route.trafficCoverage * 100)}%
        {unavailablePercent > 0 && (
          <strong> · Traffic unavailable for about {unavailablePercent}% of sampled route</strong>
        )}
      </span>
      {hasTrafficContext && route.predictedSampleCount > 0 && (
        <span className="route-card__forecast-note">
          Forecast used for {route.predictedSampleCount} nearby route sample{route.predictedSampleCount === 1 ? '' : 's'}
        </span>
      )}
    </button>
  )
}

function analyzeRoute(
  route: RoutedAlternative,
  vehicles: Vehicle[] | null,
  metricByZone: Map<string, ZoneMetrics>,
  predictedZones: ZonePrediction[],
): Omit<AnalyzedRoute, keyof RoutedAlternative> {
  const routeCoordinates = resampleRoute(route.coordinates)
  if (!vehicles?.length || metricByZone.size === 0) {
    return {
      samples: routeCoordinates.map((position) => ({
        position,
        congestionIndex: null,
        congestionLevel: null,
      })),
      trafficCoverage: 0,
      congestionExposure: null,
      congestedZones: null,
      predictedSampleCount: 0,
    }
  }

  const predictionsByZone = new Map(predictedZones.map((prediction) => [prediction.zone_id, prediction]))
  const arrivalMinutes = route.durationSeconds / 60
  const metricSamples: { index: number; level: string; zoneId: string; predicted: boolean }[] = []
  const samples = routeCoordinates.map((position) => {
    const nearby = nearestZoneVehicle(position, vehicles, metricByZone)
    if (!nearby) {
      return { position, congestionIndex: null, congestionLevel: null }
    }

    const measuredMetric = metricByZone.get(nearby.zone_id)
    if (!measuredMetric) {
      return { position, congestionIndex: null, congestionLevel: null }
    }
    const prediction = predictionsByZone.get(nearby.zone_id)
    const forecast = (arrivalMinutes <= 15 ? prediction?.forecasts ?? [] : [])
      .filter((candidate) =>
        candidate.available && candidate.predicted_congestion_index !== null,
      )
      .sort((left, right) =>
        Math.abs(left.horizon_minutes - arrivalMinutes) -
        Math.abs(right.horizon_minutes - arrivalMinutes),
      )[0]
    const forecastIndex = forecast?.predicted_congestion_index
    const isPredicted = typeof forecastIndex === 'number'
    const index = forecastIndex ?? measuredMetric.congestion_index
    const level = isPredicted ? forecast.congestion_level : measuredMetric.congestion_level
    metricSamples.push({
      index,
      level,
      zoneId: nearby.zone_id,
      predicted: isPredicted,
    })
    return { position, congestionIndex: index, congestionLevel: level }
  })

  if (metricSamples.length === 0) {
    return {
      samples,
      trafficCoverage: 0,
      congestionExposure: null,
      congestedZones: null,
      predictedSampleCount: 0,
    }
  }

  const congestedZones = new Set(
    metricSamples
      .filter((sample) =>
        sample.level.toUpperCase() === 'HEAVY' ||
        sample.level.toUpperCase() === 'GRIDLOCK',
      )
      .map((sample) => sample.zoneId),
  )
  return {
    samples,
    trafficCoverage: metricSamples.length / routeCoordinates.length,
    congestionExposure:
      metricSamples.reduce((total, sample) => total + sample.index, 0) / metricSamples.length,
    congestedZones: [...congestedZones],
    predictedSampleCount: metricSamples.filter((sample) => sample.predicted).length,
  }
}

function nearestZoneVehicle(
  position: LatLngTuple,
  vehicles: Vehicle[],
  metricByZone: Map<string, ZoneMetrics>,
): Vehicle | null {
  let closest: Vehicle | null = null
  let closestDistance = NEARBY_VEHICLE_RADIUS_METERS
  for (const vehicle of vehicles) {
    const metric = metricByZone.get(vehicle.zone_id)
    if (!metric || metric.congestion_level.toUpperCase() === 'UNKNOWN') {
      continue
    }
    const distance = haversineDistance(
      position[0],
      position[1],
      vehicle.latitude,
      vehicle.longitude,
    )
    if (distance < closestDistance) {
      closest = vehicle
      closestDistance = distance
    }
  }
  return closest
}

function resampleRoute(coordinates: [number, number][]): LatLngTuple[] {
  const points = coordinates.map(([longitude, latitude]) => [latitude, longitude] as LatLngTuple)
  if (points.length < 2) {
    return points
  }
  const samples: LatLngTuple[] = [points[0]]
  let distanceSinceSample = 0

  for (let index = 1; index < points.length; index += 1) {
    const start = points[index - 1]
    const end = points[index]
    const segmentLength = haversineDistance(start[0], start[1], end[0], end[1])
    if (segmentLength === 0) {
      continue
    }
    let traversed = 0
    while (
      distanceSinceSample + segmentLength - traversed >= ROUTE_SAMPLE_SPACING_METERS
    ) {
      const step = ROUTE_SAMPLE_SPACING_METERS - distanceSinceSample
      traversed += step
      const fraction = Math.min(1, traversed / segmentLength)
      samples.push([
        start[0] + (end[0] - start[0]) * fraction,
        start[1] + (end[1] - start[1]) * fraction,
      ])
      distanceSinceSample = 0
    }
    distanceSinceSample += segmentLength - traversed
  }

  const last = points[points.length - 1]
  if (haversineDistance(samples[samples.length - 1][0], samples[samples.length - 1][1], last[0], last[1]) > 1) {
    samples.push(last)
  }
  return samples
}

function haversineDistance(
  latitude1: number,
  longitude1: number,
  latitude2: number,
  longitude2: number,
): number {
  const radians = (degrees: number) => (degrees * Math.PI) / 180
  const latitudeDelta = radians(latitude2 - latitude1)
  const longitudeDelta = radians(longitude2 - longitude1)
  const value =
    Math.sin(latitudeDelta / 2) ** 2 +
    Math.cos(radians(latitude1)) *
      Math.cos(radians(latitude2)) *
      Math.sin(longitudeDelta / 2) ** 2
  return 6_371_000 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value))
}

function compareRoutes(left: AnalyzedRoute, right: AnalyzedRoute): number {
  if (left.congestionExposure !== null && right.congestionExposure !== null) {
    return left.congestionExposure - right.congestionExposure ||
      right.trafficCoverage - left.trafficCoverage ||
      left.durationSeconds - right.durationSeconds
  }
  if (left.congestionExposure !== null) {
    return -1
  }
  if (right.congestionExposure !== null) {
    return 1
  }
  return left.durationSeconds - right.durationSeconds
}

function recommendationText(route: AnalyzedRoute, hasTrafficContext: boolean): string {
  if (!hasTrafficContext || route.congestionExposure === null) {
    return 'Fastest provider estimate; traffic information is unavailable for the compared routes.'
  }
  const coverage = Math.round(route.trafficCoverage * 100)
  return `Lowest mean congestion index among available zone samples (${route.congestionExposure.toFixed(2)}). Coverage is ${coverage}%, so use the estimate with caution where route data is missing.`
}

function formatDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) {
    return `${minutes} min`
  }
  const hours = Math.floor(minutes / 60)
  const remainingMinutes = minutes % 60
  return remainingMinutes === 0 ? `${hours} hr` : `${hours} hr ${remainingMinutes} min`
}

function sampleColor(level: string | null): string {
  switch (level?.toUpperCase()) {
    case 'FREE_FLOW':
      return '#4ade80'
    case 'MODERATE':
      return '#facc15'
    case 'HEAVY':
    case 'GRIDLOCK':
      return '#f87171'
    default:
      return '#64748b'
  }
}

export default RoutePlanner
