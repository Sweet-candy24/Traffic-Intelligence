
import {
  Activity,
  LayoutDashboard,
  Map as MapIcon,
  BarChart3,
  CarFront,
  Settings,
  Bell,
  Search,
  Wifi,
  ChevronDown,
  TrendingUp,
  Route,
} from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  fetchTrafficAlerts,
  fetchTrafficPredictions,
  fetchTrafficSummary,
  fetchZoneMetrics,
  isTrafficAlertEvent,
  isTrafficMetricsEvent,
  isTrafficPredictionEvent,
  METRICS_WEBSOCKET_URL,
  type TrafficAlert,
  type TrafficPredictionEvent,
  type TrafficSummary,
  type ZoneMetrics,
} from './services/trafficApi'
import TrafficMap from './components/TrafficMap'
import Analytics from './pages/Analytics'
import Alerts from './pages/Alerts'
import LiveTrafficMap from './pages/LiveTrafficMap'
import Predictions from './pages/Predictions'
import RoutePlanner from './pages/RoutePlanner'
import Vehicles from './pages/Vehicles'
import './App.css'

type ConnectionState = 'connected' | 'connecting' | 'disconnected'
type DashboardPage = 'overview' | 'live-map' | 'route-planner' | 'analytics' | 'vehicles' | 'alerts' | 'predictions'

const RECONNECT_DELAY_MS = 3000
const numberFormatter = new Intl.NumberFormat()

function mergeAlerts(
  current: TrafficAlert[] | null,
  incoming: TrafficAlert[],
): TrafficAlert[] {
  const alertMap = new Map((current ?? []).map((alert) => [alert.alert_id, alert]))
  for (const alert of incoming) {
    const existing = alertMap.get(alert.alert_id)
    alertMap.set(
      alert.alert_id,
      existing?.status === 'RESOLVED' && alert.status === 'ACTIVE' ? existing : alert,
    )
  }
  return [...alertMap.values()].sort(
    (left, right) => new Date(right.created_at).getTime() - new Date(left.created_at).getTime(),
  )
}

function App() {
  const [summary, setSummary] = useState<TrafficSummary | null>(null)
  const [zones, setZones] = useState<ZoneMetrics[] | null>(null)
  const [connection, setConnection] = useState<ConnectionState>('connecting')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [alerts, setAlerts] = useState<TrafficAlert[] | null>(null)
  const [alertsLoading, setAlertsLoading] = useState(true)
  const [alertsError, setAlertsError] = useState<string | null>(null)
  const [predictions, setPredictions] = useState<TrafficPredictionEvent | null>(null)
  const [predictionsLoading, setPredictionsLoading] = useState(true)
  const [predictionsError, setPredictionsError] = useState<string | null>(null)
  const [page, setPage] = useState<DashboardPage>('overview')
  const hasReceivedLiveMetrics = useRef(false)

  const refreshAlerts = useCallback(async () => {
    setAlertsLoading(true)
    try {
      const latestAlerts = await fetchTrafficAlerts()
      setAlerts((current) => mergeAlerts(current, latestAlerts))
      setAlertsError(null)
    } catch (requestError) {
      setAlertsError(
        requestError instanceof Error
          ? requestError.message
          : 'Unable to load traffic alerts.',
      )
    } finally {
      setAlertsLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    fetchTrafficPredictions()
      .then((latestPredictions) => {
        if (active) {
          setPredictions(latestPredictions)
          setPredictionsError(null)
        }
      })
      .catch((requestError: unknown) => {
        if (active) {
          setPredictionsError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load congestion predictions.',
          )
        }
      })
      .finally(() => {
        if (active) {
          setPredictionsLoading(false)
        }
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true
    fetchTrafficAlerts()
      .then((latestAlerts) => {
        if (active) {
          setAlerts((current) => mergeAlerts(current, latestAlerts))
          setAlertsError(null)
        }
      })
      .catch((requestError: unknown) => {
        if (active) {
          setAlertsError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load traffic alerts.',
          )
        }
      })
      .finally(() => {
        if (active) {
          setAlertsLoading(false)
        }
      })

    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    let active = true
    let socket: WebSocket | null = null
    let reconnectTimer: number | undefined
    let hasConnected = false

    const loadInitialMetrics = async () => {
      try {
        const [initialSummary, initialZones] = await Promise.all([
          fetchTrafficSummary(),
          fetchZoneMetrics(),
        ])

        if (active && !hasReceivedLiveMetrics.current) {
          setSummary(initialSummary)
          setZones(initialZones)
          setError(null)
        }
      } catch (requestError) {
        if (active && !hasReceivedLiveMetrics.current) {
          setError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load traffic metrics.',
          )
        }
      } finally {
        if (active) {
          setLoading(false)
        }
      }
    }

    const connect = () => {
      if (!active) {
        return
      }

      setConnection('connecting')
      socket = new WebSocket(METRICS_WEBSOCKET_URL)

      socket.onopen = () => {
        if (active) {
          setConnection('connected')
          if (hasConnected) {
            void refreshAlerts()
          }
          hasConnected = true
          setError((currentError) =>
            currentError === 'WebSocket connection failed; retrying...'
              ? null
              : currentError,
          )
        }
      }

      socket.onmessage = (message) => {
        if (!active) {
          return
        }

        try {
          const event: unknown = JSON.parse(message.data)
          if (isTrafficAlertEvent(event)) {
            setAlerts((current) => mergeAlerts(current, [event.alert]))
            setAlertsError(null)
            return
          }
          if (isTrafficPredictionEvent(event)) {
            setPredictions(event)
            setPredictionsLoading(false)
            setPredictionsError(null)
            return
          }
          if (!isTrafficMetricsEvent(event)) {
            throw new Error('Received an invalid traffic metrics event.')
          }

          hasReceivedLiveMetrics.current = true
          setSummary(event.summary)
          setZones(event.zones)
          setLoading(false)
          setError(null)
        } catch (messageError) {
          setError(
            messageError instanceof Error
              ? messageError.message
              : 'Unable to read live traffic metrics.',
          )
        }
      }

      socket.onerror = () => {
        if (active) {
          setError('WebSocket connection failed; retrying...')
        }
        socket?.close()
      }

      socket.onclose = () => {
        if (!active) {
          return
        }

        setConnection('disconnected')
        reconnectTimer = window.setTimeout(connect, RECONNECT_DELAY_MS)
      }
    }

    void loadInitialMetrics()
    connect()

    return () => {
      active = false
      if (reconnectTimer !== undefined) {
        window.clearTimeout(reconnectTimer)
      }
      socket?.close()
    }
  }, [refreshAlerts])

  const connectionLabel = {
    connected: 'Connected',
    connecting: 'Connecting',
    disconnected: 'Disconnected',
  }[connection]
  const activeAlertCount = (alerts ?? []).filter((alert) => alert.status === 'ACTIVE').length
  const metricValue = (value: number | undefined, fractionDigits = 0) =>
    value === undefined ? '--' : value.toFixed(fractionDigits)

  return (
    <div className="dashboard">

      {/* SIDEBAR */}
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">
            <Activity size={23} />
          </div>
          <div>
            <h2>Traffic<span>IQ</span></h2>
            <p>INTELLIGENCE SYSTEM</p>
          </div>
        </div>

        <div className="nav-section">
          <p className="nav-label">WORKSPACE</p>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'overview' ? ' active' : ''}`}
            aria-current={page === 'overview' ? 'page' : undefined}
            onClick={() => setPage('overview')}
          >
            <LayoutDashboard size={19} />
            Overview
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'live-map' ? ' active' : ''}`}
            aria-current={page === 'live-map' ? 'page' : undefined}
            onClick={() => setPage('live-map')}
          >
            <MapIcon size={19} />
            Live Traffic Map
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'route-planner' ? ' active' : ''}`}
            aria-current={page === 'route-planner' ? 'page' : undefined}
            onClick={() => setPage('route-planner')}
          >
            <Route size={19} />
            Route Planner
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'analytics' ? ' active' : ''}`}
            aria-current={page === 'analytics' ? 'page' : undefined}
            onClick={() => setPage('analytics')}
          >
            <BarChart3 size={19} />
            Analytics
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'predictions' ? ' active' : ''}`}
            aria-current={page === 'predictions' ? 'page' : undefined}
            onClick={() => setPage('predictions')}
          >
            <TrendingUp size={19} />
            Predictions
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'vehicles' ? ' active' : ''}`}
            aria-current={page === 'vehicles' ? 'page' : undefined}
            onClick={() => setPage('vehicles')}
          >
            <CarFront size={19} />
            Vehicles
          </button>

          <button
            type="button"
            className={`nav-item nav-item--button${page === 'alerts' ? ' active' : ''}`}
            aria-current={page === 'alerts' ? 'page' : undefined}
            onClick={() => setPage('alerts')}
          >
            <Bell size={19} />
            Alerts
            <span className="nav-count">{numberFormatter.format(activeAlertCount)}</span>
          </button>
        </div>

        <div className="sidebar-bottom">
          <a className="nav-item">
            <Settings size={19} />
            Settings
          </a>

          <div className="system-status">
            <span className={`status-dot status-dot--${connection}`}></span>
            <div>
              <strong>{connectionLabel}</strong>
              <p>Traffic backend</p>
            </div>
          </div>
        </div>
      </aside>

      {/* MAIN CONTENT */}
      <main className="main-content">

        <header className="topbar">
          <div>
            <p className="breadcrumb">
              WORKSPACE / {page.toUpperCase()}
            </p>
            <h1>
              {page === 'overview'
                ? 'Traffic Overview'
                : page === 'live-map'
                  ? 'Live Traffic Map'
                  : page === 'route-planner'
                    ? 'Route Planner'
                  : page === 'analytics'
                    ? 'Traffic Analytics'
                    : page === 'vehicles'
                      ? 'Vehicle Management'
                      : page === 'predictions'
                        ? 'Congestion Predictions'
                        : 'Traffic Alerts'}
            </h1>
          </div>

          <div className="topbar-actions">
            <div className="connection-status">
              <Wifi size={16} className={`connection-icon connection-icon--${connection}`} />
              <span>{connectionLabel}</span>
            </div>

            <button className="icon-button">
              <Search size={19} />
            </button>

            <button
              type="button"
              className="icon-button icon-button--alerts"
              aria-label={`View alerts, ${activeAlertCount} active`}
              onClick={() => setPage('alerts')}
            >
              <Bell size={19} />
              {activeAlertCount > 0 && (
                <span className="icon-button-count">{activeAlertCount}</span>
              )}
            </button>

            <div className="profile">
              <div className="avatar">TI</div>
              <div>
                <strong>Traffic Admin</strong>
                <p>Administrator</p>
              </div>
              <ChevronDown size={15} />
            </div>
          </div>
        </header>

        {page === 'overview' ? (
        <>
        <section className="welcome-section">
          <div>
            <h2>Good evening, Administrator</h2>
            <p>Here's what's happening across your traffic network.</p>
          </div>

          <div className="live-indicator">
            <span className="status-dot"></span>
            LIVE MONITORING
          </div>
        </section>

        <section className="stats-grid">
          <div className="stat-card">
            <p>TOTAL VEHICLES</p>
            <h3>{summary ? numberFormatter.format(summary.total_vehicles) : '--'}</h3>
            <span>{loading ? 'Loading metrics...' : 'Across monitored network'}</span>
          </div>

          <div className="stat-card">
            <p>ACTIVE VEHICLES</p>
            <h3>{summary ? numberFormatter.format(summary.active_vehicles) : '--'}</h3>
            <span>{loading ? 'Loading metrics...' : 'Currently moving'}</span>
          </div>

          <div className="stat-card">
            <p>AVERAGE SPEED</p>
            <h3>{summary ? metricValue(summary.average_speed_kmh, 1) : '--'}</h3>
            <span>km/h network average</span>
          </div>

          <div className="stat-card">
            <p>CONGESTION LEVEL</p>
            <h3>{summary?.congestion_level ?? '--'}</h3>
            <span>
              {summary
                ? `Index ${metricValue(summary.congestion_index, 2)}`
                : loading
                  ? 'Loading metrics...'
                  : 'No traffic data available'}
            </span>
          </div>
        </section>

        {error && <p className="metrics-error" role="alert">{error}</p>}

        <section className="content-grid">
          <div className="panel map-panel">
            <div className="panel-heading">
              <div>
                <h3>Live Traffic Map</h3>
                <p>Real-time vehicle distribution</p>
              </div>
              <button className="outline-button">Mumbai <ChevronDown size={14} /></button>
            </div>

            <TrafficMap />
          </div>

          <div className="panel zones-panel">
            <div className="panel-heading">
              <div>
                <h3>Zone Monitoring</h3>
                <p>Traffic conditions by zone</p>
              </div>
            </div>

            {loading && zones === null ? (
              <div className="placeholder">Loading zone metrics...</div>
            ) : zones && zones.length > 0 ? (
              <div className="zone-list">
                {zones.map((zone) => (
                  <article className="zone-row" key={zone.zone_id}>
                    <div className="zone-heading">
                      <strong>{zone.zone_id}</strong>
                      <span className={`congestion-badge congestion-badge--${zone.congestion_level.toLowerCase()}`}>
                        {zone.congestion_level}
                      </span>
                    </div>
                    <div className="zone-metrics">
                      <span>Vehicles <strong>{numberFormatter.format(zone.vehicle_count)}</strong></span>
                      <span>Active <strong>{numberFormatter.format(zone.active_vehicles)}</strong></span>
                      <span>Stopped <strong>{numberFormatter.format(zone.stopped_vehicles)}</strong></span>
                      <span>Avg speed <strong>{metricValue(zone.average_speed_kmh, 1)} km/h</strong></span>
                    </div>
                    <div className="zone-congestion">
                      Congestion index: {metricValue(zone.congestion_index, 3)}
                    </div>
                  </article>
                ))}
              </div>
            ) : (
              <div className="placeholder">
                {error ? 'Zone metrics are unavailable.' : 'No zone metrics available.'}
              </div>
            )}
          </div>
        </section>
        </>
        ) : page === 'analytics' ? (
          <Analytics
            summary={summary}
            zones={zones}
            loading={loading}
            error={error}
          />
        ) : page === 'live-map' ? (
          <LiveTrafficMap
            summary={summary}
            zones={zones}
            loading={loading}
            error={error}
            connection={connection}
          />
        ) : page === 'route-planner' ? (
          <RoutePlanner zones={zones} predictions={predictions} />
        ) : page === 'vehicles' ? (
          <Vehicles />
        ) : page === 'predictions' ? (
          <Predictions
            predictions={predictions}
            loading={predictionsLoading}
            error={predictionsError}
            onRetry={() => {
              setPredictionsLoading(true)
              void fetchTrafficPredictions()
                .then((latestPredictions) => {
                  setPredictions(latestPredictions)
                  setPredictionsError(null)
                })
                .catch((requestError: unknown) => {
                  setPredictionsError(
                    requestError instanceof Error
                      ? requestError.message
                      : 'Unable to load congestion predictions.',
                  )
                })
                .finally(() => setPredictionsLoading(false))
            }}
          />
        ) : (
          <Alerts
            alerts={alerts}
            loading={alertsLoading}
            error={alertsError}
            onRetry={() => void refreshAlerts()}
          />
        )}
      </main>
    </div>
  )
}

export default App
