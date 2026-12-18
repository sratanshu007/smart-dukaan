# SDZ Foods Products — "Priya" AI Distributor & Customer Care Voice Agent

Real-time bidirectional AI Calling Executive (**"प्रिया" / Priya**) for **SDZ Foods Products** — built to handle **Daily Morning Outbound Distributor Order Calls** (`morning_order_call`) as well as incoming distributor/customer care calls — powered by **Google Gemini Live API (native audio)**, **Plivo Voice Streaming**, **Python FastAPI**, **PostgreSQL**, **Redis**, and a **React + TypeScript Admin Console**.

> **Approved Distributor Price List (Tax Included · w.e.f. 10-10-2026):** Preloaded with all 11 official CB/Carton distributor SKUs (`SDZ-DST-001` through `SDZ-DST-011`) across Milk Rusk (`300gm` & `275gm`), Mawa Rusk, 70gm Rusk, Gattu Rusk, Dry Fruits Rusk, Custom Rusk, Suji Rusk, Biscuits & Nan Khatai, Dry Fruits Biscuits, and Jeera (Khari). External credentials (`GEMINI_API_KEY`, Plivo India KYC & DID, Meta WhatsApp Cloud API, MSG91 DLT SMS, optional `OWNER_REPORT_WEBHOOK_URL`) must be supplied in `.env` for live calls and external delivery.

---

## Implemented Architecture

1. **Daily Morning Distributor & Inbound Call Flow (`backend/app/api/plivo.py`, `backend/app/voice/call_bridge.py`)**
   - **Morning Outbound Distributor Calls:** Trigger calls for individual distributors (`POST /api/admin/distributors/{id}/call`), run sequential batches across active distributors (`POST /api/admin/distributors/call-batch` from the **Distributors** tab), or dial any mobile via **Calls → Make Outgoing Call** (`POST /api/admin/calls/outbound`) or **Enquiries → Call via AI**.
   - **Inbound Calls:** Plivo invokes `POST /api/plivo/answer` (verified via `X-Plivo-Signature-V3` + idempotency tracking) and connects bidirectional audio to Gemini Live.
   - FastAPI returns Plivo `<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-l16;rate=16000">` XML connecting to `WS /api/plivo/ws/stream` (or graceful `<Speak>` fallback if Gemini is unconfigured).
   - **Audio Engineering (`backend/app/audio/dsp.py`, `jitter.py`)**:
     - Supports both `audio/x-l16;rate=16000` (wideband 16kHz PCM16 LE) and `audio/x-mulaw;rate=8000` (ITU-T G.711 μ-law).
     - Stateful Kaiser-windowed polyphase FIR resampling (`24kHz → 16kHz`, `24kHz → 8kHz`, `8kHz → 16kHz`) prevents chunk-boundary clicks.
     - `OutboundAudioPacer` frames 40ms packets, handles `clearAudio` instant barge-in flushing, and supports `checkpoint`/`playedStream` sync before live transfers or call hangup.
   - **Gemini Live Engine (`backend/app/voice/gemini_live.py`, `prompts.py`)**:
     - Uses official `google-genai` SDK (`client.aio.live.connect`, `v1beta`, `gemini-4-live` default with fallback candidates).
     - Injects live DB `{{product_list}}`, IST `{{today_date}}`, `{{distributor_name}}`, and `{{distributor_city}}` into Priya's prompt.
     - Greets distributors politely in Hindi (`"गुड मॉर्निंग {{distributor_name}} जी! मैं प्रिया बोल रही हूँ SDZ Foods Products से। आपका दिन शुभ हो! आज {{today_date}} के लिए कोई ऑर्डर है क्या?"`), adapts dynamically to Hindi, Hinglish, or English, enforces short 1–2 sentence turns and 2-minute call pacing, handles busy callbacks, complaints, rate/scheme questions (`"मैं कन्फ़र्म करके आपको बताती हूँ।"`), wrong numbers, and voicemails.

2. **Database-Grounded CB Catalogue Tools & Milk Rusk Disambiguation (`backend/app/tools/store_tools.py`, `backend/app/services/catalogue.py`)**
   - 14 Gemini function tools: `get_company_information`, `search_products`, `get_product_details`, `check_stock`, `calculate_order_total`, `create_customer_order`, `create_wholesale_enquiry`, `log_customer_complaint`, `note_customer_request`, `record_distributor_call_outcome`, `request_manager_callback`, `transfer_to_manager`, `send_customer_whatsapp_summary`, and `end_call`.
   - **Milk Rusk Size Rule:** Since Milk Rusk ships in two pack sizes (`300gm` at ₹775/CB and `275gm` at ₹695/CB), search/detail/order tools block un-sized `"Milk Rusk"` bookings until Priya asks the distributor to confirm `300gm` or `275gm`.
   - **Always Note Out-of-List Requests (`"लिस्ट से बाहर"`):** Any item outside the approved 11-item CB list is captured cleanly in multi-item orders (`create_customer_order` `order_items`) or `note_customer_request` tagged `"लिस्ट से बाहर"` without guessing unverified rates or schemes.

3. **Structured Post-Call Owner JSON Report, Escalation & Notifications (`backend/app/services/summary_service.py`, `notifications.py`, `plivo_service.py`)**
   - Every completed or missed call saves an exact JSON report in `CallSession.report_json` (`date`, `distributor_name`, `city`, `call_status`, `order_received`, `order_items`, `callback_time`, `complaint`, `questions_to_answer`, `summary`) visible directly in the Calls modal with 1-click **Copy JSON**, and optionally pushed to `OWNER_REPORT_WEBHOOK_URL` if configured.
   - Live Plivo call transfer (`client.calls.transfer` → `<Dial>` manager phone) or automatic callback scheduling.
   - WhatsApp Business Cloud API (`v21.0`) and India DLT SMS (`MSG91 Flow v5` / Plivo SMS) with persistent delivery queue (`notification_deliveries`). Missing credentials stay cleanly in `pending` status.

4. **Admin Console (`frontend/`)**
   - Built React + TypeScript dashboard served cleanly by FastAPI:
     - **Overview**: KPIs (Total Calls, Morning Outbound Calls, Order Bookings, Wholesale Leads, Complaints)
     - **Distributors**: Manage distributor roster (name, mobile, city, area, preferred call time) and trigger 1-click single or batch morning Priya calls
     - **Calls & Transcripts**: Live transcripts, 1-click Outgoing Call dialer (with distributor city), Call Outcome badges (`connected` / `no_answer` / `busy_callback` / `wrong_number`), and Post-Call Owner JSON Report viewer
     - **Orders & Enquiries**: Multi-item CB orders (`order_items_json`), `"लिस्ट से बाहर"` tags, callback times, rate/scheme questions, wholesale leads (`SDZ-10001+`), complaints, and Notification Queue
     - **Product Catalogue**: Approved CB/Carton Rate List (`₹/CB`, Tax Included, w.e.f. 10-10-2026) with live editing
     - **AI & Store Settings** and **Telephony & Audio Diagnostics**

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
