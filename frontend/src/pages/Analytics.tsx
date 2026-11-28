import { useEffect, useMemo, useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'

import {
  fetchVehicles,
  type TrafficSummary,
  type Vehicle,
  type ZoneMetrics,
} from '../services/trafficApi'
import './Analytics.css'

interface AnalyticsProps {
  summary: TrafficSummary | null
  zones: ZoneMetrics[] | null
  loading: boolean
  error: string | null
}

const VEHICLE_REFRESH_INTERVAL_MS = 15_000
const CHART_COLORS = ['#38bdf8', '#a78bfa', '#f59e0b', '#4ade80', '#fb7185', '#2dd4bf']
const numberFormatter = new Intl.NumberFormat()

function congestionClass(level: string): string {
  return level.toLowerCase().replaceAll('_', '-')
}

function Analytics({ summary, zones, loading, error }: AnalyticsProps) {
  const [vehicles, setVehicles] = useState<Vehicle[] | null>(null)
  const [vehiclesError, setVehiclesError] = useState<string | null>(null)

  useEffect(() => {
    let active = true

    const refreshVehicles = async () => {
      try {
        const latestVehicles = await fetchVehicles()
        if (active) {
          setVehicles(latestVehicles)
          setVehiclesError(null)
        }
      } catch (requestError) {
        if (active) {
          setVehiclesError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load vehicle data.',
          )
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
  }, [])

  const vehicleDistribution = useMemo(() => {
    const counts = new Map<string, number>()
    for (const vehicle of vehicles ?? []) {
      const type = vehicle.vehicle_type.trim() || 'Unknown'
      counts.set(type, (counts.get(type) ?? 0) + 1)
    }
    return Array.from(counts, ([name, value]) => ({ name, value }))
  }, [vehicles])

  const zoneChartData = useMemo(
    () =>
      (zones ?? []).map((zone) => ({
        zone: zone.zone_id,
        vehicle_count: zone.vehicle_count,
      })),
    [zones],
  )

  const activityDistribution = summary
    ? [
        { name: 'Active', value: summary.active_vehicles, color: '#38bdf8' },
        { name: 'Stopped', value: summary.stopped_vehicles, color: '#f59e0b' },
      ].filter((entry) => entry.value > 0)
    : []

  const isLoadingVehicles = vehicles === null && vehiclesError === null

  return (
    <div className="analytics-page">
      <section className="analytics-intro">
        <div>
          <h2>Traffic analytics</h2>
          <p>Current network conditions from the live traffic snapshot.</p>
        </div>
        <span className="analytics-snapshot-label">
          Live Snapshot Analytics — not historical data
        </span>
      </section>

      {error && (
        <p className="analytics-error" role="alert">
          {error}
        </p>
      )}

      <section className="analytics-kpi-grid" aria-label="Traffic KPI summary">
        <article className="analytics-kpi">
          <p>Total vehicles</p>
          <strong>{summary ? numberFormatter.format(summary.total_vehicles) : '--'}</strong>
          <span>Current network snapshot</span>
        </article>
        <article className="analytics-kpi">
          <p>Active vehicles</p>
          <strong>{summary ? numberFormatter.format(summary.active_vehicles) : '--'}</strong>
          <span>Currently moving</span>
        </article>
        <article className="analytics-kpi">
          <p>Stopped vehicles</p>
          <strong>{summary ? numberFormatter.format(summary.stopped_vehicles) : '--'}</strong>
          <span>At or below stopped-speed threshold</span>
        </article>
        <article className="analytics-kpi">
          <p>Average speed</p>
          <strong>
            {summary ? `${summary.average_speed_kmh.toFixed(1)} km/h` : '--'}
          </strong>
          <span>Current network average</span>
        </article>
      </section>

      {loading && summary === null && (
        <div className="analytics-state" role="status">
          Loading live traffic metrics...
        </div>
      )}

      <section className="analytics-chart-grid">
        <article className="analytics-panel">
          <div className="analytics-panel-heading">
            <div>
              <h3>Vehicle distribution</h3>
              <p>Current vehicles grouped by type</p>
            </div>
            {vehicles !== null && (
              <span className="analytics-panel-total">
                {numberFormatter.format(vehicles.length)} vehicles
              </span>
            )}
          </div>
          {vehiclesError && (
            <p className="analytics-inline-error" role="alert">
              {vehiclesError}
              {vehicles && vehicles.length > 0 && ' Showing the latest loaded snapshot.'}
            </p>
          )}
          {isLoadingVehicles ? (
            <div className="analytics-state" role="status">Loading vehicle data...</div>
          ) : vehicleDistribution.length > 0 ? (
            <div className="analytics-chart analytics-chart--donut">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={vehicleDistribution}
                    dataKey="value"
                    nameKey="name"
                    innerRadius="57%"
                    outerRadius="78%"
                    paddingAngle={3}
                    stroke="none"
                  >
                    {vehicleDistribution.map((entry, index) => (
                      <Cell
                        key={entry.name}
                        fill={CHART_COLORS[index % CHART_COLORS.length]}
                      />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{
                      background: '#0c1625',
                      border: '1px solid #334155',
                      borderRadius: 8,
                      color: '#e2e8f0',
                    }}
                  />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="analytics-state">
              {vehiclesError ? 'Vehicle data is unavailable.' : 'No vehicle data available.'}
            </div>
          )}
        </article>

        <article className="analytics-panel">
          <div className="analytics-panel-heading">
            <div>
              <h3>Active vs stopped</h3>
              <p>Current vehicle movement status</p>
            </div>
          </div>
          {summary && activityDistribution.length > 0 ? (
            <div className="analytics-chart analytics-chart--donut">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={activityDistribution}
                    dataKey="value"
                    nameKey="name"
                    innerRadius="57%"
                    outerRadius="78%"
                    paddingAngle={3}
                    stroke="none"
                  >
                    {activityDistribution.map((entry) => (
                      <Cell key={entry.name} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{
                      background: '#0c1625',
                      border: '1px solid #334155',
                      borderRadius: 8,
                      color: '#e2e8f0',
                    }}
                  />
                  <Legend />
                </PieChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="analytics-state">
              {loading && summary === null
                ? 'Loading activity metrics...'
                : 'No active or stopped vehicles in the current snapshot.'}
            </div>
          )}
        </article>

        <article className="analytics-panel analytics-panel--wide">
          <div className="analytics-panel-heading">
            <div>
              <h3>Zone-wise vehicle comparison</h3>
              <p>Current vehicle count by zone</p>
            </div>
          </div>
          {zones === null && loading ? (
            <div className="analytics-state" role="status">Loading zone metrics...</div>
          ) : zoneChartData.length > 0 ? (
            <div className="analytics-chart analytics-chart--bar">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={zoneChartData}
                  margin={{ top: 8, right: 12, left: 0, bottom: 8 }}
                >
                  <CartesianGrid stroke="#233247" strokeDasharray="3 3" vertical={false} />
                  <XAxis
                    dataKey="zone"
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                    axisLine={{ stroke: '#334155' }}
                    tickLine={false}
                  />
                  <YAxis
                    allowDecimals={false}
                    tick={{ fill: '#94a3b8', fontSize: 11 }}
                    axisLine={false}
                    tickLine={false}
                    width={38}
                  />
                  <Tooltip
                    contentStyle={{
                      background: '#0c1625',
                      border: '1px solid #334155',
                      borderRadius: 8,
                      color: '#e2e8f0',
                    }}
                    cursor={{ fill: '#1e293b80' }}
                  />
                  <Bar
                    dataKey="vehicle_count"
                    name="Vehicles"
                    fill="#38bdf8"
                    radius={[5, 5, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="analytics-state">
              {error ? 'Zone metrics are unavailable.' : 'No zone metrics available.'}
            </div>
          )}
        </article>

        <article className="analytics-panel analytics-panel--wide">
          <div className="analytics-panel-heading">
            <div>
              <h3>Congestion analysis</h3>
              <p>Live zone congestion index and classification</p>
            </div>
          </div>
          {zones === null && loading ? (
            <div className="analytics-state" role="status">Loading congestion metrics...</div>
          ) : zones && zones.length > 0 ? (
            <div className="congestion-list">
              {zones.map((zone) => (
                <article className="congestion-row" key={zone.zone_id}>
                  <div className="congestion-row-heading">
                    <strong>{zone.zone_id}</strong>
                    <span
                      className={`analytics-congestion-badge analytics-congestion-badge--${congestionClass(zone.congestion_level)}`}
                    >
                      {zone.congestion_level.replaceAll('_', ' ')}
                    </span>
                  </div>
                  <div
                    className="congestion-meter"
                    role="meter"
                    aria-label={`${zone.zone_id} congestion index`}
                    aria-valuemin={0}
                    aria-valuemax={1}
                    aria-valuenow={Math.min(1, Math.max(0, zone.congestion_index))}
                  >
                    <span
                      className={`congestion-meter-fill congestion-meter-fill--${congestionClass(zone.congestion_level)}`}
                      style={{
                        width: `${Math.min(100, Math.max(0, zone.congestion_index * 100))}%`,
                      }}
                    />
                  </div>
                  <span className="congestion-index">
                    Index {zone.congestion_index.toFixed(3)}
                  </span>
                </article>
              ))}
            </div>
          ) : (
            <div className="analytics-state">
              {error ? 'Congestion data is unavailable.' : 'No zone congestion data available.'}
            </div>
          )}
        </article>
      </section>
    </div>
  )
}

export default Analytics
