# CognitivePath

**Navigate Indoors. Independently. Confidently.**  
*B.Tech Community Service Project — AI-Assisted Indoor Navigation for Cognitive Accessibility*

CognitivePath is a full-stack, responsive web application built with **Flask**, **SQLite**, **OpenCV**, **Dijkstra's Algorithm**, **Interactive SVG Indoor Maps**, **Browser Geolocation API**, and **Web Speech API**.

---

## Project Architecture

```text
CognitivePath/
├── app.py                     # Flask app factory, CSRF guard, page routes & error handlers
├── config.py                  # Configuration, upload limits, defaults
├── requirements.txt           # Core & optional CV/OCR dependencies
├── database/
│   ├── schema.sql             # 9 required SQLite tables + user_favorites & indexes
│   └── database.py            # Connection helper & clearly labelled demo seed data
├── models/
│   ├── user.py                # User lookup, creation, preferences
│   ├── building.py            # Buildings, floors, rooms, search, favourites
│   ├── landmark.py            # Landmarks queries
│   └── navigation.py          # Graph, floor map payload, settings
├── services/
│   ├── location_service.py    # Haversine outdoor GPS evaluation (never fakes indoor location)
│   ├── route_service.py       # Dijkstra shortest, accessible, multi-floor & alternative routing
│   ├── landmark_service.py    # OpenCV QR decoding, ORB photo matching, optional Tesseract OCR
│   └── analytics_service.py   # Real SQLite session metrics & charts
├── routes/
│   ├── helpers.py             # Auth decorators, CSRF verification, safe file uploads
│   ├── auth.py                # /api/auth/*
│   ├── buildings.py           # /api/buildings/*, /api/floors/*, /api/rooms, /api/favorites
│   ├── locations.py           # /api/locations/gps, /api/landmarks/*
│   ├── navigation.py          # /api/navigation/route, /api/navigation/sessions/*
│   ├── history.py             # /api/history, /api/analytics
│   └── admin.py               # /api/admin/* (protected administrator CRUD & validation)
├── static/
│   ├── css/styles.css         # Architectural design system (#F4F0E8, #24364B, #1F756D, #E9A36B)
│   ├── js/app.js              # Shared CSRF fetch wrapper, toast, local position helpers
│   ├── js/dashboard.js        # GPS detection, manual start/dest, search, favourites
│   ├── js/map.js              # Reusable SVG indoor floor plan renderer (zoom/pan/click)
│   ├── js/navigation.js       # Routing, multi-floor switch, camera scan, Web Speech API
│   ├── js/admin.js            # Admin studio with interactive node coordinate picker
│   ├── maps/                  # Uploaded calibrated floor plan images
│   └── images/landmarks/      # Uploaded landmark reference photos for ORB matching
├── templates/                 # index, login, register, dashboard, navigation, history, admin
└── tests/
    └── test_cognitivepath.py  # Automated end-to-end test suite
```

---

## Quick Start (Windows PowerShell)

### 1. Install dependencies
All core libraries (`Flask`, `Werkzeug`, `opencv-python`, `numpy`, `Pillow`) are listed in `requirements.txt`:

```powershell
python -m pip install -r requirements.txt
```

### 2. Run the application
```powershell
python app.py
```

Open your browser to: **http://127.0.0.1:5000**

*(The SQLite database `database/cognitivepath.db` is created and seeded automatically on first launch with clearly labelled demonstration buildings.)*

### 3. Run the automated test suite
```powershell
python -m unittest discover -s tests -v
```

---

## Seeded Demonstration Accounts

| Role | Email | Password |
|------|-------|----------|
| Standard User | `student@cognitivepath.demo` | `Student@12345` |
| Administrator | `admin@cognitivepath.demo` | `Admin@12345` |

---

## Honest Computer Vision & Positioning Capabilities

- **Browser Geolocation API (Outdoor Only)**: Displays real latitude, longitude, accuracy, and distance to configured buildings. Explicitly states that GPS cannot pinpoint an exact indoor room, corridor, or floor.
- **Indoor Location Fallbacks**: Labels every position source accurately (`GPS Detected`, `Camera Landmark Identified`, `Manually Selected`, `Indoor Location Unavailable`).
- **OpenCV QR Code Detection**: Ready out of the box (`cv2.QRCodeDetector`) for registered QR codes such as `CP:ACAD:F0:RECEPTION` or `CP:ACAD:F0:LIBRARY`.
- **OpenCV ORB Visual Feature Matching**: Ready out of the box whenever an Admin uploads a reference photo for a landmark in the **Admin Dashboard → Landmarks & QR**.
- **Optional Tesseract Text OCR**: If you want live text extraction from printed door signs:
  1. Install **Tesseract OCR** on your OS (e.g., Windows installer into `C:\Program Files\Tesseract-OCR\tesseract.exe`).
  2. Install the Python wrapper:
     ```powershell
     python -m pip install pytesseract
     ```
  3. Optionally configure `tesseract_cmd` inside **Admin Dashboard → Settings & CV Status**.
- **Optional Trained Object-Detection Model**: If you train a custom sign/landmark ONNX or YOLO model, place its file path inside `cv_model_path` in **Admin Dashboard → Settings & CV Status**.
- **Secure Context Notice**: Browser camera (`getUserMedia`) and geolocation APIs require **HTTPS** in deployment (or `localhost` / `127.0.0.1` for local development).

---

## Keyboard Shortcuts (Navigation Screen)

- `N` — Next step (with voice readout)
- `P` — Previous step
- `R` — Repeat current instruction
- `M` — Mute / unmute voice guidance
