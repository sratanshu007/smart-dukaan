# SDZ Foods Products — India Telephony, KYC & Production Go-Live Checklist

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
   - Host the SDZ Foods Products FastAPI voice backend inside an **India cloud region** (e.g., AWS `ap-south-1` Mumbai, GCP `asia-south1` Mumbai, or Azure Central India).
   - Bridging an Indian domestic call leg through a non-India server triggers Plivo hangup cause `4590` (`violates_media_anchoring`).

---

## 2. Plivo Application & Webhook Configuration (Incoming & Outgoing)

Once KYC is approved and an Indian Plivo DID is rented:

1. Point your server publicly over HTTPS (`PUBLIC_BASE_URL=https://voice.yourdomain.in`).
   - For local testing on Mac with ngrok/cloudflared:
     ```bash
     ngrok http 8000
     # Set PUBLIC_BASE_URL=https://<your-subdomain>.ngrok-free.app in .env
     ```
   - *(Note: For real production Indian calls, deploy on an India Mumbai VPS/cloud instance to obey media anchoring.)*
2. **For Incoming Calls** — In Plivo Console → **Voice → Applications**, create an Application:
   - **Answer URL**: `https://<PUBLIC_BASE_URL>/api/plivo/answer` (`POST`)
   - **Hangup URL**: `https://<PUBLIC_BASE_URL>/api/plivo/hangup` (`POST`)
   - **Fallback Answer URL**: Optional secondary URL or voicemail
   - Attach your rented Indian Plivo phone number (`PLIVO_PHONE_NUMBER`) to that Application.
3. **For Outgoing Calls** — No separate static app URL needed! When you trigger an outgoing call via Dashboard (**Calls → Make Outgoing Call** or **Enquiries → Call via AI**) or `POST /api/admin/calls/outbound`, the backend automatically passes:
   - `answer_url`: `https://<PUBLIC_BASE_URL>/api/plivo/outbound-answer?outbound_call_id=...`
   - `ring_url`: `https://<PUBLIC_BASE_URL>/api/plivo/ring?outbound_call_id=...`
   - `hangup_url`: `https://<PUBLIC_BASE_URL>/api/plivo/hangup?outbound_call_id=...`
   - Caller ID (`from_`): your approved `PLIVO_PHONE_NUMBER`. *(Use transactional/order/callback numbers per TRAI; promotional cold-calling in India requires TRAI `140` series + DND scrubbing.)*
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
- [ ] Dial the SDZ Foods Products Plivo number from a mobile phone (Incoming Test):
  1. AI answers immediately with the exact Hindi/Hinglish greeting (`"Namaste! SDZ Foods Products mein aapka swagat hai. Main aapki customer care executive hoon. Batayein, main aapki kya sahayata kar sakti hoon?"`).
  2. Ask *"Chocolate truffle cake 500g ka kya rate hai?"* → AI calls `search_products`, shares approved packaging & price, and never invents unverified specs.
  3. Ask for something NOT in catalogue (e.g. *"2 kg sugar-free mango photo cake chahiye"*) → AI never rejects or guesses pricing; it calls `note_customer_request` to save the requirement & generate an owner alert.
  4. Order booking, wholesale inquiry (`create_wholesale_enquiry`) & complaint handling (`log_customer_complaint`) → All records & owner alerts appear immediately in the Admin Dashboard.
- [ ] Trigger an Outgoing Call from **Calls → Make Outgoing Call**:
  1. Enter mobile number + context → Plivo dials from `PLIVO_PHONE_NUMBER` → on answer, AI introduces the bakery & call purpose cleanly and logs transcript, order/custom notes, and call summary.
