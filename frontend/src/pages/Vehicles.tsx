import { useEffect, useMemo, useState } from 'react'
import { Activity, CarFront, ExternalLink, RotateCw, Search, X } from 'lucide-react'

import { fetchVehicles, type Vehicle } from '../services/trafficApi'
import './Vehicles.css'

const VEHICLE_REFRESH_INTERVAL_MS = 15_000
const STOPPED_SPEED_THRESHOLD_KMH = 5
const numberFormatter = new Intl.NumberFormat()
const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'medium',
})

type StatusFilter = 'all' | 'active' | 'stopped'

function isActive(vehicle: Vehicle): boolean {
  return vehicle.speed_kmh > STOPPED_SPEED_THRESHOLD_KMH
}

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : dateTimeFormatter.format(date)
}

function Vehicles() {
  const [vehicles, setVehicles] = useState<Vehicle[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [typeFilter, setTypeFilter] = useState('all')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [selectedVehicle, setSelectedVehicle] = useState<Vehicle | null>(null)
  const [retryCount, setRetryCount] = useState(0)

  useEffect(() => {
    let active = true

    const refreshVehicles = async () => {
      try {
        const latestVehicles = await fetchVehicles()
        if (active) {
          setVehicles(latestVehicles)
          setError(null)
        }
      } catch (requestError) {
        if (active) {
          setError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load vehicle data.',
          )
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    void refreshVehicles()
    const intervalId = window.setInterval(
      () => void refreshVehicles(),
      VEHICLE_REFRESH_INTERVAL_MS,
    )

    return () => {
      active = false
      window.clearInterval(intervalId)
    }
  }, [retryCount])

  useEffect(() => {
    if (!selectedVehicle) {
      return
    }

    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setSelectedVehicle(null)
      }
    }

    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [selectedVehicle])

  const vehicleTypes = useMemo(
    () =>
      Array.from(new Set((vehicles ?? []).map((vehicle) => vehicle.vehicle_type)))
        .sort((left, right) => left.localeCompare(right)),
    [vehicles],
  )

  const filteredVehicles = useMemo(() => {
    const normalizedSearch = search.trim().toLocaleLowerCase()

    return (vehicles ?? []).filter((vehicle) => {
      const matchesSearch = vehicle.vehicle_id.toLocaleLowerCase().includes(normalizedSearch)
      const matchesType = typeFilter === 'all' || vehicle.vehicle_type === typeFilter
      const matchesStatus =
        statusFilter === 'all' ||
        (statusFilter === 'active' ? isActive(vehicle) : !isActive(vehicle))

      return matchesSearch && matchesType && matchesStatus
    })
  }, [search, statusFilter, typeFilter, vehicles])

  const activeCount = (vehicles ?? []).filter(isActive).length
  const stoppedCount = (vehicles?.length ?? 0) - activeCount
  const hasFilters = search !== '' || typeFilter !== 'all' || statusFilter !== 'all'

  const clearFilters = () => {
    setSearch('')
    setTypeFilter('all')
    setStatusFilter('all')
  }

  return (
    <div className="vehicles-page">
      <section className="vehicles-intro">
        <div>
          <h2>Vehicle registry</h2>
          <p>Monitor registered vehicles and their latest reported positions.</p>
        </div>
        <span className="vehicles-live-label">
          <span className="vehicles-live-dot" />
          Refreshes every 15 seconds
        </span>
      </section>

      <section className="vehicles-summary" aria-label="Vehicle summary">
        <article className="vehicles-summary-card">
          <span className="vehicles-summary-icon vehicles-summary-icon--total">
            <CarFront size={19} />
          </span>
          <div>
            <p>Total vehicles</p>
            <strong>{vehicles === null ? '--' : numberFormatter.format(vehicles.length)}</strong>
          </div>
        </article>
        <article className="vehicles-summary-card">
          <span className="vehicles-summary-icon vehicles-summary-icon--active">
            <Activity size={19} />
          </span>
          <div>
            <p>Active vehicles</p>
            <strong>{vehicles === null ? '--' : numberFormatter.format(activeCount)}</strong>
          </div>
        </article>
        <article className="vehicles-summary-card">
          <span className="vehicles-summary-icon vehicles-summary-icon--stopped">
            <CarFront size={19} />
          </span>
          <div>
            <p>Stopped vehicles</p>
            <strong>{vehicles === null ? '--' : numberFormatter.format(stoppedCount)}</strong>
          </div>
        </article>
      </section>

      {error && (
        <div className="vehicles-error" role="alert">
          <span>
            {error}
            {vehicles !== null && ' Showing the latest successfully loaded records.'}
          </span>
          {vehicles === null && (
            <button
              type="button"
              className="vehicles-retry"
              onClick={() => {
                setError(null)
                setLoading(true)
                setRetryCount((count) => count + 1)
              }}
            >
              <RotateCw size={15} />
              Retry
            </button>
          )}
        </div>
      )}

      <section className="vehicles-registry" aria-label="Vehicle registry">
        <div className="vehicles-registry-heading">
          <div>
            <h3>Vehicles</h3>
            <p>
              {vehicles === null
                ? 'Current records from the traffic backend'
                : `${numberFormatter.format(filteredVehicles.length)} matching ${
                    filteredVehicles.length === 1 ? 'vehicle' : 'vehicles'
                  }`}
            </p>
          </div>
          <button
            type="button"
            className="vehicles-clear-button"
            onClick={clearFilters}
            disabled={!hasFilters}
          >
            Clear filters
          </button>
        </div>

        <div className="vehicles-filters">
          <label className="vehicles-search">
            <Search size={16} aria-hidden="true" />
            <span className="visually-hidden">Search by vehicle ID</span>
            <input
              type="search"
              placeholder="Search vehicle ID"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>
          <label className="vehicles-select-label">
            <span className="visually-hidden">Filter by vehicle type</span>
            <select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
              <option value="all">All vehicle types</option>
              {vehicleTypes.map((type) => (
                <option key={type} value={type}>
                  {type}
                </option>
              ))}
            </select>
          </label>
          <label className="vehicles-select-label">
            <span className="visually-hidden">Filter by status</span>
            <select
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as StatusFilter)}
            >
              <option value="all">All statuses</option>
              <option value="active">Active</option>
              <option value="stopped">Stopped</option>
            </select>
          </label>
        </div>

        {loading && vehicles === null ? (
          <div className="vehicles-state" role="status">Loading vehicle records...</div>
        ) : vehicles === null ? (
          <div className="vehicles-state vehicles-state--error">
            Vehicle records are unavailable. Retry the request to try again.
          </div>
        ) : vehicles.length === 0 ? (
          <div className="vehicles-state">No vehicle records are currently available.</div>
        ) : filteredVehicles.length === 0 ? (
          <div className="vehicles-state">No vehicles match the selected search and filters.</div>
        ) : (
          <div className="vehicles-table-wrap">
            <table className="vehicles-table">
              <thead>
                <tr>
                  <th scope="col">Vehicle ID</th>
                  <th scope="col">Vehicle type</th>
                  <th scope="col">Speed (km/h)</th>
                  <th scope="col">Zone</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last event time</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredVehicles.map((vehicle) => {
                  const active = isActive(vehicle)
                  return (
                    <tr
                      key={vehicle.vehicle_id}
                      onClick={() => setSelectedVehicle(vehicle)}
                      className="vehicles-table-row"
                    >
                      <td>
                        <button
                          type="button"
                          className="vehicles-id-button"
                          onClick={(event) => {
                            event.stopPropagation()
                            setSelectedVehicle(vehicle)
                          }}
                        >
                          {vehicle.vehicle_id}
                        </button>
                      </td>
                      <td className="vehicles-type">{vehicle.vehicle_type}</td>
                      <td>{vehicle.speed_kmh.toFixed(1)}</td>
                      <td className="vehicles-zone">{vehicle.zone_id}</td>
                      <td>
                        <span className={`vehicles-status vehicles-status--${active ? 'active' : 'stopped'}`}>
                          <span />
                          {active ? 'Active' : 'Stopped'}
                        </span>
                      </td>
                      <td className="vehicles-timestamp">{formatTimestamp(vehicle.event_time)}</td>
                      <td>
                        <button
                          type="button"
                          className="vehicles-view-button"
                          aria-label={`View details for ${vehicle.vehicle_id}`}
                          onClick={(event) => {
                            event.stopPropagation()
                            setSelectedVehicle(vehicle)
                          }}
                        >
                          View
                        </button>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selectedVehicle && (
        <div
          className="vehicle-drawer-backdrop"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              setSelectedVehicle(null)
            }
          }}
        >
          <section
            className="vehicle-drawer"
            role="dialog"
            aria-modal="true"
            aria-labelledby="vehicle-drawer-title"
          >
            <div className="vehicle-drawer-heading">
              <div>
                <p>VEHICLE DETAILS</p>
                <h2 id="vehicle-drawer-title">{selectedVehicle.vehicle_id}</h2>
              </div>
              <button
                type="button"
                className="vehicle-drawer-close"
                aria-label="Close vehicle details"
                onClick={() => setSelectedVehicle(null)}
              >
                <X size={19} />
              </button>
            </div>
            <dl className="vehicle-detail-list">
              <div><dt>Vehicle type</dt><dd>{selectedVehicle.vehicle_type}</dd></div>
              <div><dt>Speed</dt><dd>{selectedVehicle.speed_kmh.toFixed(1)} km/h</dd></div>
              <div><dt>GPS latitude</dt><dd>{selectedVehicle.latitude.toFixed(6)}</dd></div>
              <div><dt>GPS longitude</dt><dd>{selectedVehicle.longitude.toFixed(6)}</dd></div>
              <div><dt>Zone ID</dt><dd>{selectedVehicle.zone_id}</dd></div>
              <div><dt>Event timestamp</dt><dd>{formatTimestamp(selectedVehicle.event_time)}</dd></div>
              <div><dt>Received timestamp</dt><dd>{formatTimestamp(selectedVehicle.received_at)}</dd></div>
            </dl>
            <a
              className="vehicle-map-link"
              href={`https://www.openstreetmap.org/?mlat=${selectedVehicle.latitude}&mlon=${selectedVehicle.longitude}#map=16/${selectedVehicle.latitude}/${selectedVehicle.longitude}`}
              target="_blank"
              rel="noreferrer"
            >
              Open coordinates in OpenStreetMap
              <ExternalLink size={16} />
            </a>
          </section>
        </div>
      )}
    </div>
  )
}

export default Vehicles
