# SDZ Foods Products — AI Customer Care & Order Booking Executive

Real-time bidirectional AI Calling Executive (Incoming & Outgoing) for **SDZ Foods Products — Bakery & Customer Care**, powered by **Google Gemini Live API (native audio)**, **Plivo Voice Streaming**, **Python FastAPI**, **PostgreSQL**, **Redis**, and a **React + TypeScript Admin Console**.

> **Note:** Preloaded bakery products (`SDZ-CAK-*`, `SDZ-COK-*`, `SDZ-BRD-*`, `SDZ-RSK-*`, `SDZ-PUF-*`, `SDZ-HMP-*`, `is_demo_data=true`) are editable demo catalog entries for immediate testing and customization. Update the **Product Catalogue** tab in the Admin Dashboard with your approved bakery price list and pack weights. External credentials (`GEMINI_API_KEY`, Plivo India KYC & DID, Meta WhatsApp Cloud API, MSG91 DLT SMS) must be supplied in `.env` for live calls and notifications.

---

## Implemented Architecture

1. **Incoming & Outgoing Phone Call Flow (`backend/app/api/plivo.py`, `backend/app/voice/call_bridge.py`)**
   - **Incoming Calls:** Plivo invokes `POST /api/plivo/answer` (verified via `X-Plivo-Signature-V3` + idempotency tracking) and connects bidirectional audio to Gemini Live.
   - **Outgoing Calls:** Admin initiates an outgoing call from Dashboard (**Make Outgoing Call** / `POST /api/admin/calls/outbound` or **Call via AI** on any enquiry/callback) → backend calls Plivo `calls.create` (`ring_url` `/api/plivo/ring`, `answer_url` `/api/plivo/outbound-answer`, `hangup_url` `/api/plivo/hangup`) → when customer answers, Gemini Live greets specifically for that outgoing purpose.
   - FastAPI returns Plivo `<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-l16;rate=16000">` XML connecting to `WS /api/plivo/ws/stream` (or graceful `<Speak>` fallback if Gemini is unconfigured).
   - **Audio Engineering (`backend/app/audio/dsp.py`, `jitter.py`)**:
     - Supports both `audio/x-l16;rate=16000` (wideband 16kHz PCM16 LE) and `audio/x-mulaw;rate=8000` (ITU-T G.711 μ-law).
     - Stateful Kaiser-windowed polyphase FIR resampling (`24kHz → 16kHz`, `24kHz → 8kHz`, `8kHz → 16kHz`) prevents chunk-boundary clicks.
     - `OutboundAudioPacer` frames 40ms packets, handles `clearAudio` instant barge-in flushing, and supports `checkpoint`/`playedStream` sync before live transfers or call hangup.
   - **Gemini Live Engine (`backend/app/voice/gemini_live.py`, `prompts.py`)**:
     - Uses official `google-genai` SDK (`client.aio.live.connect`, `v1beta`, `gemini-4-live` default with fallback candidates).
     - Natural Hindi, Hinglish, and English voice executive persona, barge-in interruption handling, sliding-window context compression, `GoAway` session resumption, and live function calling.

2. **Database-Grounded Bakery Tools & Always-Note Fallback (`backend/app/tools/store_tools.py`, `backend/app/services/catalogue.py`)**
   - `get_company_information`, `search_products`, `get_product_details`, `check_stock`, `calculate_order_total`, `create_customer_order`, `note_customer_request`, `create_wholesale_enquiry`, `log_customer_complaint`, `request_manager_callback`, `transfer_to_manager`, `send_customer_whatsapp_summary`, and `end_call`.
   - Approved bakery catalog lookup (Cakes & Pastries, Cookies & Biscuits, Breads/Pav/Buns, Rusk & Khari, Puffs/Patties/Muffins, Festive Gift Hampers & Bulk Boxes) computes verified totals without guessing.
   - **Always Note Any Request (Even Outside Catalogue):** Whenever a customer asks for a custom item, flavour, cake weight, or request NOT listed in the catalogue, `note_customer_request` (plus post-call fallback capture in `summary_service.py`) saves their full details and alerts the owner.

3. **Human Escalation & Owner Notifications (`backend/app/services/plivo_service.py`, `notifications.py`)**
   - Live Plivo call transfer (`client.calls.transfer` → `<Dial>` manager phone) or automatic callback scheduling.
   - WhatsApp Business Cloud API (`v21.0`) and India DLT SMS (`MSG91 Flow v5` / Plivo SMS) with persistent delivery queue (`notification_deliveries`). Missing credentials stay cleanly in `pending` status.

4. **Admin Console (`frontend/`)**
   - Built React + TypeScript dashboard served cleanly by FastAPI:
     - Overview KPIs (Incoming Calls, Order Bookings, Wholesale Leads, Customer Complaints)
     - Calls & Transcripts timeline (filtered by Order Bookings, Wholesale, Complaints, Product Inquiries)
     - Orders, Wholesale Leads (`SDZ-10001+`), Complaints, Team Callbacks & Notification Queue
     - Editable Product Catalogue & Approved Price List CRUD
     - AI Executive Voice, Opening Greeting (`[COMPANY NAME]`), & Team Settings
     - Telephony Setup & Plivo-Protocol Audio Diagnostic Console

---

## Quick Start (Local Development)

### 1. Configure Environment
```bash
cd smart-dukaan
cp .env.example .env
# Add GEMINI_API_KEY, and optionally PLIVO_AUTH_ID, PLIVO_AUTH_TOKEN, etc.
```

### 2. Run Backend + Admin Dashboard
```bash
cd backend
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Build React Admin Console
cd ../frontend && npm install && npm run build && cd ../backend

# Start FastAPI server
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ws-ping-interval 20 --ws-ping-timeout 20
```
Open **http://localhost:8000** and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD` from `.env` (default `admin` / `SmartDukaan@2026`).

### 3. Production Docker Deployment (PostgreSQL + Redis + FastAPI)
```bash
cp .env.example .env
docker compose up --build -d
```

### 4. Run Automated Tests
```bash
cd backend
.venv/bin/pytest -v
```

See [COMPLIANCE_AND_SETUP.md](COMPLIANCE_AND_SETUP.md) for Plivo India KYC, TRAI number series, Media Anchoring (`4590`), and the final telephone acceptance test.
