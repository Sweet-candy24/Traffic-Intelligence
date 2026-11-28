import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { divIcon, latLngBounds, type Map as LeafletMap, type Marker as LeafletMarker } from 'leaflet'
import { MapContainer, Marker, Popup, TileLayer, useMap } from 'react-leaflet'
import 'leaflet/dist/leaflet.css'
import { LocateFixed, Minus, Plus, RefreshCw, Scan } from 'lucide-react'

import { fetchVehicles, type Vehicle } from '../services/trafficApi'
import './TrafficMap.css'

const MUMBAI_CENTER: [number, number] = [19.076, 72.8777]
const REFRESH_INTERVAL_MS = 2_000
const POSITION_ANIMATION_DURATION_MS = REFRESH_INTERVAL_MS
const STOPPED_SPEED_THRESHOLD_KMH = 5

type VehicleCategory = 'car' | 'motorcycle' | 'bus' | 'truck' | 'other'

const VEHICLE_STYLES: Record<VehicleCategory, { color: string; glyph: string; label: string }> = {
  car: { color: '#38bdf8', glyph: 'C', label: 'Cars' },
  motorcycle: { color: '#a78bfa', glyph: 'M', label: 'Motorcycles' },
  bus: { color: '#f59e0b', glyph: 'B', label: 'Buses' },
  truck: { color: '#f97316', glyph: 'T', label: 'Trucks' },
  other: { color: '#94a3b8', glyph: '?', label: 'Other types' },
}

const VEHICLE_CATEGORIES = Object.keys(VEHICLE_STYLES) as VehicleCategory[]

function getVehicleCategory(vehicleType: string): VehicleCategory {
  const type = vehicleType.toLowerCase()
  if (type.includes('motorcycle') || type.includes('motorbike') || type.includes('bike')) {
    return 'motorcycle'
  }
  if (type.includes('bus')) {
    return 'bus'
  }
  if (type.includes('truck') || type.includes('lorry')) {
    return 'truck'
  }
  if (type.includes('car')) {
    return 'car'
  }
  return 'other'
}

function isActive(vehicle: Vehicle): boolean {
  return vehicle.speed_kmh > STOPPED_SPEED_THRESHOLD_KMH
}

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime())
    ? timestamp
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'medium' }).format(date)
}

function VehicleMarker({ vehicle }: { vehicle: Vehicle }) {
  const category = VEHICLE_STYLES[getVehicleCategory(vehicle.vehicle_type)]
  const active = isActive(vehicle)
  const markerRef = useRef<LeafletMarker | null>(null)
  const [initialPosition] = useState<[number, number]>(() => [
    vehicle.latitude,
    vehicle.longitude,
  ])
  const markerIcon = useMemo(
    () =>
      divIcon({
        className: 'traffic-vehicle-icon',
        html: `<span class="traffic-vehicle-marker traffic-vehicle-marker--${active ? 'active' : 'stopped'}" style="--marker-color:${category.color}">${category.glyph}</span>`,
        iconSize: [30, 30],
        iconAnchor: [15, 15],
        popupAnchor: [0, -16],
      }),
    [active, category],
  )

  useEffect(() => {
    const marker = markerRef.current
    if (!marker) {
      return
    }

    const start = marker.getLatLng()
    const latitudeDelta = vehicle.latitude - start.lat
    const longitudeDelta = vehicle.longitude - start.lng
    if (latitudeDelta === 0 && longitudeDelta === 0) {
      return
    }

    const startedAt = performance.now()
    let frameId = 0
    const animate = (timestamp: number) => {
      const progress = Math.min(
        (timestamp - startedAt) / POSITION_ANIMATION_DURATION_MS,
        1,
      )
      const easedProgress = progress * progress * (3 - 2 * progress)
      marker.setLatLng([
        start.lat + latitudeDelta * easedProgress,
        start.lng + longitudeDelta * easedProgress,
      ])
      if (progress < 1) {
        frameId = window.requestAnimationFrame(animate)
      }
    }

    frameId = window.requestAnimationFrame(animate)
    return () => window.cancelAnimationFrame(frameId)
  }, [vehicle.latitude, vehicle.longitude])

  return (
    <Marker ref={markerRef} position={initialPosition} icon={markerIcon}>
      <Popup>
        <div className="traffic-map-popup">
          <strong>{vehicle.vehicle_id}</strong>
          <span>Type: {vehicle.vehicle_type}</span>
          <span>Speed: {vehicle.speed_kmh.toFixed(1)} km/h</span>
          <span>Zone: {vehicle.zone_id}</span>
          <span>Status: {active ? 'Active' : 'Stopped'}</span>
          <span>Latitude: {vehicle.latitude.toFixed(6)}</span>
          <span>Longitude: {vehicle.longitude.toFixed(6)}</span>
          <span>Event: {formatTimestamp(vehicle.event_time)}</span>
          <a
            href={`https://www.openstreetmap.org/?mlat=${vehicle.latitude}&mlon=${vehicle.longitude}#map=16/${vehicle.latitude}/${vehicle.longitude}`}
            target="_blank"
            rel="noreferrer"
          >
            Open in OpenStreetMap
          </a>
        </div>
      </Popup>
    </Marker>
  )
}

function MapInstanceReporter({ onReady }: { onReady: (map: LeafletMap) => void }) {
  const map = useMap()
  useEffect(() => onReady(map), [map, onReady])
  return null
}

function MapSizeObserver() {
  const map = useMap()

  useEffect(() => {
    const container = map.getContainer()
    const resizeObserver = new ResizeObserver(() => {
      map.invalidateSize({ pan: false })
    })
    resizeObserver.observe(container)
    const frameId = window.requestAnimationFrame(() => {
      map.invalidateSize({ pan: false })
    })

    return () => {
      resizeObserver.disconnect()
      window.cancelAnimationFrame(frameId)
    }
  }, [map])

  return null
}

interface TrafficMapProps {
  fullPage?: boolean
}

function TrafficMap({ fullPage = false }: TrafficMapProps) {
  const [vehicles, setVehicles] = useState<Vehicle[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [visibleCategories, setVisibleCategories] = useState<VehicleCategory[]>(VEHICLE_CATEGORIES)
  const [showActive, setShowActive] = useState(true)
  const [showStopped, setShowStopped] = useState(true)
  const [map, setMap] = useState<LeafletMap | null>(null)
  const requestInFlight = useRef(false)

  const refreshVehicles = useCallback(async (showRefreshState = true) => {
    if (requestInFlight.current) {
      return
    }

    requestInFlight.current = true
    if (showRefreshState) {
      setRefreshing(true)
    }
    try {
      const latestVehicles = await fetchVehicles()
      setVehicles(latestVehicles)
      setError(null)
    } catch (requestError) {
      setError(
        requestError instanceof Error
          ? requestError.message
          : 'Unable to load vehicle positions.',
      )
    } finally {
      requestInFlight.current = false
      setLoading(false)
      if (showRefreshState) {
        setRefreshing(false)
      }
    }
  }, [])

  useEffect(() => {
    const initialRequestId = window.setTimeout(
      () => void refreshVehicles(false),
      0,
    )
    const intervalId = window.setInterval(
      () => void refreshVehicles(false),
      REFRESH_INTERVAL_MS,
    )

    return () => {
      window.clearTimeout(initialRequestId)
      window.clearInterval(intervalId)
    }
  }, [refreshVehicles])

  const visibleVehicles = useMemo(
    () =>
      (vehicles ?? []).filter((vehicle) => {
        const categoryVisible = visibleCategories.includes(getVehicleCategory(vehicle.vehicle_type))
        const statusVisible = isActive(vehicle) ? showActive : showStopped
        return categoryVisible && statusVisible
      }),
    [showActive, showStopped, vehicles, visibleCategories],
  )

  const toggleCategory = (category: VehicleCategory) => {
    setVisibleCategories((current) =>
      current.includes(category)
        ? current.filter((entry) => entry !== category)
        : [...current, category],
    )
  }

  const fitVehicles = () => {
    if (!map || visibleVehicles.length === 0) {
      return
    }
    map.fitBounds(
      latLngBounds(visibleVehicles.map((vehicle) => [vehicle.latitude, vehicle.longitude])),
      { padding: [40, 40], maxZoom: 15 },
    )
  }

  return (
    <div className={`traffic-map${fullPage ? ' traffic-map--full' : ''}`}>
      <MapContainer
        center={MUMBAI_CENTER}
        zoom={11}
        scrollWheelZoom
        zoomControl={!fullPage}
        className="traffic-map__leaflet"
      >
        <MapInstanceReporter onReady={setMap} />
        <MapSizeObserver />
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {visibleVehicles.map((vehicle) => (
          <VehicleMarker key={vehicle.vehicle_id} vehicle={vehicle} />
        ))}
      </MapContainer>

      {fullPage && (
        <div className="traffic-map__tools" aria-label="Map controls">
          <div className="traffic-map__tool-row">
            <button type="button" onClick={() => map?.zoomIn()} aria-label="Zoom in">
              <Plus size={16} />
            </button>
            <button type="button" onClick={() => map?.zoomOut()} aria-label="Zoom out">
              <Minus size={16} />
            </button>
            <span className="traffic-map__tool-divider" />
            <button
              type="button"
              onClick={() => map?.setView(MUMBAI_CENTER, 11)}
              aria-label="Recenter map on Mumbai"
              title="Recenter on Mumbai"
            >
              <LocateFixed size={16} />
            </button>
            <button
              type="button"
              onClick={fitVehicles}
              disabled={visibleVehicles.length === 0}
              aria-label="Fit map to visible vehicles"
              title="Fit visible vehicles"
            >
              <Scan size={16} />
            </button>
            <button
              type="button"
              onClick={() => void refreshVehicles()}
              disabled={refreshing}
              aria-label="Refresh vehicle positions"
              title="Refresh positions"
            >
              <RefreshCw size={16} className={refreshing ? 'traffic-map__refreshing' : ''} />
            </button>
          </div>
          <div className="traffic-map__filters">
            <span className="traffic-map__filter-heading">VEHICLE TYPES</span>
            {VEHICLE_CATEGORIES.map((category) => (
              <button
                type="button"
                key={category}
                className={`traffic-map__filter${visibleCategories.includes(category) ? ' is-selected' : ''}`}
                aria-pressed={visibleCategories.includes(category)}
                onClick={() => toggleCategory(category)}
              >
                <span
                  className="traffic-map__filter-dot"
                  style={{ backgroundColor: VEHICLE_STYLES[category].color }}
                />
                {VEHICLE_STYLES[category].label}
              </button>
            ))}
            <span className="traffic-map__filter-heading">STATUS</span>
            <button
              type="button"
              className={`traffic-map__filter${showActive ? ' is-selected' : ''}`}
              aria-pressed={showActive}
              onClick={() => setShowActive((visible) => !visible)}
            >
              <span className="traffic-map__status-dot traffic-map__status-dot--active" />
              Active
            </button>
            <button
              type="button"
              className={`traffic-map__filter${showStopped ? ' is-selected' : ''}`}
              aria-pressed={showStopped}
              onClick={() => setShowStopped((visible) => !visible)}
            >
              <span className="traffic-map__status-dot traffic-map__status-dot--stopped" />
              Stopped
            </button>
          </div>
        </div>
      )}

      {loading && vehicles === null && error === null && (
        <div className="traffic-map__notice" role="status">
          Loading vehicle positions...
        </div>
      )}
      {error && (
        <div className="traffic-map__notice traffic-map__notice--error" role="alert">
          <span>{error}</span>
          {vehicles && vehicles.length > 0 && (
            <span> Showing the most recently loaded positions.</span>
          )}
          <button type="button" onClick={() => void refreshVehicles()} disabled={refreshing}>
            Retry
          </button>
        </div>
      )}
      {!loading && !error && vehicles?.length === 0 && (
        <div className="traffic-map__notice" role="status">
          No vehicle positions are currently available.
        </div>
      )}
      {!loading && !error && vehicles && vehicles.length > 0 && visibleVehicles.length === 0 && (
        <div className="traffic-map__empty-filter" role="status">
          No vehicles match the selected map filters.
        </div>
      )}
    </div>
  )
}

export default TrafficMap
