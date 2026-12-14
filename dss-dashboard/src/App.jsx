import React, { useState, useEffect, useRef } from 'react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from 'recharts';

const API_BASE = 'http://localhost:8000';

const CROP_OPTIONS = [
  { value: 'Cassava, fresh tubers', label: 'Cassava (Kamoteng Kahoy)', shortName: 'Cassava' },
  { value: 'Banana [Saba]', label: 'Banana (Saba)', shortName: 'Banana [Saba]' },
  { value: 'Camote [Sweet potato]', label: 'Camote (Sweet Potato)', shortName: 'Camote' }
];

const QUARTER_OPTIONS = [
  { value: 1, label: 'Q1 (Jan – Mar | Amihan / Dry)' },
  { value: 2, label: 'Q2 (Apr – Jun | Summer / Transition)' },
  { value: 3, label: 'Q3 (Jul – Sep | Habagat / Wet)' },
  { value: 4, label: 'Q4 (Oct – Dec | Late Wet / Amihan)' }
];

const VARIETY_MAP = {
  'Cassava, fresh tubers': ['Lakan 1', 'Golden Yellow', 'NSIC Cv-22 (Sultan 6)'],
  'Banana [Saba]': ['Saba (Cardaba)', 'Binangay', 'NSIC Bn-03'],
  'Camote [Sweet potato]': ['NSIC Sp-25 (Super Bureau)', 'NSIC Sp-30', 'VSP-6']
};

const fallbackHistory = {
  'Cassava, fresh tubers': [
    { period: '2024 Q1', actual: 11.4 }, { period: '2024 Q2', actual: 11.6 },
    { period: '2024 Q3', actual: 11.3 }, { period: '2024 Q4', actual: 11.5 }
  ],
  'Banana [Saba]': [
    { period: '2024 Q1', actual: 0.35 }, { period: '2024 Q2', actual: 0.38 },
    { period: '2024 Q3', actual: 0.34 }, { period: '2024 Q4', actual: 0.36 }
  ],
  'Camote [Sweet potato]': [
    { period: '2024 Q1', actual: 6.2 }, { period: '2024 Q2', actual: 6.5 },
    { period: '2024 Q3', actual: 5.9 }, { period: '2024 Q4', actual: 6.1 }
  ]
};

export default function Dashboard() {
  const [theme, setTheme] = useState(() => {
    try {
      return window.localStorage.getItem('crop-outlook-theme') === 'light' ? 'light' : 'dark';
    } catch {
      return 'dark';
    }
  });

  // Inputs
  const [crop, setCrop] = useState('Cassava, fresh tubers');
  const [targetQuarter, setTargetQuarter] = useState(1);
  const [rainfall, setRainfall] = useState('450');
  const [tmax, setTmax] = useState('31.5');
  const [tmin, setTmin] = useState('22.0');
  const [rh, setRh] = useState('84');
  const [farmSize, setFarmSize] = useState('1.5');
  const [location, setLocation] = useState('');
  const [isQuarterMenuOpen, setIsQuarterMenuOpen] = useState(false);
  const quarterMenuRef = useRef(null);

  // Results
  const [result, setResult] = useState(null);
  const [recommendation, setRecommendation] = useState(null);
  const [submittedParams, setSubmittedParams] = useState({
    targetQuarter: 1,
    rainfall: '450',
    tmax: '31.5',
    tmin: '22.0',
    rh: '84',
    farmSize: '1.5',
    location: '',
    timestamp: ''
  });

  // System States
  const [isLoading, setIsLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [historicalData, setHistoricalData] = useState([]);

  // Navigation State
  const [activeTab, setActiveTab] = useState('overview');
  const [introFinished, setIntroFinished] = useState(false);

  useEffect(() => {
    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const timer = window.setTimeout(() => setIntroFinished(true), prefersReducedMotion ? 450 : 2400);
    return () => window.clearTimeout(timer);
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem('crop-outlook-theme', theme);
    } catch {}
    document.body.style.backgroundColor = theme === 'dark' ? '#0d0e10' : '#f4f5f7';
    document.body.style.color = theme === 'dark' ? '#f3f4f6' : '#111827';
  }, [theme]);

  useEffect(() => {
    const closeQuarterMenu = (event) => {
      if (quarterMenuRef.current && !quarterMenuRef.current.contains(event.target)) {
        setIsQuarterMenuOpen(false);
      }
    };

    document.addEventListener('mousedown', closeQuarterMenu);
    return () => document.removeEventListener('mousedown', closeQuarterMenu);
  }, []);

  useEffect(() => {
    const fetchHistory = async () => {
      try {
        const res = await fetch(`${API_BASE}/history/${encodeURIComponent(crop)}`);
        if (!res.ok) throw new Error('Backend endpoint not ready');
        const data = await res.json();
        if (data && Array.isArray(data.records) && data.records.length > 0) {
          // Show the last 12 quarters (3 years) for a clean, readable chart
          const recent = data.records.slice(-12).map((row) => ({
            period: `${row.Year} ${row.Quarter}`,
            actual: Number(row.Yield_MT_per_Ha.toFixed(4))
          }));
          setHistoricalData(recent);
        } else {
          throw new Error('Backend returned empty timeline');
        }
      } catch {
        setHistoricalData(fallbackHistory[crop] || []);
      }
    };
    fetchHistory();
  }, [crop]);

  const handleCropChange = (nextCrop) => {
    setCrop(nextCrop);
    setResult(null);
    setRecommendation(null);
  };

  const handleLimitedInput = (setter, maxLength) => (e) => {
    const val = e.target.value;
    if (val.length <= maxLength) setter(val);
  };

  const handleForecast = async () => {
    if (rainfall === '' || tmax === '' || tmin === '' || rh === '' || farmSize === '') {
      setErrorMsg('Please fill in all required numerical fields.');
      return;
    }

    setErrorMsg('');
    setIsLoading(true);

    const basePayload = {
      target_quarter: Number(targetQuarter),
      rainfall: Number(rainfall),
      tmax: Number(tmax),
      tmin: Number(tmin),
      rh: Number(rh),
      area_ha: Number(farmSize)
    };

    try {
      // Run predictions for all 3 crops concurrently so both the active forecast
      // and the Crop Suitability ranking tab stay synced with the backend
      const responses = await Promise.all(
        CROP_OPTIONS.map(async (opt) => {
          const [predRes, histRes] = await Promise.all([
            fetch(`${API_BASE}/predict`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ ...basePayload, crop: opt.value })
            }),
            fetch(`${API_BASE}/history/${encodeURIComponent(opt.value)}`)
          ]);

          if (!predRes.ok) throw new Error(`Prediction failed for ${opt.value}`);
          const predData = await predRes.json();

          let avgYield = predData.hybrid_forecast_yield_mt_ha || 1;
          if (histRes.ok) {
            const histData = await histRes.json();
            if (histData?.records?.length) {
              const sum = histData.records.reduce((acc, r) => acc + r.Yield_MT_per_Ha, 0);
              avgYield = sum / histData.records.length;
            }
          }

          const healthScore = Math.min(
            125,
            Math.max(40, Math.round((predData.hybrid_forecast_yield_mt_ha / avgYield) * 100))
          );

          return {
            cropValue: opt.value,
            crop: opt.shortName,
            predData,
            health_score: healthScore,
            projected_yield: predData.hybrid_forecast_yield_mt_ha
          };
        })
      );

      const selectedOutcome = responses.find((r) => r.cropValue === crop)?.predData;
      const rankedSuitability = [...responses].sort((a, b) => b.health_score - a.health_score);

      const currentTime = new Date().toLocaleString('en-PH', {
        dateStyle: 'medium',
        timeStyle: 'short'
      });

      setResult(selectedOutcome);
      setRecommendation(rankedSuitability);
      setSubmittedParams({
        targetQuarter: Number(targetQuarter),
        rainfall,
        tmax,
        tmin,
        rh,
        farmSize,
        location,
        timestamp: currentTime
      });
      setActiveTab('overview');
    } catch (error) {
      console.error('Backend connection error', error);
      setErrorMsg('Backend API is not responding. Ensure uvicorn main:app --port 8000 is running.');
    } finally {
      setIsLoading(false);
    }
  };

  const handlePrint = () => window.print();

  const displayChartData = historicalData ? historicalData.map((item) => ({ ...item })) : [];
  if (result) {
    if (displayChartData.length > 0) {
      const lastIndex = displayChartData.length - 1;
      displayChartData[lastIndex].forecast = displayChartData[lastIndex].actual;
    }
    displayChartData.push({
      period: `${result.target_quarter} (Proj)`,
      forecast: result.hybrid_forecast_yield_mt_ha
    });
  }

  const bgCard = theme === 'dark' ? '#191b1e' : '#ffffff';
  const borderColor = theme === 'dark' ? '#303338' : '#e5e7eb';
  const textColor = theme === 'dark' ? '#f3f4f6' : '#111827';
  const textMuted = theme === 'dark' ? '#9ca3af' : '#6b7280';

  const activeCropLabel = CROP_OPTIONS.find((c) => c.value === crop)?.shortName || crop;

  if (!introFinished) {
    return (
      <main className="intro-screen" aria-label="Crop yield outlook introduction">
        <div className="intro-glow" aria-hidden="true" />
        <div className="intro-layout">
          <div className="intro-copy">
            <div className="intro-brand">
              <span className="intro-brand-mark" aria-hidden="true">
                <svg viewBox="0 0 24 24" fill="none">
                  <path d="M12 20V10m0 4c-4.5 0-7-2.5-7-7 4.5 0 7 2.5 7 7Zm0-3c0-4.5 2.5-7 7-7 0 4.5-2.5 7-7 7Z" />
                </svg>
              </span>
              <span>Rizal Agriculture <i>·</i> Decision Support</span>
            </div>
            <p className="intro-kicker">Quarterly crop intelligence</p>
            <h1>Plan for a<br /><span>better harvest.</span></h1>
            <p className="intro-description">
              Seasonal signals, yield forecasts, and field-ready recommendations—together in one outlook.
            </p>
            <div className="intro-loading" role="status" aria-live="polite">
              <div className="intro-loading-label">
                <span>Preparing your crop outlook</span>
                <span className="intro-loading-dots" aria-hidden="true">···</span>
              </div>
              <div className="intro-progress" aria-hidden="true"><span /></div>
            </div>
          </div>
          <div className="intro-art" aria-hidden="true">
            <div className="intro-sun" />
            <div className="intro-orbit intro-orbit-one" />
            <div className="intro-orbit intro-orbit-two" />
            <svg className="intro-chart" viewBox="0 0 560 300" fill="none">
              <defs>
                <linearGradient id="intro-gradient" x1="280" y1="43" x2="280" y2="280" gradientUnits="userSpaceOnUse">
                  <stop stopColor="#f97316" stopOpacity=".22" />
                  <stop offset="1" stopColor="#f97316" stopOpacity="0" />
                </linearGradient>
              </defs>
              <path className="intro-chart-grid" d="M18 60H542M18 120H542M18 180H542M18 240H542" />
              <path className="intro-chart-area" d="M18 233C55 214 66 212 99 219S150 194 182 198 220 171 251 177 296 137 328 146 366 102 395 118 441 83 464 94 505 54 542 43V280H18V233Z" />
              <path className="intro-chart-line" d="M18 233C55 214 66 212 99 219S150 194 182 198 220 171 251 177 296 137 328 146 366 102 395 118 441 83 464 94 505 54 542 43" />
              <circle className="intro-chart-point" cx="542" cy="43" r="6" />
            </svg>
            <div className="intro-art-caption"><span /> Yield outlook <b>Q1 — Q4</b></div>
          </div>
        </div>
        <div className="intro-footer"><span>Built for growers across Rizal Province</span><span>Hybrid SARIMA <i>+</i> Random Forest</span></div>
      </main>
    );
  }

  return (
    <div className="dashboard-app" data-theme={theme}>
      {/* HEADER */}
      <header className="dashboard-header print-force-light-bg print-force-border">
        <div className="brand-lockup">
          <div className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none">
              <path d="M12 20V10m0 4c-4.5 0-7-2.5-7-7 4.5 0 7 2.5 7 7Zm0-3c0-4.5 2.5-7 7-7 0 4.5-2.5 7-7 7Z" />
            </svg>
          </div>
          <div className="brand-copy">
            <div className="brand-eyebrow">Rizal Agriculture <span>·</span> Decision Support</div>
            <h1 className="print-force-text-dark">
              Crop yield outlook <span className="screen-hidden print-inline">· Forecast report</span>
            </h1>
            <p className="header-subtitle">Quarterly forecast <span>·</span> Hybrid SARIMA + Random Forest</p>
          </div>
        </div>
        <div className="header-meta print-force-text-muted">
          {submittedParams.location && (
            <span>Farm <strong className="print-force-text-dark">{submittedParams.location}</strong></span>
          )}
          {submittedParams.timestamp && (
            <span>Updated <strong className="print-force-text-dark">{submittedParams.timestamp}</strong></span>
          )}
        </div>

        <div className="header-actions print-hidden">
          <button className="theme-button" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}>
            {theme === 'dark' ? '☀️ Light' : '🌙 Dark'}
          </button>
        </div>
      </header>

      <button
        className="export-button export-floating print-hidden"
        onClick={handlePrint}
        disabled={!result}
        aria-label="Export report"
        title={result ? 'Export report' : 'Run a forecast before exporting'}
      >
        <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <path d="M7 8V3h10v5M7 17H5a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2" />
          <path d="M7 14h10v7H7zM17 11h.01" />
        </svg>
      </button>

      {result && (
        <section className="report-summary print-report-only" aria-label="Forecast input summary">
          <h2>Forecast inputs</h2>
          <div className="report-summary-grid">
            <div><span>Crop</span><strong>{activeCropLabel}</strong></div>
            <div><span>Forecast quarter</span><strong>Q{submittedParams.targetQuarter}</strong></div>
            <div><span>Farm area</span><strong>{submittedParams.farmSize} ha</strong></div>
            <div><span>Farm location</span><strong>{submittedParams.location || 'Not specified'}</strong></div>
            <div><span>Quarterly rainfall</span><strong>{submittedParams.rainfall} mm</strong></div>
            <div><span>Temperature range</span><strong>{submittedParams.tmin}–{submittedParams.tmax} °C</strong></div>
            <div><span>Relative humidity</span><strong>{submittedParams.rh}%</strong></div>
            <div><span>Generated</span><strong>{submittedParams.timestamp}</strong></div>
          </div>
        </section>
      )}

      {/* DASHBOARD BODY */}
      <div className="dashboard-body">

        {/* SIDEBAR INPUTS */}
        <aside className="dashboard-sidebar print-hidden">
          <div className="sidebar-heading">
            <div>
              <span className="section-kicker">Set up your outlook</span>
              <h2>Forecast inputs</h2>
            </div>
            <span className="step-badge">01</span>
          </div>
          <p className="sidebar-description">Adjust the crop and seasonal conditions for your farm.</p>

          <div className="form-field crop-field">
            <span className="field-control-label">Target Crop</span>
            <div className="crop-picker" role="group" aria-label="Select target crop">
              {CROP_OPTIONS.map((opt, index) => (
                <button
                  key={opt.value}
                  type="button"
                  className={`crop-option ${crop === opt.value ? 'is-selected' : ''}`}
                  aria-pressed={crop === opt.value}
                  onClick={() => handleCropChange(opt.value)}
                >
                  <span className="crop-option-icon" aria-hidden="true">{String(index + 1).padStart(2, '0')}</span>
                  <span className="crop-option-name">{opt.shortName}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="form-field">
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Target Forecast Quarter</label>
            <div className="quarter-dropdown" ref={quarterMenuRef}>
              <button
                type="button"
                className={`quarter-dropdown-trigger ${isQuarterMenuOpen ? 'is-open' : ''}`}
                aria-haspopup="listbox"
                aria-expanded={isQuarterMenuOpen}
                onClick={() => setIsQuarterMenuOpen((open) => !open)}
              >
                <span>{QUARTER_OPTIONS.find((quarter) => quarter.value === targetQuarter)?.label}</span>
                <span className="quarter-dropdown-chevron" aria-hidden="true">⌄</span>
              </button>
              {isQuarterMenuOpen && (
                <div className="quarter-dropdown-menu" role="listbox" aria-label="Target forecast quarter">
                  {QUARTER_OPTIONS.map((quarter) => (
                    <button
                      type="button"
                      role="option"
                      aria-selected={targetQuarter === quarter.value}
                      key={quarter.value}
                      className={`quarter-dropdown-option ${targetQuarter === quarter.value ? 'is-selected' : ''}`}
                      onClick={() => {
                        setTargetQuarter(quarter.value);
                        setIsQuarterMenuOpen(false);
                      }}
                    >
                      {quarter.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="form-field">
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Farm Name / Location</label>
            <input type="text" placeholder="e.g. Brgy. Ampid, San Mateo" className="input-field" value={location} onChange={(e) => setLocation(e.target.value)} />
          </div>

          <div className="form-field">
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Farm Area (Hectares)</label>
            <input type="number" step="0.1" className="input-field" value={farmSize} onChange={handleLimitedInput(setFarmSize, 6)} />
          </div>

          {/* RAINFALL INPUT */}
          <div className="form-field rainfall-field">
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Quarterly Rainfall (mm)</label>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '4px' }}>
              <input aria-label="Quarterly rainfall slider" type="range" min="50" max="2500" step="10" value={Number(rainfall) || 0} onChange={handleLimitedInput(setRainfall, 4)} style={{ flex: 1 }} />
              <input type="number" className="input-field" value={rainfall} onChange={handleLimitedInput(setRainfall, 4)} style={{ width: '80px', marginTop: 0 }} />
            </div>
            <div style={{ fontSize: '11px', color: textMuted, marginTop: '4px', lineHeight: '1.35' }}>
              <strong>Tip:</strong> Rizal quarterly normals range from ~190 mm (Q1) to ~1,150 mm (Q3).
            </div>
          </div>

          {/* TMAX & TMIN INPUTS */}
          <div className="form-field temperature-fields" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginBottom: '14px' }}>
            <div>
              <label style={{ fontSize: '13px', fontWeight: 600 }}>Max Temp (°C)</label>
              <input type="number" step="0.1" className="input-field" value={tmax} onChange={handleLimitedInput(setTmax, 4)} />
            </div>
            <div>
              <label style={{ fontSize: '13px', fontWeight: 600 }}>Min Temp (°C)</label>
              <input type="number" step="0.1" className="input-field" value={tmin} onChange={handleLimitedInput(setTmin, 4)} />
            </div>
          </div>

          {/* RELATIVE HUMIDITY */}
          <div className="form-field humidity-field">
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Relative Humidity (%)</label>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '4px' }}>
              <input aria-label="Relative humidity slider" type="range" min="50" max="100" step="1" value={Number(rh) || 0} onChange={handleLimitedInput(setRh, 3)} style={{ flex: 1 }} />
              <input type="number" className="input-field" value={rh} onChange={handleLimitedInput(setRh, 3)} style={{ width: '80px', marginTop: 0 }} />
            </div>
          </div>

          {errorMsg && <div className="error-message" role="alert">{errorMsg}</div>}

          <button className="forecast-button" onClick={handleForecast} disabled={isLoading} aria-busy={isLoading}>
            {isLoading ? 'Running Hybrid Model...' : 'Run Quarterly Forecast'}
          </button>
        </aside>

        {/* MAIN CONTENT AREA */}
        <main className="dashboard-main print-force-light-bg">

          {/* TABS NAVIGATION */}
          <nav className="dashboard-tabs print-hidden" aria-label="Forecast views">
            <button aria-pressed={activeTab === 'overview'} className={`tab-btn ${activeTab === 'overview' ? 'active' : ''}`} onClick={() => setActiveTab('overview')}>
              Forecast & Metrics
            </button>
            <button aria-pressed={activeTab === 'interventions'} className={`tab-btn ${activeTab === 'interventions' ? 'active' : ''}`} onClick={() => setActiveTab('interventions')}>
              Agronomic Interventions
            </button>
            <button aria-pressed={activeTab === 'suitability'} className={`tab-btn ${activeTab === 'suitability' ? 'active' : ''}`} onClick={() => setActiveTab('suitability')}>
              Crop Suitability
            </button>
          </nav>

          <div className="dashboard-content">

            {!result && !isLoading && (
              <div className="empty-state print-hidden">
                <div className="empty-state-icon" aria-hidden="true">↗</div>
                <span className="section-kicker">Ready when you are</span>
                <h2>Your next harvest starts here</h2>
                <p>Set your crop and local conditions, then run a forecast to explore expected yield and practical field recommendations.</p>
                <div className="empty-state-note"><span className="status-dot" /> Historical crop data is available</div>
              </div>
            )}

            {/* TAB 1: OVERVIEW */}
            {result && (
              <div className={`border-card print-block print-avoid-break print-force-light-bg print-force-border ${activeTab === 'overview' ? 'screen-block' : 'screen-hidden'}`} style={{ background: bgCard, padding: '20px', borderRadius: '12px', border: `1px solid ${borderColor}`, marginBottom: '20px' }}>

                <h2 style={{ fontSize: '18px', fontWeight: 700, marginBottom: '16px' }}>
                  Yield Forecast for <span style={{ color: '#f97316', padding: '2px 8px', background: 'rgba(249,115,22,0.12)', borderRadius: '4px' }}>{activeCropLabel}</span> ({result.target_quarter})
                </h2>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '14px', marginBottom: '16px' }}>
                  <div className="print-force-gray-bg" style={{ padding: '12px', background: theme === 'dark' ? '#374151' : '#f3f4f6', borderRadius: '8px' }}>
                    <div className="print-force-text-muted" style={{ fontSize: '12px', color: textMuted, fontWeight: 600 }}>Hybrid Yield (MT/ha)</div>
                    <div style={{ fontSize: '26px', fontWeight: 800, color: '#f97316' }}>{result.hybrid_forecast_yield_mt_ha}</div>
                  </div>
                  <div className="print-force-gray-bg" style={{ padding: '12px', background: theme === 'dark' ? '#374151' : '#f3f4f6', borderRadius: '8px' }}>
                    <div className="print-force-text-muted" style={{ fontSize: '12px', color: textMuted, fontWeight: 600 }}>SARIMA Baseline / RF Adj.</div>
                    <div className="print-force-text-dark" style={{ fontSize: '20px', fontWeight: 700, color: textColor, marginTop: '4px' }}>
                      {result.sarima_baseline_yield_mt_ha}{' '}
                      <span style={{ fontSize: '13px', color: result.rf_climate_adjustment >= 0 ? '#10b981' : '#ef4444' }}>
                        ({result.rf_climate_adjustment >= 0 ? '+' : ''}{result.rf_climate_adjustment})
                      </span>
                    </div>
                  </div>
                  <div className="print-force-gray-bg" style={{ padding: '12px', background: theme === 'dark' ? '#374151' : '#f3f4f6', borderRadius: '8px' }}>
                    <div className="print-force-text-muted" style={{ fontSize: '12px', color: textMuted, fontWeight: 600 }}>Est. Total Harvest ({submittedParams.farmSize} ha)</div>
                    <div className="print-force-text-dark" style={{ fontSize: '26px', fontWeight: 800, color: textColor }}>{result.estimated_total_volume_mt} <span style={{ fontSize: '14px' }}>MT</span></div>
                  </div>
                </div>

                <div className="accuracy-strip" style={{ marginBottom: '16px', display: 'flex', gap: '16px', flexWrap: 'wrap', fontSize: '13px', padding: '10px', background: 'rgba(249, 115, 22, 0.1)', borderRadius: '8px', color: theme === 'dark' ? '#fed7aa' : '#9a3412' }}>
                  <strong>Out-of-Sample Test Accuracy (75/25 Split):</strong>
                  <span>R²: {result.evaluation_metrics.hybrid_r2}</span> |
                  <span>Hybrid RMSE: {result.evaluation_metrics.hybrid_rmse}</span> |
                  <span>SARIMA RMSE: {result.evaluation_metrics.sarima_rmse}</span> |
                  <span>MAE: {result.evaluation_metrics.hybrid_mae}</span>
                </div>

                <div className="forecast-chart" style={{ height: '270px', width: '100%', marginTop: '16px' }}>
                  <h3 style={{ fontSize: '14px', fontWeight: 600, marginBottom: '12px', color: textMuted }}>Quarterly Yield Trajectory (MT/ha)</h3>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={displayChartData} margin={{ top: 5, right: 30, left: 0, bottom: 5 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={borderColor} />
                      <XAxis dataKey="period" tick={{ fill: textMuted, fontSize: 12 }} />
                      <YAxis tick={{ fill: textMuted, fontSize: 12 }} />
                      <Tooltip contentStyle={{ backgroundColor: bgCard, borderColor: borderColor, color: textColor }} />
                      <Legend wrapperStyle={{ paddingTop: '10px' }} />
                      <Line type="monotone" dataKey="actual" stroke={textMuted} strokeWidth={3} name="Actual (PSA Quarterly)" dot={{ r: 4 }} />
                      <Line type="monotone" dataKey="forecast" stroke="#f97316" strokeWidth={3} strokeDasharray="5 5" name="Hybrid SARIMA-RF Forecast" dot={{ r: 5 }} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </div>
            )}

            {/* TAB 2: INTERVENTIONS */}
            {result && (
              <div className={`border-card print-block print-avoid-break print-force-light-bg print-force-border ${activeTab === 'interventions' ? 'screen-block' : 'screen-hidden'}`} style={{ background: bgCard, padding: '20px', borderRadius: '12px', border: `1px solid ${borderColor}`, marginBottom: '20px' }}>
                <h2 style={{ fontSize: '18px', fontWeight: 700, marginBottom: '16px' }}>DA-ACAP Field Recommendations for {activeCropLabel} ({result.target_quarter})</h2>

                {VARIETY_MAP[crop] && (
                  <div className="variety-callout" style={{ marginBottom: '16px', padding: '12px', backgroundColor: 'rgba(249, 115, 22, 0.1)', border: '1px solid #f97316', borderRadius: '8px' }}>
                    <strong style={{ color: theme === 'dark' ? '#fed7aa' : '#9a3412' }}>Recommended PSB/NSIC Varieties: </strong>
                    <span className="print-force-text-dark" style={{ color: textColor }}>{VARIETY_MAP[crop].join(', ')}</span>
                  </div>
                )}

                <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                  {result.recommendations.map((rec, idx) => (
                    <div key={idx} className="print-force-border" style={{ padding: '12px', border: `1px solid ${borderColor}`, borderRadius: '8px' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                        <strong className="print-force-text-dark" style={{ fontSize: '14px', color: rec.severity === 'High' ? '#ef4444' : textColor }}>{rec.trigger}</strong>
                        <span className="print-force-gray-bg" style={{
                          fontSize: '11px',
                          fontWeight: 700,
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: rec.severity === 'High' ? '#fef2f2' : rec.severity === 'Moderate' ? '#fffbeb' : theme === 'dark' ? '#374151' : '#f3f4f6',
                          color: rec.severity === 'High' ? '#ef4444' : rec.severity === 'Moderate' ? '#d97706' : textMuted
                        }}>
                          {rec.severity}
                        </span>
                      </div>
                      <p className="print-force-text-muted" style={{ color: textMuted, lineHeight: '1.4', fontSize: '13px' }}>{rec.action}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* TAB 3: CROP SUITABILITY */}
            {recommendation && (
              <div className={`border-card print-block print-avoid-break print-force-light-bg print-force-border ${activeTab === 'suitability' ? 'screen-block' : 'screen-hidden'}`} style={{ background: bgCard, padding: '20px', borderRadius: '12px', border: `1px solid ${borderColor}` }}>
                <h2 style={{ fontSize: '18px', fontWeight: 700, marginBottom: '6px' }}>Quarterly Crop Suitability Ranking (Q{submittedParams.targetQuarter})</h2>
                <p className="print-force-text-muted" style={{ color: textMuted, marginBottom: '16px', fontSize: '13px' }}>
                  Based on {submittedParams.rainfall} mm rainfall, {submittedParams.tmax}°C max temp, and {submittedParams.rh}% humidity, <strong className="print-force-text-dark" style={{ color: textColor }}>{recommendation[0].crop}</strong> shows the strongest relative yield resilience.
                </p>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '12px' }}>
                  {recommendation.map((item, index) => (
                    <div key={item.cropValue} className="print-force-border" style={{
                      padding: '12px',
                      borderRadius: '8px',
                      border: index === 0 ? '2px solid #f97316' : `1px solid ${borderColor}`,
                      background: index === 0 ? '#e85d04' : 'transparent',
                      color: index === 0 ? '#ffffff' : textColor,
                      WebkitPrintColorAdjust: 'exact',
                      printColorAdjust: 'exact'
                    }}>
                      <div className={index === 0 ? '' : 'print-force-text-muted'} style={{ fontSize: '11px', fontWeight: 700, color: index === 0 ? '#fff7ed' : textMuted, textTransform: 'uppercase', marginBottom: '4px' }}>Rank {index + 1}</div>
                      <div className={index === 0 ? '' : 'print-force-text-dark'} style={{ fontSize: '18px', fontWeight: 800, marginBottom: '4px' }}>{item.crop}</div>
                      <div style={{ fontSize: '13px', fontWeight: 600, color: index === 0 ? '#fff7ed' : '#f97316' }}>
                        {item.health_score}% Relative Yield ({item.projected_yield} MT/ha)
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* OFFICIAL DISCLAIMER */}
            {result && (
              <div className="print-block print-force-gray-bg" style={{ marginTop: '24px', padding: '16px', background: theme === 'dark' ? '#374151' : '#f3f4f6', borderRadius: '8px', fontSize: '11px', color: textMuted, lineHeight: '1.5' }}>
                <strong className="print-force-text-dark" style={{ color: textColor }}>Disclaimer:</strong> This Crop Outlook Decision Support System (DSS) provides predictive agrometeorological projections generated from a Hybrid SARIMA-RF algorithm trained on quarterly PSA and PAGASA datasets for Rizal Province. Yield outcomes are estimates and may vary based on actual farm execution, pest outbreaks, and hyper-local soil conditions. This report should be used in conjunction with official <strong>PAGASA climate bulletins</strong> and <strong>Department of Agriculture (DA-ACAP) advisories</strong>.
              </div>
            )}

          </div>
        </main>
      </div>
    </div>
  );
}