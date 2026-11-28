import { Activity, CarFront, Gauge, Radio, TrafficCone } from 'lucide-react'

import TrafficMap from '../components/TrafficMap'
import type { TrafficSummary, ZoneMetrics } from '../services/trafficApi'
import './LiveTrafficMap.css'

type ConnectionState = 'connected' | 'connecting' | 'disconnected'

interface LiveTrafficMapProps {
  summary: TrafficSummary | null
  zones: ZoneMetrics[] | null
  loading: boolean
  error: string | null
  connection: ConnectionState
}

const numberFormatter = new Intl.NumberFormat()

function congestionClass(level: string): string {
  return level.toLowerCase().replaceAll('_', '-')
}

function LiveTrafficMap({ summary, zones, loading, error, connection }: LiveTrafficMapProps) {
  const statistics = [
    {
      label: 'Total vehicles',
      value: summary ? numberFormatter.format(summary.total_vehicles) : '--',
      icon: CarFront,
      className: 'total',
    },
    {
      label: 'Active',
      value: summary ? numberFormatter.format(summary.active_vehicles) : '--',
      icon: Activity,
      className: 'active',
    },
    {
      label: 'Stopped',
      value: summary ? numberFormatter.format(summary.stopped_vehicles) : '--',
      icon: Radio,
      className: 'stopped',
    },
    {
      label: 'Average speed',
      value: summary ? `${summary.average_speed_kmh.toFixed(1)} km/h` : '--',
      icon: Gauge,
      className: 'speed',
    },
    {
      label: 'Congestion',
      value: summary?.congestion_level ?? '--',
      icon: TrafficCone,
      className: 'congestion',
    },
  ]

  return (
    <div className="live-map-page">
      <section className="live-map-heading">
        <div>
          <h2>Live traffic map</h2>
          <p>Vehicle positions and network conditions from the live traffic feed.</p>
        </div>
        <div className={`live-map-connection live-map-connection--${connection}`}>
          <span />
          {connection === 'connected'
            ? 'Live metrics connected'
            : connection === 'connecting'
              ? 'Connecting to live metrics'
              : 'Live metrics disconnected'}
        </div>
      </section>

      <section className="live-map-stats" aria-label="Live traffic statistics">
        {statistics.map(({ label, value, icon: Icon, className }) => (
          <article className="live-map-stat" key={label}>
            <span className={`live-map-stat-icon live-map-stat-icon--${className}`}>
              <Icon size={16} />
            </span>
            <div>
              <span>{label}</span>
              <strong>{value}</strong>
            </div>
          </article>
        ))}
      </section>

      {error && (
        <p className="live-map-metrics-error" role="alert">
          {error}
          {summary && ' Displaying the latest available metrics.'}
        </p>
      )}
      {loading && summary === null && (
        <p className="live-map-loading" role="status">Loading live traffic metrics...</p>
      )}

      <section className="live-map-content" aria-label="Live vehicle map and zone congestion">
        <div className="live-map-map-panel">
          <div className="live-map-map-heading">
            <div>
              <strong>Vehicle positions</strong>
              <span>Refreshes automatically every 7 seconds</span>
            </div>
            <span className="live-map-map-location">Mumbai, India</span>
          </div>
          <TrafficMap fullPage />
        </div>

        <aside className="live-map-zones">
          <div className="live-map-zones-heading">
            <div>
              <h3>Zone congestion</h3>
              <p>Live backend metrics</p>
            </div>
            <TrafficCone size={17} />
          </div>

          {zones === null || zones.length === 0 ? (
            <div className="live-map-zone-empty">
              {loading ? 'Loading zone metrics...' : error ? 'Zone metrics are unavailable.' : 'No zone metrics available.'}
            </div>
          ) : (
            <div className="live-map-zone-list">
              {zones.map((zone) => (
                <article className="live-map-zone" key={zone.zone_id}>
                  <div className="live-map-zone-title">
                    <strong>{zone.zone_id}</strong>
                    <span className={`live-map-congestion-badge live-map-congestion-badge--${congestionClass(zone.congestion_level)}`}>
                      {zone.congestion_level.replaceAll('_', ' ')}
                    </span>
                  </div>
                  <div className="live-map-zone-meter">
                    <span
                      className={`live-map-zone-meter-fill live-map-zone-meter-fill--${congestionClass(zone.congestion_level)}`}
                      style={{
                        width: `${Math.min(100, Math.max(0, zone.congestion_index * 100))}%`,
                      }}
                    />
                  </div>
                  <div className="live-map-zone-detail">
                    <span>{numberFormatter.format(zone.vehicle_count)} vehicles</span>
                    <span>{zone.average_speed_kmh.toFixed(1)} km/h</span>
                  </div>
                  <span className="live-map-zone-index">Congestion index {zone.congestion_index.toFixed(3)}</span>
                </article>
              ))}
            </div>
          )}
          <p className="live-map-zone-note">
            Zone boundaries are not provided by the traffic API.
          </p>
        </aside>
      </section>
    </div>
  )
}

export default LiveTrafficMap
