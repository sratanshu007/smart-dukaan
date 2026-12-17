# Deific Digital — AI Business Inquiry Voice Assistant

Real-time bidirectional AI Voice Assistant for **Deific Digital (Applications & Business Automation)**, powered by **Google Gemini Live API (native audio)**, **Plivo Voice Streaming**, **Python FastAPI**, **PostgreSQL**, **Redis**, and a **React + TypeScript Admin Console**.

> **Note:** Preloaded software & automation offerings (`DD-*`, `is_demo_data=true`) are verified reference capabilities without unverified pricing/timelines. External credentials (`GEMINI_API_KEY`, Plivo India KYC & DID, Meta WhatsApp Cloud API, MSG91 DLT SMS) must be supplied in `.env` for live external delivery.

---

## Implemented Architecture

1. **Incoming Phone Call Flow (`backend/app/api/plivo.py`, `backend/app/voice/call_bridge.py`)**
   - Plivo invokes `POST /api/plivo/answer` (verified via `X-Plivo-Signature-V3` + idempotency tracking).
   - FastAPI returns Plivo `<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-l16;rate=16000">` XML connecting to `WS /api/plivo/ws/stream` (or graceful `<Speak>` + `<Dial>` manager fallback if Gemini is unconfigured).
   - **Audio Engineering (`backend/app/audio/dsp.py`, `jitter.py`)**:
     - Supports both `audio/x-l16;rate=16000` (wideband 16kHz PCM16 LE) and `audio/x-mulaw;rate=8000` (ITU-T G.711 μ-law).
     - Stateful Kaiser-windowed polyphase FIR resampling (`24kHz → 16kHz`, `24kHz → 8kHz`, `8kHz → 16kHz`) prevents chunk-boundary clicks.
     - `OutboundAudioPacer` frames 40ms packets, handles `clearAudio` instant barge-in flushing, and supports `checkpoint`/`playedStream` sync before live call transfers.
   - **Gemini Live Engine (`backend/app/voice/gemini_live.py`, `prompts.py`)**:
     - Uses official `google-genai` SDK (`client.aio.live.connect`, `v1beta`, `gemini-4-live` default with fallback candidates).
     - Native Hindi, English, and Hinglish speech understanding & spoken responses, server VAD barge-in, sliding-window context compression, `GoAway` session resumption, input/output audio transcripts, and live function calling.

2. **Database-Grounded Deific Digital Tools (`backend/app/tools/store_tools.py`, `backend/app/services/catalogue.py`)**
   - `get_company_information`, `search_services`, `save_business_lead`, `record_owner_message_and_callback`, `send_customer_whatsapp_summary`, and `end_call` (`[END_CALL]`).
   - Verified Application & Business Automation catalog covering Mobile Apps, Web Apps, E-Commerce Platforms, Custom CRM & Dashboards, Custom Software, WhatsApp Automation, AI Calling, Chatbots, Lead Automation, and Invoice Automation.
   - Priority call handling: IVR/spam/telemarketing/timepass auto-termination (`end_call` + Plivo REST hangup), Section 7 owner Message Taking Flow, and strict pricing/timeline deferral.

3. **Graceful `[END_CALL]` & Owner Notifications (`backend/app/services/plivo_service.py`, `notifications.py`)**
   - `[END_CALL]` executes gracefully: waits for Gemini closing speech + Plivo `playedStream` audio flush before calling `client.calls.delete` (`hangup_live_call`) + closing the WebSocket.
   - WhatsApp Business Cloud API (`v21.0`) and India DLT SMS (`MSG91 Flow v5` / Plivo SMS) with persistent queue (`notification_deliveries`). Missing credentials explicitly keep deliveries in `pending` status and prevent false claims.

4. **Admin Console (`frontend/`)**
   - Built React + TypeScript dashboard served cleanly by FastAPI:
     - Overview KPIs, Spam/IVR blocked counter, & live health telemetry
     - Calls, Classification (`genuine_lead`, `owner_message`, `ivr_spam`, `telemarketing`, `time_wasting`), & Transcripts
     - Business Leads (`DD-10001+` Section 11 Checklist), Owner Messages & Notification Queue
     - Verified Solutions & Services Catalog CRUD
     - Deific Digital Agency Settings, Master Opening Script & Owner Alerts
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

# Build React Admin Console (already built if frontend/dist exists)
cd ../frontend && npm install && npm run build && cd ../backend

# Start FastAPI server (serves API, WebSockets, and Admin Dashboard on port 8000)
uvicorn app.main:app --host 0.0.0.0 --port 8000 --ws-ping-interval 20 --ws-ping-timeout 20
```
Open **http://localhost:8000** and sign in with `ADMIN_USERNAME` / `ADMIN_PASSWORD` from `.env` (default `admin` / `SmartDukaan@2026`).

### 3. Production Docker Deployment (PostgreSQL + Redis + FastAPI)
```bash
cp .env.example .env
# Update POSTGRES_*, JWT_SECRET_KEY, PUBLIC_BASE_URL, GEMINI_API_KEY, PLIVO_*
docker compose up --build -d
```

### 4. Run Automated Tests
```bash
cd backend
.venv/bin/pytest -v
```

See [COMPLIANCE_AND_SETUP.md](COMPLIANCE_AND_SETUP.md) for Plivo India KYC, TRAI number series, Media Anchoring (`4590`), and the final telephone acceptance test.
