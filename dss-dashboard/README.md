# Crop Outlook Dashboard

The React/Vite dashboard talks to the FastAPI service described in the
repository-root `README.md`. Run `npm install` once, then `npm run dev`. Configure
`VITE_API_BASE` at build time when the backend is not at
`http://localhost:8000`.

The default view loads the live/seasonal outlook and server-ranked crop yields.
Choose **What-If Scenario** to enter rainfall, temperatures, humidity, and soil
moisture manually; this submits a separate scenario request and leaves the live
outlook untouched. Demo-fallback and partial-provider states are labeled in the
dashboard.
