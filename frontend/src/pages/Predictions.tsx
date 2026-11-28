import { useEffect, useState } from 'react'
import { RefreshCw, TrendingDown, TrendingUp } from 'lucide-react'

import {
  fetchPredictionEvaluation,
  type PredictionEvaluation,
} from '../services/trafficApi'
import type {
  CongestionForecast,
  TrafficPredictionEvent,
} from '../services/trafficApi'
import './Predictions.css'

interface PredictionsProps {
  predictions: TrafficPredictionEvent | null
  loading: boolean
  error: string | null
  onRetry: () => void
}

const HORIZONS = [5, 10, 15]
const numberFormatter = new Intl.NumberFormat()

function congestionClass(level: string): string {
  return level.toLowerCase().replaceAll('_', '-')
}

function Predictions({ predictions, loading, error, onRetry }: PredictionsProps) {
  const [horizon, setHorizon] = useState(5)
  const [evaluation, setEvaluation] = useState<PredictionEvaluation | null>(null)
  const [evaluationLoading, setEvaluationLoading] = useState(true)
  const [evaluationError, setEvaluationError] = useState<string | null>(null)
  const zones = predictions?.zones ?? []

  useEffect(() => {
    let active = true

    const refreshEvaluation = async () => {
      try {
        const latestEvaluation = await fetchPredictionEvaluation()
        if (active) {
          setEvaluation(latestEvaluation)
          setEvaluationError(null)
        }
      } catch (requestError) {
        if (active) {
          setEvaluationError(
            requestError instanceof Error
              ? requestError.message
              : 'Unable to load prediction evaluation.',
          )
        }
      } finally {
        if (active) {
          setEvaluationLoading(false)
        }
      }
    }

    void refreshEvaluation()
    const intervalId = window.setInterval(() => void refreshEvaluation(), 30_000)

    return () => {
      active = false
      window.clearInterval(intervalId)
    }
  }, [])

  return (
    <div className="predictions-page">
      <section className="predictions-intro">
        <div>
          <h2>Congestion predictions</h2>
          <p>Zone-level trend estimates for the next 5, 10, and 15 minutes.</p>
        </div>
        <span className="predictions-model-label">
          Trend-based estimate · not ML-trained
        </span>
      </section>

      <section className="predictions-toolbar" aria-label="Prediction horizon">
        <div>
          <h3>Forecast horizon</h3>
          <p>Estimates are separate from current measured metrics.</p>
        </div>
        <div className="predictions-horizon-tabs" role="tablist" aria-label="Forecast horizon">
          {HORIZONS.map((minutes) => (
            <button
              key={minutes}
              type="button"
              role="tab"
              aria-selected={horizon === minutes}
              className={horizon === minutes ? 'selected' : ''}
              onClick={() => setHorizon(minutes)}
            >
              {minutes} min
            </button>
          ))}
        </div>
      </section>

      {error && (
        <div className="predictions-error" role="alert">
          <span>{error}</span>
          <button type="button" onClick={onRetry}>
            <RefreshCw size={14} /> Retry
          </button>
        </div>
      )}

      {loading && predictions === null ? (
        <div className="predictions-state" role="status">
          Loading congestion predictions...
        </div>
      ) : zones.length > 0 ? (
        <section className="prediction-zone-grid" aria-label="Zone predictions">
          {zones.map((zone) => {
            const forecast = zone.forecasts.find(
              (candidate) => candidate.horizon_minutes === horizon,
            )
            const currentIndex = zone.current_metrics.congestion_index
            const predictedIndex = forecast?.predicted_congestion_index ?? null
            const worsening =
              forecast?.available === true &&
              predictedIndex !== null &&
              predictedIndex > currentIndex + 0.03

            return (
              <PredictionCard
                key={zone.zone_id}
                zoneId={zone.zone_id}
                currentIndex={currentIndex}
                currentLevel={zone.current_metrics.congestion_level}
                vehicleCount={zone.current_metrics.vehicle_count}
                forecast={forecast}
                worsening={worsening}
                horizon={horizon}
              />
            )
          })}
        </section>
      ) : (
        <div className="predictions-state">
          {error
            ? 'Prediction data is unavailable.'
            : 'No monitored zones are currently reporting traffic measurements.'}
        </div>
      )}

      <section className="prediction-evaluation" aria-labelledby="prediction-evaluation-title">
        <div className="prediction-evaluation-heading">
          <div>
            <h2 id="prediction-evaluation-title">Forecast evaluation</h2>
            <p>Mean absolute error from stored forecasts matched to later actual measurements.</p>
          </div>
          <span>Requires {evaluation?.minimum_samples_required ?? 3} comparisons per horizon</span>
        </div>
        {evaluationError && (
          <p className="prediction-evaluation-error" role="alert">
            {evaluationError}
          </p>
        )}
        {evaluationLoading && evaluation === null ? (
          <div className="prediction-evaluation-state" role="status">
            Loading forecast evaluation...
          </div>
        ) : (
          <div className="prediction-evaluation-grid">
            {(evaluation?.horizons ?? HORIZONS.map((minutes) => ({
              horizon_minutes: minutes,
              mae: null,
              sample_count: 0,
              minimum_samples_required: 3,
              available: false,
              reason: 'Evaluation data is unavailable.',
            }))).map((result) => (
              <article className="prediction-evaluation-card" key={result.horizon_minutes}>
                <span>{result.horizon_minutes}-minute horizon</span>
                <strong>
                  {result.available && result.mae !== null
                    ? result.mae.toFixed(3)
                    : 'Unavailable'}
                </strong>
                <p>
                  {result.available
                    ? `MAE · ${result.sample_count} actual comparisons`
                    : `${result.sample_count}/${result.minimum_samples_required} actual comparisons`}
                </p>
                {!result.available && (
                  <small>{result.reason ?? 'Insufficient evaluation samples; MAE is unavailable.'}</small>
                )}
              </article>
            ))}
          </div>
        )}
        <p className="prediction-evaluation-note">
          MAE is an observed error measure, not a guarantee of future performance. No historical
          data is fabricated or backfilled.
        </p>
      </section>

      <p className="predictions-footnote">
        Confidence is a heuristic data-support score, not a calibrated probability.
        Forecasts require recent measurements and are not historical or ML-trained results.
      </p>
    </div>
  )
}

interface PredictionCardProps {
  zoneId: string
  currentIndex: number
  currentLevel: string
  vehicleCount: number
  forecast: CongestionForecast | undefined
  worsening: boolean
  horizon: number
}

function PredictionCard({
  zoneId,
  currentIndex,
  currentLevel,
  vehicleCount,
  forecast,
  worsening,
  horizon,
}: PredictionCardProps) {
  const predictedIndex = forecast?.predicted_congestion_index ?? null
  const forecastLevel = forecast?.congestion_level ?? 'UNKNOWN'

  return (
    <article className={`prediction-card${worsening ? ' prediction-card--worsening' : ''}`}>
      <div className="prediction-card-heading">
        <div>
          <h3>{zoneId}</h3>
          <p>{numberFormatter.format(vehicleCount)} vehicles · {horizon}-minute estimate</p>
        </div>
        {worsening ? (
          <span className="prediction-trend prediction-trend--worsening">
            <TrendingUp size={14} /> Worsening
          </span>
        ) : forecast?.available ? (
          <span className="prediction-trend prediction-trend--stable">
            <TrendingDown size={14} /> No increase
          </span>
        ) : null}
      </div>

      <div className="prediction-comparison">
        <div className="prediction-value">
          <span>Current · measured</span>
          <strong>{currentIndex.toFixed(3)}</strong>
          <span className={`prediction-level prediction-level--${congestionClass(currentLevel)}`}>
            {currentLevel.replaceAll('_', ' ')}
          </span>
        </div>
        <div className="prediction-arrow" aria-hidden="true">→</div>
        <div className="prediction-value prediction-value--estimate">
          <span>Predicted · estimate</span>
          <strong>{predictedIndex === null ? '--' : predictedIndex.toFixed(3)}</strong>
          <span className={`prediction-level prediction-level--${congestionClass(forecastLevel)}`}>
            {forecastLevel.replaceAll('_', ' ')}
          </span>
        </div>
      </div>

      {forecast?.available && predictedIndex !== null ? (
        <>
          <div
            className="prediction-meter"
            role="meter"
            aria-label={`${zoneId} predicted congestion index`}
            aria-valuemin={0}
            aria-valuemax={1}
            aria-valuenow={predictedIndex}
          >
            <span
              className={`prediction-meter-fill prediction-meter-fill--${congestionClass(forecastLevel)}`}
              style={{ width: `${Math.min(100, Math.max(0, predictedIndex * 100))}%` }}
            />
          </div>
          <div className="prediction-confidence">
            <span>Heuristic confidence score</span>
            <strong>{Math.round(forecast.confidence * 100)}%</strong>
          </div>
        </>
      ) : (
        <p className="prediction-unavailable">
          {forecast?.reason ?? 'A forecast is not available for this horizon.'}
        </p>
      )}
    </article>
  )
}

export default Predictions
