# CognitivePath — Production Deployment Guide & Checklist

## 1. Required Environment Variables
Copy `.env.example` to `.env` (never commit `.env` to Git) and configure:

| Variable | Required in Prod | Description |
| --- | --- | --- |
| `COGNITIVEPATH_SECRET_KEY` | **Yes** | Strong random hex key for Flask sessions & CSRF tokens. Generate with `python -c "import secrets; print(secrets.token_hex(32))"`. |
| `COGNITIVEPATH_SECURE_COOKIES` | **Yes (`1`)** | Marks session cookies `Secure` (HTTPS only) and enables HSTS header. Keep `0` only on plain `http://localhost`. |
| `COGNITIVEPATH_SEED_DEMO` | **Yes (`0`)** | Set to `0` so production databases do not seed demo buildings/users. |
| `COGNITIVEPATH_DB_PATH` | Recommended | Persistent path outside temporary/ephemeral containers (e.g. `/var/lib/cognitivepath/cognitivepath.db`). |
| `FLASK_DEBUG` | **Yes (`0`)** | Never enable debug mode in production. Default is now `0`. |
| `FLASK_HOST` / `FLASK_PORT` | Optional | Used only when running `python app.py` directly. |
| `GOOGLE_MAPS_API_KEY` | Optional | HTTP-referrer-restricted browser key (Maps JavaScript API only). Leave blank to use automatic Leaflet/OSM fallback. |
| `GOOGLE_PLACES_API_KEY` | Optional | IP-restricted server-side key (Places API New + Geocoding API + Routes API). Never exposed to browser JS. |
| `GOOGLE_ROUTES_API_KEY` | Optional | Optional separate server-side key for Google Routes API (defaults to `GOOGLE_PLACES_API_KEY`). |

## 2. Installing Dependencies
```bash
python -m venv .venv
source .venv/bin/activate       # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt
# Install a production WSGI server for your OS:
pip install gunicorn            # Linux / macOS
# pip install waitress          # Windows
```

Optional computer vision extras:
- **OCR for signage**: install OS `tesseract-ocr` binary + `pip install pytesseract>=0.3.10`.
- **Trained object detection**: `pip install onnxruntime` or `ultralytics`.

## 3. Running Behind a WSGI Server
Do **not** use Flask's built-in development server in production.

- **Linux / macOS (Gunicorn)**:
  ```bash
  gunicorn -w 2 --timeout 60 -b 127.0.0.1:8000 wsgi:app
  ```
- **Windows (Waitress)**:
  ```powershell
  waitress-serve --listen=127.0.0.1:8000 wsgi:app
  ```

> **Note on SQLite concurrency:** Keep worker count modest (1–2 workers) when using SQLite, and place the database file on local persistent SSD storage (never network NFS).

## 4. HTTPS & Reverse Proxy (Required for GPS & Camera)
Browsers **block** Geolocation (`navigator.geolocation`) and Camera (`navigator.mediaDevices.getUserMedia`) on non-localhost HTTP origins. HTTPS is mandatory for production.

Example Nginx site block (terminate TLS with Certbot / Let's Encrypt):
```nginx
server {
    listen 80;
    server_name your-domain.example;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name your-domain.example;

    ssl_certificate     /etc/letsencrypt/live/your-domain.example/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/your-domain.example/privkey.pem;

    client_max_body_size 6M;

    location /static/ {
        alias /path/to/cognitivepath/static/;
        expires 7d;
        add_header Cache-Control "public, must-revalidate";
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## 5. SQLite Persistence, Backups & Rollback
1. **Persistent volumes:** Back up both `COGNITIVEPATH_DB_PATH` and uploaded files (`static/maps/`, `static/images/landmarks/`).
2. **Safe online backup** (never copy a live DB mid-write with plain `cp`):
   ```bash
   python -c "import sqlite3; src=sqlite3.connect('database/cognitivepath.db'); dst=sqlite3.connect('backups/cognitivepath_$(date +%Y%m%d_%H%M%S).db'); src.backup(dst); dst.close(); src.close()"
   ```
3. **Rollback procedure:**
   - Stop the WSGI service (`systemctl stop cognitivepath` or stop `waitress`).
   - Restore the previous verified `.db` backup file and matching code commit/tag.
   - Restart the WSGI service and run the smoke check (`GET /`, `GET /api/geo/status`, login, `/buildings`).

## 6. Pre-Deployment Security & Quality Checklist
- [ ] `.env` created on server with unique `COGNITIVEPATH_SECRET_KEY` (not committed to Git).
- [ ] `COGNITIVEPATH_SECURE_COOKIES=1`, `COGNITIVEPATH_SEED_DEMO=0`, `FLASK_DEBUG=0`.
- [ ] Real admin account created and default/demo accounts removed or disabled before public launch.
- [ ] Genuine buildings, floor plans, rooms, navigation graphs, and QR markers uploaded & validated in `/admin`.
- [ ] HTTPS active with valid certificate; GPS and Camera prompts tested on mobile and desktop.
- [ ] Automated backup cron / scheduled task configured for SQLite + `static/maps/` + `static/images/landmarks/`.
- [ ] Optional: configure login rate limiting at the reverse proxy (`limit_req_zone` on `/api/auth/login` and `/api/auth/register`).
- [ ] Optional: add real Google Maps / Places API keys with strict referrer/IP restrictions and billing caps.
