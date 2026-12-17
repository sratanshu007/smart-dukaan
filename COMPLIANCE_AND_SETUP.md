# Shree DM Electric Company — India Telephony, KYC & Production Go-Live Checklist

This document details **verified external setup and regulatory requirements** needed to accept real incoming PSTN phone calls in India using Plivo + Google Gemini Live API + WhatsApp / DLT SMS.

---

## 1. Plivo India Account, KYC & Number Eligibility

Do **not** assume an existing personal Indian mobile number (+91 98xxxxxxxx) can be directly attached to Plivo for inbound programmatic call streaming.

1. **India Data Region Requirement**
   - Your Plivo organization **must be created in Plivo's India Data Region (Mumbai)** (`Phone Numbers > KYC` in Mumbai region).
   - Data region **cannot be changed** after account creation. If an existing account is in US/EU, create a fresh India-region organization profile.

2. **Mandatory Indian Business KYC Documents**
   - Only businesses registered in India can rent Indian domestic numbers (`country_iso=IN`, `number_type=local`, `user_type=business`).
   - Upload one of:
     - **GST Certificate** (`Form GST REG-06`) showing active GSTIN
     - **Certificate of Incorporation (COI)** from MCA with valid CIN
     - **Udyam Registration Certificate** (MSME)
   - Your first KYC submission must include a manually signed authorization letter carrying your visible company seal/stamp. The legal business name must match identically across all fields.

3. **TRAI Number Series Compliance**
   - **Recommended:** Standard Indian landline/DID series (e.g. `022` Mumbai, `080` Bengaluru, `011` Delhi) for **inbound customer-care & transactional callbacks**.
   - **Prohibited for Customer Care:**
     - `140` series = Promotional voice calls only.
     - `160` series = BFSI (Banking, Financial Services, Insurance) transactional calls only.

4. **Mandatory Media Anchoring (Avoid Hangup Cause `4590`)**
   - TRAI regulations mandate that **both call legs and all voice media infrastructure stay physically inside India**.
   - Host the Shree DM Electric Company FastAPI voice backend inside an **India cloud region** (e.g., AWS `ap-south-1` Mumbai, GCP `asia-south1` Mumbai, or Azure Central India).
   - Bridging an Indian domestic call leg through a non-India server triggers Plivo hangup cause `4590` (`violates_media_anchoring`).

---

## 2. Plivo Application & Webhook Configuration

Once KYC is approved and an Indian Plivo DID is rented:

1. Point your server publicly over HTTPS (`PUBLIC_BASE_URL=https://voice.yourdomain.in`).
   - For local testing on Mac with ngrok/cloudflared:
     ```bash
     ngrok http 8000
     # Set PUBLIC_BASE_URL=https://<your-subdomain>.ngrok-free.app in .env
     ```
   - *(Note: For real production Indian calls, deploy on an India Mumbai VPS/cloud instance to obey media anchoring.)*
2. In Plivo Console → **Voice → Applications**, create an Application:
   - **Answer URL**: `https://<PUBLIC_BASE_URL>/api/plivo/answer` (`POST`)
   - **Hangup URL**: `https://<PUBLIC_BASE_URL>/api/plivo/hangup` (`POST`)
   - **Fallback Answer URL**: Optional secondary URL or voicemail
3. Attach your rented Indian Plivo phone number to that Application.
4. Keep `ALLOW_UNSIGNED_DEV_WEBHOOKS=false` in production so `X-Plivo-Signature-V3` verification protects every webhook.

---

## 3. Google Gemini Live API Setup

1. Obtain an API key from Google AI Studio (`GEMINI_API_KEY`).
2. Default model configured: `gemini-4-live` (`v1beta` Live API, native 24kHz audio output, automatic barge-in VAD, input/output transcription, and function calling).
3. Selectable fallback/alternative models in Admin Settings:
   - `gemini-3.8-live`
   - `gemini-3.1-flash-live-preview`
   - `gemini-2.5-flash-native-audio-preview-12-2025`
4. Verify connectivity in the Admin Dashboard under **Overview** or **Telephony & Audio** (`GET /api/admin/status`).

---

## 4. Owner Notifications (WhatsApp Cloud API + India DLT SMS)

Whenever credentials are missing, the system **saves notifications in `notification_deliveries` with `status="pending"`** and displays the exact missing environment variables. It never fabricates delivery.

### A. WhatsApp Business Cloud API (Meta Graph `v21.0`)
- Set `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, and `OWNER_PHONE_NUMBER` (`+91...`).
- For alerts sent outside the 24-hour user-initiated service window, register an approved utility template in Meta Business Manager and set `WHATSAPP_TEMPLATE_NAME`.

### B. India-Compliant DLT SMS (MSG91 Flow API v5)
- Register your Entity, Header (`SMRTDU`), and Enquiry Alert Template on a TRAI DLT portal (Jio TrueConnect, Airtel DLT, Videocon PingConnect, etc.).
- Map the template in MSG91 and set `SMS_PROVIDER=msg91`, `MSG91_AUTH_KEY`, `MSG91_DLT_TEMPLATE_ID`, and `MSG91_SENDER_ID`.

---

## 5. Audio Engineering Specifications

| Direction | Plivo Stream (`audio/x-l16;rate=16000`) | Plivo Stream (`audio/x-mulaw;rate=8000`) | Gemini Live API |
| :--- | :--- | :--- | :--- |
| Caller → AI | 16kHz signed 16-bit LE mono PCM (direct passthrough) | 8kHz G.711 μ-law → ITU-T LUT PCM16 → Kaiser FIR 2x upsample | 16kHz signed 16-bit LE mono PCM (`audio/pcm;rate=16000`) |
| AI → Caller | 24kHz PCM16 → stateful Kaiser FIR 2/3 polyphase resample → 16kHz PCM16 | 24kHz PCM16 → Kaiser FIR 3x decimate → ITU-T G.711 μ-law | 24kHz signed 16-bit LE mono PCM |
| Barge-In | Server VAD + `clearAudio` + local queue flush | Server VAD + `clearAudio` + local queue flush | `ActivityHandling.START_OF_ACTIVITY_INTERRUPTS` |

---

## 6. Real-World Acceptance Test Checklist

Before signing off production readiness:
- [ ] `GEMINI_API_KEY` valid and `gemini-4-live` reachable in `/api/admin/status`.
- [ ] Plivo India account KYC approved, Indian DID assigned, `PUBLIC_BASE_URL` serving HTTPS/WSS from an India server.
- [ ] `MANAGER_PHONE_NUMBER` and `OWNER_PHONE_NUMBER` configured in E.164 (`+91...`).
- [ ] Dial the Shree DM Electric Company Plivo number from a mobile phone:
  1. AI answers immediately with the exact Hindi/Hinglish greeting (`Namaste! Shree DM Electric Company mein aapka swagat hai. Main shop ki AI assistant bol rahi hoon...`).
  2. Ask *"Mujhe 20 LED panel lights chahiye, 18 watt ki, Philips ya Havells mein — rate kya lagega?"* → AI calls `search_products`, defers exact pricing to the quotation executive, and politely collects details one question at a time.
  3. Confirm the repeated requirement summary → AI logs the complete structured enquiry (`SD-10001+`) via `create_customer_enquiry` and calls `send_customer_whatsapp_summary` if WhatsApp integration is configured (never falsely claiming delivery if unconfigured).
  4. Ask *"Mujhe executive se baat karni hai."* → AI calls `transfer_to_manager` and either bridges to `MANAGER_PHONE_NUMBER` via `<Dial>` or records a priority callback if unavailable/busy.
  5. Hang up → Full transcript, AI summary, `SD-10001+` enquiry, and owner/customer notification status appear in the Shree DM Electric Company Admin Dashboard.
