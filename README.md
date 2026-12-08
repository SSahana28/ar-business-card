# AR Business Card — Dynamic WebAR & QR Networking System

An Augmented Reality-based interactive digital business card platform built with **Python Flask**, **SQLite**, **Pillow + QRCode**, and a **WebAR Camera + 3D Spatial Card** frontend.

## Implemented Features
- **Dynamic User Registration & Card Builder (`/studio`)**: Card owners sign up, create/edit/delete multiple digital business cards, upload profile photos & intro videos, add portfolio projects, and choose from 4 visual themes.
- **Unique Card ID & Printable AR Marker Card (`/api/cards/<id>/printable.png`)**: Automatically assigns sequential IDs (`AR101`, `AR102`, `AR103`, `AR104`...) and generates high-resolution printable PNG cards featuring corner AR fiducial markers and a scannable QR code.
- **Live WebAR Camera Scanner (`/scanner`)**: Real-time camera QR/card recognition projecting a floating 3D spatial AR card overlay, plus fallback modes:
  - Upload a card/QR image
  - Manual Card ID lookup (`AR101`, `AR102`, `AR103`)
  - Offline `localStorage` fallback cache
- **Interactive 3D Card Viewer (`/card/<id>`)**: 3D perspective card with Call, Email, Google Maps, Website, LinkedIn, GitHub, Instagram, Intro Video, Portfolio links, and one-tap **Save Contact (`.vcf`)**.
- **Scan & Click Analytics Dashboard**: Tracks scans, views, traffic sources (`ar_camera`, `qr`, `manual_id`, `direct`), and per-button click counts.

## Demo Account & Pre-seeded Cards
- **Demo Owner Account:** `demo@arcard.local` / `demo1234` (one-click sign-in button in `/studio`)
- **Pre-seeded Cards:** `AR101` (Rahul Kumar), `AR102` (Priya Sharma), `AR103` (Kiran Rao)

## Run Locally
```powershell
.venv\Scripts\python.exe app.py
```
Then open `http://127.0.0.1:5050` in your browser.
