import { AlertTriangle, Bell, Clock3, MapPin, RotateCw } from 'lucide-react'
import { useMemo, useState } from 'react'

import type { AlertSeverity, AlertStatus, TrafficAlert } from '../services/trafficApi'
import './Alerts.css'

interface AlertsProps {
  alerts: TrafficAlert[] | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'medium',
})

function formatTimestamp(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : dateTimeFormatter.format(date)
}

function Alerts({ alerts, loading, error, onRetry }: AlertsProps) {
  const [severityFilter, setSeverityFilter] = useState<'all' | AlertSeverity>('all')
  const [statusFilter, setStatusFilter] = useState<'all' | AlertStatus>('all')

  const filteredAlerts = useMemo(
    () =>
      (alerts ?? []).filter(
        (alert) =>
          (severityFilter === 'all' || alert.severity === severityFilter) &&
          (statusFilter === 'all' || alert.status === statusFilter),
      ),
    [alerts, severityFilter, statusFilter],
  )

  const activeAlerts = (alerts ?? []).filter((alert) => alert.status === 'ACTIVE')
  const severityCounts = {
    CRITICAL: activeAlerts.filter((alert) => alert.severity === 'CRITICAL').length,
    WARNING: activeAlerts.filter((alert) => alert.severity === 'WARNING').length,
    INFO: activeAlerts.filter((alert) => alert.severity === 'INFO').length,
  }

  return (
    <div className="alerts-page">
      <section className="alerts-intro">
        <div>
          <h2>Traffic alerts</h2>
          <p>Live incidents detected from current network conditions.</p>
        </div>
        <span className="alerts-live-label">
          <span />
          LIVE UPDATES
        </span>
      </section>

      <section className="alerts-summary" aria-label="Active alert summary">
        <article className="alerts-summary-card alerts-summary-card--active">
          <span><Bell size={19} /></span>
          <div>
            <p>Active alerts</p>
            <strong>{alerts === null ? '--' : activeAlerts.length}</strong>
          </div>
        </article>
        <article className="alerts-summary-card alerts-summary-card--critical">
          <span><AlertTriangle size={19} /></span>
          <div>
            <p>Critical</p>
            <strong>{alerts === null ? '--' : severityCounts.CRITICAL}</strong>
          </div>
        </article>
        <article className="alerts-summary-card alerts-summary-card--warning">
          <span><AlertTriangle size={19} /></span>
          <div>
            <p>Warning</p>
            <strong>{alerts === null ? '--' : severityCounts.WARNING}</strong>
          </div>
        </article>
        <article className="alerts-summary-card alerts-summary-card--info">
          <span><Bell size={19} /></span>
          <div>
            <p>Info</p>
            <strong>{alerts === null ? '--' : severityCounts.INFO}</strong>
          </div>
        </article>
      </section>

      {error && (
        <div className="alerts-error" role="alert">
          <span>
            {error}
            {alerts !== null && ' Showing the latest successfully loaded alerts.'}
          </span>
          {alerts === null && (
            <button type="button" onClick={onRetry}>
              <RotateCw size={15} />
              Retry
            </button>
          )}
        </div>
      )}

      <section className="alerts-list-panel" aria-label="Traffic alerts">
        <div className="alerts-list-heading">
          <div>
            <h3>Incident feed</h3>
            <p>
              {alerts === null
                ? 'Current records from the traffic backend'
                : `${filteredAlerts.length} matching ${
                    filteredAlerts.length === 1 ? 'alert' : 'alerts'
                  }`}
            </p>
          </div>
          <div className="alerts-filters">
            <label>
              <span className="visually-hidden">Filter by severity</span>
              <select
                value={severityFilter}
                onChange={(event) =>
                  setSeverityFilter(event.target.value as 'all' | AlertSeverity)
                }
              >
                <option value="all">All severities</option>
                <option value="CRITICAL">Critical</option>
                <option value="WARNING">Warning</option>
                <option value="INFO">Info</option>
              </select>
            </label>
            <label>
              <span className="visually-hidden">Filter by status</span>
              <select
                value={statusFilter}
                onChange={(event) => setStatusFilter(event.target.value as 'all' | AlertStatus)}
              >
                <option value="all">All statuses</option>
                <option value="ACTIVE">Active</option>
                <option value="RESOLVED">Resolved</option>
              </select>
            </label>
          </div>
        </div>

        {loading && alerts === null ? (
          <div className="alerts-state" role="status">Loading traffic alerts...</div>
        ) : alerts === null ? (
          <div className="alerts-state alerts-state--error">
            Alert records are unavailable. Retry the request to try again.
          </div>
        ) : filteredAlerts.length === 0 ? (
          <div className="alerts-state">
            {alerts.length === 0
              ? 'No alerts have been detected.'
              : 'No alerts match the selected filters.'}
          </div>
        ) : (
          <div className="alerts-list">
            {filteredAlerts.map((alert) => (
              <article
                className={`alert-card alert-card--${alert.severity.toLowerCase()}`}
                key={alert.alert_id}
              >
                <div className="alert-card-indicator" aria-hidden="true" />
                <div className="alert-card-content">
                  <div className="alert-card-heading">
                    <div className="alert-card-title">
                      <span className={`alert-severity alert-severity--${alert.severity.toLowerCase()}`}>
                        {alert.severity}
                      </span>
                      <h4>{alert.title}</h4>
                    </div>
                    <span className={`alert-status alert-status--${alert.status.toLowerCase()}`}>
                      {alert.status}
                    </span>
                  </div>
                  <p className="alert-description">{alert.description}</p>
                  <div className="alert-card-meta">
                    {(alert.zone_id || alert.vehicle_id) && (
                      <span>
                        <MapPin size={14} />
                        {alert.zone_id && `Zone ${alert.zone_id}`}
                        {alert.zone_id && alert.vehicle_id && ' · '}
                        {alert.vehicle_id && `Vehicle ${alert.vehicle_id}`}
                      </span>
                    )}
                    <span>
                      <Clock3 size={14} />
                      {formatTimestamp(alert.created_at)}
                    </span>
                    <span className="alert-type-label">
                      {alert.alert_type.replaceAll('_', ' ').toLowerCase()}
                    </span>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

export default Alerts
