import React, { useState, useEffect } from 'react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from 'recharts';

const API_BASE = 'http://localhost:8000';

const CROP_OPTIONS = [
  { value: 'Cassava, fresh tubers', label: 'Cassava (Kamoteng Kahoy)', shortName: 'Cassava' },
  { value: 'Banana [Saba]', label: 'Banana (Saba)', shortName: 'Banana [Saba]' },
  { value: 'Camote [Sweet potato]', label: 'Camote (Sweet Potato)', shortName: 'Camote' }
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
      return window.localStorage.getItem('crop-outlook-theme') === 'dark' ? 'dark' : 'light';
    } catch {
      return 'light';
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

  // Results
  const [result, setResult] = useState(null);
  const [recommendation, setRecommendation] = useState(null);
  const [submittedParams, setSubmittedParams] = useState({
    targetQuarter: 1,
    rainfall: '450',
    tmax: '31.5',
    tmin: '22.0',
    rh: '84',
    location: '',
    timestamp: ''
  });

  // System States
  const [isLoading, setIsLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [historicalData, setHistoricalData] = useState([]);

  // Navigation State
  const [activeTab, setActiveTab] = useState('overview');

  useEffect(() => {
    try {
      window.localStorage.setItem('crop-outlook-theme', theme);
    } catch {}
    document.body.style.backgroundColor = theme === 'dark' ? '#111827' : '#f9fafb';
    document.body.style.color = theme === 'dark' ? '#f3f4f6' : '#111827';
  }, [theme]);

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

  const handleCropChange = (e) => {
    setCrop(e.target.value);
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

  const bgCard = theme === 'dark' ? '#1f2937' : '#ffffff';
  const borderColor = theme === 'dark' ? '#374151' : '#e5e7eb';
  const textColor = theme === 'dark' ? '#f3f4f6' : '#111827';
  const textMuted = theme === 'dark' ? '#9ca3af' : '#6b7280';

  const activeCropLabel = CROP_OPTIONS.find((c) => c.value === crop)?.shortName || crop;

  return (
    <div style={{ height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden', fontFamily: 'system-ui, sans-serif' }}>
      <style>{`
        * { box-sizing: border-box; margin: 0; padding: 0; }
        
        ::-webkit-scrollbar { width: 8px; height: 8px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 4px; }
        
        @media screen {
          .screen-hidden { display: none !important; }
          .screen-inline { display: inline !important; }
          .screen-block { display: block !important; }
        }

        @media print {
          @page { margin: 10mm; size: portrait; } 
          body { 
            padding: 0 !important; 
            background: white !important; 
            color: black !important;
            height: auto !important;
            overflow: visible !important;
            font-size: 11px !important;
            -webkit-print-color-adjust: exact; 
            print-color-adjust: exact;
          }
          .print-hidden { display: none !important; }
          .print-inline { display: inline !important; }
          .print-block { display: block !important; margin-bottom: 12px !important; }
          .print-avoid-break { page-break-inside: avoid; }
          .print-force-light-bg { background: #ffffff !important; color: #111827 !important; }
          .print-force-gray-bg { background: #f3f4f6 !important; color: #111827 !important; }
          .print-force-border { border: 1px solid #d1d5db !important; }
          .print-force-text-dark { color: #111827 !important; }
          .print-force-text-muted { color: #6b7280 !important; }
          .border-card { 
            border: 1px solid #d1d5db !important; 
            padding: 12px !important; 
            border-radius: 6px !important; 
            margin-bottom: 12px !important;
            box-shadow: none !important;
            background: #ffffff !important;
          }
          h2 { font-size: 14px !important; margin-bottom: 8px !important; color: #111827 !important; }
          p, span, div { line-height: 1.3 !important; }
        }

        .input-field {
          width: 100%; padding: 8px 12px; border: 1px solid ${borderColor}; border-radius: 6px;
          background: ${theme === 'dark' ? '#374151' : '#f9fafb'};
          color: ${textColor}; margin-top: 4px;
        }
        
        .tab-btn {
          padding: 8px 16px; font-weight: 600; font-size: 14px; border-bottom: 2px solid transparent;
          background: none; border-top: none; border-left: none; border-right: none;
          color: ${textMuted}; cursor: pointer; transition: all 0.2s;
        }
        .tab-btn.active { color: #10b981; border-bottom-color: #10b981; }
        .tab-btn:hover:not(.active) { color: ${textColor}; }
      `}</style>

      {/* HEADER */}
      <header className="print-force-light-bg print-force-border" style={{ flex: 'none', display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '16px 24px', backgroundColor: bgCard, borderBottom: `1px solid ${borderColor}` }}>
        <div>
          <div style={{ fontSize: '11px', fontWeight: 700, color: '#10b981', letterSpacing: '0.05em', textTransform: 'uppercase' }}>Rizal Agriculture — Quarterly Hybrid SARIMA-RF DSS</div>
          <h1 className="print-force-text-dark" style={{ fontSize: '20px', fontWeight: 800, margin: '4px 0' }}>
            Crop Yield Prediction and Recommendation <span className="print-hidden">Dashboard</span><span className="screen-hidden print-inline">Report</span>
          </h1>

          <div className="print-force-text-muted" style={{ fontSize: '13px', color: textMuted, display: 'flex', gap: '16px', flexWrap: 'wrap', marginTop: '4px' }}>
            {submittedParams.location && (
              <span>Farm Location: <strong className="print-force-text-dark" style={{ color: textColor }}>{submittedParams.location}</strong></span>
            )}
            {submittedParams.timestamp && (
              <span>Generated on: <strong className="print-force-text-dark" style={{ color: textColor }}>{submittedParams.timestamp}</strong></span>
            )}
          </div>
        </div>

        <div className="print-hidden" style={{ display: 'flex', gap: '12px' }}>
          <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} style={{ padding: '8px', borderRadius: '6px', border: `1px solid ${borderColor}`, background: 'transparent', color: textColor, cursor: 'pointer' }}>
            {theme === 'dark' ? '☀️ Light' : '🌙 Dark'}
          </button>

          <button
            onClick={handlePrint}
            disabled={!result}
            style={{
              padding: '8px 16px',
              borderRadius: '6px',
              border: 'none',
              background: result ? '#10b981' : '#9ca3af',
              color: 'white',
              fontWeight: 600,
              cursor: result ? 'pointer' : 'not-allowed',
              opacity: result ? 1 : 0.6
            }}
          >
            Export Report
          </button>
        </div>
      </header>

      {/* DASHBOARD BODY */}
      <div style={{ flex: 1, display: 'flex', overflow: 'hidden' }}>

        {/* SIDEBAR INPUTS */}
        <aside className="print-hidden" style={{ width: '330px', flex: 'none', backgroundColor: bgCard, borderRight: `1px solid ${borderColor}`, padding: '20px 24px', overflowY: 'auto' }}>
          <h2 style={{ fontSize: '18px', fontWeight: 700, marginBottom: '16px' }}>Simulation Inputs</h2>

          <div style={{ marginBottom: '14px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Target Crop</label>
            <select className="input-field" value={crop} onChange={handleCropChange}>
              {CROP_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>{opt.label}</option>
              ))}
            </select>
          </div>

          <div style={{ marginBottom: '14px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Target Forecast Quarter</label>
            <select className="input-field" value={targetQuarter} onChange={(e) => setTargetQuarter(Number(e.target.value))}>
              <option value={1}>Q1 (Jan – Mar | Amihan / Dry)</option>
              <option value={2}>Q2 (Apr – Jun | Summer / Transition)</option>
              <option value={3}>Q3 (Jul – Sep | Habagat / Wet)</option>
              <option value={4}>Q4 (Oct – Dec | Late Wet / Amihan)</option>
            </select>
          </div>

          <div style={{ marginBottom: '14px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Farm Name / Location</label>
            <input type="text" placeholder="e.g. Brgy. Ampid, San Mateo" className="input-field" value={location} onChange={(e) => setLocation(e.target.value)} />
          </div>

          <div style={{ marginBottom: '14px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Farm Area (Hectares)</label>
            <input type="number" step="0.1" className="input-field" value={farmSize} onChange={handleLimitedInput(setFarmSize, 6)} />
          </div>

          {/* RAINFALL INPUT */}
          <div style={{ marginBottom: '14px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Quarterly Rainfall (mm)</label>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '4px' }}>
              <input type="range" min="50" max="2500" step="10" value={Number(rainfall) || 0} onChange={handleLimitedInput(setRainfall, 4)} style={{ flex: 1 }} />
              <input type="number" className="input-field" value={rainfall} onChange={handleLimitedInput(setRainfall, 4)} style={{ width: '80px', marginTop: 0 }} />
            </div>
            <div style={{ fontSize: '11px', color: textMuted, marginTop: '4px', lineHeight: '1.35' }}>
              <strong>Tip:</strong> Rizal quarterly normals range from ~190 mm (Q1) to ~1,150 mm (Q3).
            </div>
          </div>

          {/* TMAX & TMIN INPUTS */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px', marginBottom: '14px' }}>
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
          <div style={{ marginBottom: '18px' }}>
            <label style={{ fontSize: '13px', fontWeight: 600 }}>Relative Humidity (%)</label>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '4px' }}>
              <input type="range" min="50" max="100" step="1" value={Number(rh) || 0} onChange={handleLimitedInput(setRh, 3)} style={{ flex: 1 }} />
              <input type="number" className="input-field" value={rh} onChange={handleLimitedInput(setRh, 3)} style={{ width: '80px', marginTop: 0 }} />
            </div>
          </div>

          {errorMsg && <div style={{ color: '#ef4444', fontSize: '13px', marginBottom: '12px', padding: '8px', background: '#fef2f2', borderRadius: '6px' }}>{errorMsg}</div>}

          <button onClick={handleForecast} disabled={isLoading} style={{ width: '100%', padding: '12px', borderRadius: '6px', border: 'none', background: isLoading ? '#9ca3af' : '#10b981', color: 'white', fontWeight: 700, cursor: isLoading ? 'not-allowed' : 'pointer' }}>
            {isLoading ? 'Running Hybrid Model...' : 'Run Quarterly Forecast'}
          </button>
        </aside>

        {/* MAIN CONTENT AREA */}
        <main className="print-force-light-bg" style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: '24px', overflow: 'hidden', position: 'relative' }}>

          {/* TABS NAVIGATION */}
          <nav className="print-hidden" style={{ flex: 'none', display: 'flex', gap: '16px', borderBottom: `1px solid ${borderColor}`, marginBottom: '20px' }}>
            <button className={`tab-btn ${activeTab === 'overview' ? 'active' : ''}`} onClick={() => setActiveTab('overview')}>
              Forecast & Metrics
            </button>
            <button className={`tab-btn ${activeTab === 'interventions' ? 'active' : ''}`} onClick={() => setActiveTab('interventions')}>
              Agronomic Interventions
            </button>
            <button className={`tab-btn ${activeTab === 'suitability' ? 'active' : ''}`} onClick={() => setActiveTab('suitability')}>
              Crop Suitability
            </button>
          </nav>

          <div style={{ flex: 1, overflowY: 'auto', paddingRight: '8px' }}>

            {!result && !isLoading && (
              <div className="print-hidden" style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: textMuted }}>
                Configure quarterly agro-climatic inputs on the left panel and click "Run Quarterly Forecast".
              </div>
            )}

            {/* TAB 1: OVERVIEW */}
            {result && (
              <div className={`border-card print-block print-avoid-break print-force-light-bg print-force-border ${activeTab === 'overview' ? 'screen-block' : 'screen-hidden'}`} style={{ background: bgCard, padding: '20px', borderRadius: '12px', border: `1px solid ${borderColor}`, marginBottom: '20px' }}>

                <h2 style={{ fontSize: '18px', fontWeight: 700, marginBottom: '16px' }}>
                  Yield Forecast for <span style={{ color: '#10b981', padding: '2px 8px', background: 'rgba(16,185,129,0.1)', borderRadius: '4px' }}>{activeCropLabel}</span> ({result.target_quarter})
                </h2>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '14px', marginBottom: '16px' }}>
                  <div className="print-force-gray-bg" style={{ padding: '12px', background: theme === 'dark' ? '#374151' : '#f3f4f6', borderRadius: '8px' }}>
                    <div className="print-force-text-muted" style={{ fontSize: '12px', color: textMuted, fontWeight: 600 }}>Hybrid Yield (MT/ha)</div>
                    <div style={{ fontSize: '26px', fontWeight: 800, color: '#10b981' }}>{result.hybrid_forecast_yield_mt_ha}</div>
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
                    <div className="print-force-text-muted" style={{ fontSize: '12px', color: textMuted, fontWeight: 600 }}>Est. Total Harvest ({farmSize} ha)</div>
                    <div className="print-force-text-dark" style={{ fontSize: '26px', fontWeight: 800, color: textColor }}>{result.estimated_total_volume_mt} <span style={{ fontSize: '14px' }}>MT</span></div>
                  </div>
                </div>

                <div className="print-hidden" style={{ marginBottom: '16px', display: 'flex', gap: '16px', flexWrap: 'wrap', fontSize: '13px', padding: '10px', background: 'rgba(16, 185, 129, 0.1)', borderRadius: '8px', color: theme === 'dark' ? '#a7f3d0' : '#065f46' }}>
                  <strong>Out-of-Sample Test Accuracy (75/25 Split):</strong>
                  <span>R²: {result.evaluation_metrics.hybrid_r2}</span> |
                  <span>Hybrid RMSE: {result.evaluation_metrics.hybrid_rmse}</span> |
                  <span>SARIMA RMSE: {result.evaluation_metrics.sarima_rmse}</span> |
                  <span>MAE: {result.evaluation_metrics.hybrid_mae}</span>
                </div>

                <div className="print-hidden" style={{ height: '270px', width: '100%', marginTop: '16px' }}>
                  <h3 style={{ fontSize: '14px', fontWeight: 600, marginBottom: '12px', color: textMuted }}>Quarterly Yield Trajectory (MT/ha)</h3>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={displayChartData} margin={{ top: 5, right: 30, left: 0, bottom: 5 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={borderColor} />
                      <XAxis dataKey="period" tick={{ fill: textMuted, fontSize: 12 }} />
                      <YAxis tick={{ fill: textMuted, fontSize: 12 }} />
                      <Tooltip contentStyle={{ backgroundColor: bgCard, borderColor: borderColor, color: textColor }} />
                      <Legend wrapperStyle={{ paddingTop: '10px' }} />
                      <Line type="monotone" dataKey="actual" stroke={textMuted} strokeWidth={3} name="Actual (PSA Quarterly)" dot={{ r: 4 }} />
                      <Line type="monotone" dataKey="forecast" stroke="#10b981" strokeWidth={3} strokeDasharray="5 5" name="Hybrid SARIMA-RF Forecast" dot={{ r: 5 }} />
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
                  <div style={{ marginBottom: '16px', padding: '12px', backgroundColor: 'rgba(16, 185, 129, 0.1)', border: '1px solid #10b981', borderRadius: '8px' }}>
                    <strong style={{ color: theme === 'dark' ? '#a7f3d0' : '#065f46' }}>Recommended PSB/NSIC Varieties: </strong>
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
                      border: index === 0 ? '2px solid #059669' : `1px solid ${borderColor}`,
                      background: index === 0 ? '#10b981' : 'transparent',
                      color: index === 0 ? '#ffffff' : textColor,
                      WebkitPrintColorAdjust: 'exact',
                      printColorAdjust: 'exact'
                    }}>
                      <div className={index === 0 ? '' : 'print-force-text-muted'} style={{ fontSize: '11px', fontWeight: 700, color: index === 0 ? '#ecfdf5' : textMuted, textTransform: 'uppercase', marginBottom: '4px' }}>Rank {index + 1}</div>
                      <div className={index === 0 ? '' : 'print-force-text-dark'} style={{ fontSize: '18px', fontWeight: 800, marginBottom: '4px' }}>{item.crop}</div>
                      <div style={{ fontSize: '13px', fontWeight: 600, color: index === 0 ? '#ecfdf5' : '#10b981' }}>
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