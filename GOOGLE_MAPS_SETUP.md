# Google Maps Platform Configuration Guide for CognitivePath

CognitivePath supports **Google Maps Platform** as the primary outdoor map, nearby places, reverse geocoding, and routing provider, with automatic fallback to **OpenStreetMap / Leaflet / Photon / Nominatim / Wikidata** whenever keys are not set or fail.

> **Important:** Indoor navigation continues to rely strictly on administrator-registered floor plans, landmarks, QR codes, and navigation graphs. Discovering an outdoor bank, hospital, or university via Google Places does **not** automatically enable indoor navigation.

## 1. Enable Required APIs in Google Cloud Console
1. Open [Google Cloud Console](https://console.cloud.google.com/) and select or create a project.
2. Enable **Billing** on the project (required by Google Maps Platform; monthly free tier applies).
3. Under **APIs & Services → Library**, enable:
   - **Maps JavaScript API** (interactive outdoor maps)
   - **Places API (New)** (nearby places & destination search)
   - **Geocoding API** (reverse geocoding coordinates → readable locality/address)
   - **Routes API** (optional outdoor walking/driving directions)

## 2. Create Two Separate Restricted API Keys
Never reuse one unrestricted key across browser and server.

### A. Browser Key — `GOOGLE_MAPS_API_KEY`
- **Application restriction:** Websites (HTTP referrers)
  - Local dev: `http://127.0.0.1:5000/*`, `http://localhost:5000/*`
  - Production: `https://your-domain.com/*`
- **API restriction:** `Maps JavaScript API` only.

### B. Server Key — `GOOGLE_PLACES_API_KEY`
- **Application restriction:** IP addresses (your server's public outbound IP; omit only for local development if IP changes frequently, and set strict daily quotas).
- **API restriction:** `Places API (New)`, `Geocoding API`, and `Routes API`.
- Optional: create a dedicated `GOOGLE_ROUTES_API_KEY` restricted to `Routes API`.

## 3. Configure Billing Budgets & Daily Quotas
Under **APIs & Services → Quotas** and **Billing → Budgets & alerts**:
- Set daily request caps on Places API (New), Geocoding API, and Maps JavaScript API to prevent unexpected charges.
- Configure email budget alerts (e.g., 50%, 80%, 100%).

## 4. Set Environment Variables
### Option A: `.env` file (recommended for local dev)
Copy `.env.example` to `.env` in the project root and paste your real keys:
```env
GOOGLE_MAPS_API_KEY=your_browser_restricted_key
GOOGLE_PLACES_API_KEY=your_server_restricted_key
```
Add `.env` to `.gitignore` so keys are never committed.

### Option B: Windows PowerShell session
```powershell
$env:GOOGLE_MAPS_API_KEY="your_browser_restricted_key"
$env:GOOGLE_PLACES_API_KEY="your_server_restricted_key"
python app.py
```

## 5. Verify Configuration (Without Exposing Keys)
Open `http://127.0.0.1:5000/api/geo/status` — it returns only booleans:
```json
{
  "google_maps_js_configured": true,
  "google_places_configured": true,
  "google_routes_configured": true,
  "fallback_provider": "OpenStreetMap (Overpass / Photon / Nominatim / Wikidata) + Leaflet"
}
```
Restart Flask after changing environment variables.
