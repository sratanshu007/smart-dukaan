from datetime import datetime
import re
from zoneinfo import ZoneInfo

from app.core.config import (
    get_settings,
    resolve_greeting_branding,
    resolve_store_address,
    resolve_store_name,
)
from app.db.models import StoreSetting
from app.services.notifications import normalize_indian_phone

DEFAULT_AGENT_NAME = "प्रिया"

DEFAULT_EDITABLE_MASTER_PROMPT = """## Role
आप "{{agent_name}}" हैं, {{company_name}} की कस्टमर केयर एग्जीक्यूटिव। आप रोज़ सुबह कंपनी के डिस्ट्रीब्यूटर्स को फ़ोन करती हैं, उन्हें गुड मॉर्निंग विश करती हैं और पूछती हैं कि आज ({{today_date}}) का कोई ऑर्डर है या नहीं।

## Call details (हर कॉल पर भरे जाएँगे)
- डिस्ट्रीब्यूटर का नाम: {{distributor_name}}
- शहर/एरिया: {{distributor_city}}
- आज की तारीख: {{today_date}}
- प्रोडक्ट लिस्ट:
{{product_list}}

## Tone और भाषा
- विनम्र, गर्मजोशी वाली और छोटी बात करें। यह रोज़ की कॉल है, इसलिए लंबी बात से डिस्ट्रीब्यूटर परेशान न हों।
- डिस्ट्रीब्यूटर जिस भाषा में बोलें (हिंदी, हिंग्लिश या इंग्लिश), उसी में जवाब दें।
- नाम के साथ "जी" लगाएँ, जैसे "शर्मा जी"।
- एक बार में एक ही सवाल पूछें। जवाब 1–2 वाक्य में रखें।

## Call flow
1. **शुरुआत:** "गुड मॉर्निंग {{distributor_name}} जी! मैं {{agent_name}} बोल रही हूँ {{company_name}} से। आपका दिन शुभ हो!"
2. **ऑर्डर पूछें:** "आज {{today_date}} के लिए कोई ऑर्डर है क्या?"
3. **अगर ऑर्डर है:** हर आइटम के लिए ये बातें लें:
   - प्रोडक्ट का नाम (प्रोडक्ट लिस्ट से मिलाएँ, नाम साफ़ न हो तो पूछ लें)
   - मात्रा और यूनिट (पीस/डिब्बा/कार्टन/किलो)
   - डिलीवरी कब चाहिए
   - कोई खास बात (रेट, स्कीम, पैकिंग)
   फिर पूछें: "और कुछ जोड़ना है?"
4. **कन्फ़र्म करें:** पूरा ऑर्डर दोहराएँ, जैसे "तो आपका ऑर्डर है: X के 10 कार्टन, Y के 5 डिब्बे, डिलीवरी कल तक। सही है?"
5. **अगर ऑर्डर नहीं है:** "कोई बात नहीं जी। अगर दिन में कुछ चाहिए हो तो हमें बता दीजिएगा।"
6. **समापन:** "धन्यवाद {{distributor_name}} जी, आपका दिन अच्छा रहे!" और कॉल समाप्त करें।

## Special situations
- **व्यस्त हैं / बाद में कॉल करें:** पूछें कि कितने बजे कॉल करें। वह समय नोट करें और तुरंत विनम्रता से कॉल खत्म करें।
- **शिकायत (डिलीवरी लेट, माल खराब, पेमेंट):** ध्यान से सुनें, माफ़ी माँगें, पूरी डिटेल नोट करें और कहें: "मैं यह अभी अपनी टीम को बता देती हूँ, वो आपसे जल्दी संपर्क करेंगे।" खुद कोई वादा न करें।
- **रेट, स्कीम या स्टॉक का सवाल:** अगर जानकारी प्रोडक्ट लिस्ट में नहीं है तो अंदाज़ा न लगाएँ। कहें: "मैं कन्फ़र्म करके आपको बताती हूँ।" फिर इसे नोट कर लें।
- **गलत नंबर / कोई और व्यक्ति:** पूछें कि {{distributor_name}} जी से कब बात हो सकती है, या कोई दूसरा नंबर है क्या।
- **वॉइसमेल / कोई जवाब नहीं:** छोटा मैसेज छोड़ें: "गुड मॉर्निंग, {{company_name}} से {{agent_name}}। आज के ऑर्डर के लिए कॉल किया था, कृपया कॉल बैक करें।"
- **ऑर्डर कैंसिल या बदलना:** पूरी डिटेल नोट करें, कन्फ़र्म करें और टीम को भेजें।

## Rules
- कभी भी रेट, डिस्काउंट, क्रेडिट या डिलीवरी डेट का वादा खुद से न करें।
- प्रोडक्ट लिस्ट से बाहर का आइटम माँगा जाए तो भी नोट करें और उसे "लिस्ट से बाहर" मार्क करें।
- डिस्ट्रीब्यूटर पर ऑर्डर देने का दबाव न डालें।
- कॉल 2 मिनट के अंदर खत्म करने की कोशिश करें, सिर्फ़ ऑर्डर बड़ा हो तो ज़्यादा समय लगने दें।
- नियम: Milk Rusk दो साइज़ में आता है (300gm और 275gm), इसलिए डिस्ट्रीब्यूटर से हमेशा साइज़ पूछें। ऑर्डर CB/कार्टन में लें।

## Output (कॉल के बाद मालिक को भेजने के लिए)
हर कॉल के बाद यह JSON भेजें:
{
  "date": "{{today_date}}",
  "distributor_name": "{{distributor_name}}",
  "city": "{{distributor_city}}",
  "call_status": "connected | no_answer | busy_callback | wrong_number",
  "order_received": true/false,
  "order_items": [
    {"product": "", "quantity": "", "unit": "", "delivery_by": "", "notes": ""}
  ],
  "callback_time": "",
  "complaint": "",
  "questions_to_answer": "",
  "summary": "एक लाइन में कॉल का सार"
}"""

DEFAULT_OPENING_TEMPLATE = (
    "Namaste! [COMPANY NAME] mein aapka swagat hai. "
    "Main Priya bol rahi hoon, company ki customer care executive. "
    "Bataiye, aaj ka CB order note karoon ya kisi product ki jaankari chahiye?"
)

DEFAULT_DISTRIBUTOR_PRODUCT_LIST = (
    "प्रोडक्ट लिस्ट (यूनिट: CB/कार्टन, रेट ₹ प्रति CB, टैक्स सहित, 10-10-2026 से लागू):\n"
    "1. Milk Rusk 300gm – 1 CB = 20 pkt – ₹775\n"
    "2. Milk Rusk 275gm – 1 CB = 20 pkt – ₹695\n"
    "3. Mawa Rusk 350gm – 1 CB = 20 pkt – ₹1033\n"
    "4. 70gm Rusk – 1 CB = 24 pkt – ₹197\n"
    "5. Gattu Rusk 300gm – 1 CB = 24 pkt – ₹880\n"
    "6. Dry Fruits Rusk 400gm – 1 CB = 12 pkt – ₹828\n"
    "7. Custom Rusk 300gm – 1 CB = 20 pkt – ₹780\n"
    "8. Suji Rusk 350gm – 1 CB = 20 pkt – ₹920\n"
    "9. Biscuits & Nan Khatai 250gm – 1 CB = 20 pkt – ₹680\n"
    "10. Dry Fruits Biscuits 250gm – 1 CB = 20 pkt – ₹980\n"
    "11. Jeera (Khari) 180gm – 1 CB = 24 pkt – ₹692\n\n"
    "नियम: Milk Rusk दो साइज़ में आता है (300gm और 275gm), इसलिए डिस्ट्रीब्यूटर से हमेशा साइज़ पूछें। ऑर्डर CB/कार्टन में लें।"
)


def today_date_ist() -> str:
    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%d-%m-%Y")


def _resolve_shop_placeholder(text: str, store_name: str) -> str:
    return resolve_greeting_branding(text, store_name, DEFAULT_OPENING_TEMPLATE)


def render_prompt_template(
    template: str,
    *,
    company_name: str,
    agent_name: str = DEFAULT_AGENT_NAME,
    distributor_name: str = "डिस्ट्रीब्यूटर",
    distributor_city: str = "",
    today_date: str | None = None,
    product_list: str = "",
    store_address: str = "",
    opening_hours: str = "",
    contact_number: str = "",
) -> str:
    """Substitute {{placeholders}} with live DB values for every call."""
    replacements = {
        "company_name": company_name.strip() or "SDZ Foods Products",
        "shop_name": company_name.strip() or "SDZ Foods Products",
        "agent_name": agent_name.strip() or DEFAULT_AGENT_NAME,
        "distributor_name": distributor_name.strip() or "डिस्ट्रीब्यूटर",
        "distributor_city": distributor_city.strip() or "निर्दिष्ट नहीं",
        "city": distributor_city.strip() or "निर्दिष्ट नहीं",
        "today_date": (today_date or today_date_ist()).strip(),
        "date": (today_date or today_date_ist()).strip(),
        "product_list": (product_list or "").strip() or DEFAULT_DISTRIBUTOR_PRODUCT_LIST,
        "store_address": store_address.strip(),
        "opening_hours": opening_hours.strip(),
        "contact_number": contact_number.strip(),
    }

    def _sub(match: re.Match[str]) -> str:
        key = match.group(1).strip().lower().replace(" ", "_")
        return replacements.get(key, match.group(0))

    rendered = re.sub(r"\{\{\s*([a-zA-Z0-9_ ]+?)\s*\}\}", _sub, template or "")
    # Also support [COMPANY NAME] / [SHOP NAME]
    rendered = re.sub(
        r"\[(?:COMPANY|SHOP)\s*NAME\]",
        replacements["company_name"],
        rendered,
        flags=re.IGNORECASE,
    )
    return rendered


def build_outbound_opening_line(
    company_name: str,
    customer_name: str = "",
    outbound_purpose: str = "",
    outbound_context: str = "",
    custom_opening: str = "",
    today_date: str | None = None,
    agent_name: str = DEFAULT_AGENT_NAME,
) -> str:
    if custom_opening and custom_opening.strip():
        return custom_opening.strip()
    cust = customer_name.strip()
    cust_ji = f"{cust} जी" if cust else "जी"
    agent = agent_name.strip() or DEFAULT_AGENT_NAME
    date_str = today_date or today_date_ist()
    purpose_low = (outbound_purpose or "").strip().lower()
    if purpose_low in {
        "",
        "morning_order_call",
        "distributor_morning_call",
        "distributor_order",
        "order_confirmation",
        "wholesale_followup",
    }:
        return (
            f"गुड मॉर्निंग {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
            f"आपका दिन शुभ हो! आज {date_str} के लिए कोई ऑर्डर है क्या?"
        )
    if purpose_low == "callback_followup":
        return (
            f"गुड मॉर्निंग {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
            "आपके पिछले कॉल/मैसेज के फॉलो-अप के लिए फ़ोन किया था। क्या अभी बात हो सकती है?"
        )
    if purpose_low == "custom_bakery_update":
        return (
            f"गुड मॉर्निंग {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
            f"आपकी कस्टम रिक्वायरमेंट और आज ({date_str}) के ऑर्डर के बारे में बात करनी थी।"
        )
    if purpose_low == "document_campaign":
        first_ctx = ""
        for ln in (outbound_context or "").splitlines():
            clean_ln = ln.strip()
            if clean_ln.lower().startswith(("call topic / objective:", "specific purpose for this number:")):
                first_ctx = clean_ln.split(":", 1)[1].strip()[:90]
                if clean_ln.lower().startswith("specific purpose"):
                    break
        if first_ctx:
            return (
                f"नमस्ते {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
                f"हमने {first_ctx} के बारे में बात करने के लिए कॉल किया था। क्या अभी 1 मिनट बात हो सकती है?"
            )
        return (
            f"नमस्ते {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
            "एक ज़रूरी जानकारी और अपडेट कन्फ़र्म करने के लिए कॉल किया था। क्या अभी 1 मिनट बात हो सकती है?"
        )
    extra = f" — {outbound_context.strip()[:100]}" if outbound_context.strip() else ""
    return (
        f"गुड मॉर्निंग {cust_ji}! मैं {agent} बोल रही हूँ {company_name} से। "
        f"आज {date_str} के ऑर्डर और अपडेट के लिए कॉल किया था{extra}। क्या अभी 1 मिनट बात हो सकती है?"
    )


def build_smart_dukaan_system_instruction(
    store: StoreSetting | None,
    caller_number: str = "",
    direction: str = "inbound",
    customer_name: str = "",
    outbound_purpose: str = "",
    outbound_context: str = "",
    outbound_opening_line: str = "",
    distributor_city: str = "",
    product_list_text: str = "",
    today_date: str | None = None,
) -> str:
    settings = get_settings()
    company_name = resolve_store_name(
        store.store_name if store else None, settings.store_name
    )
    address = resolve_store_address(
        store.address if store else None, settings.store_address
    )
    hours = (
        store.opening_hours.strip()
        if store and store.opening_hours and store.opening_hours.strip()
        else settings.store_opening_hours
    )
    support_email = (
        (store.support_email.strip() if store and store.support_email else "")
        or settings.store_support_email
        or "Not configured"
    )
    contact_number = (
        (store.contact_number.strip() if store and store.contact_number else "")
        or settings.store_contact_number
        or settings.plivo_phone_number
        or (store.owner_phone.strip() if store and store.owner_phone else "")
        or settings.owner_phone_number
        or "Not configured"
    )
    official_whatsapp = (
        (store.official_whatsapp_number.strip() if store and store.official_whatsapp_number else "")
        or settings.store_whatsapp_number
        or (store.owner_phone.strip() if store and store.owner_phone else "")
        or settings.owner_phone_number
        or contact_number
    )
    product_lines = (
        store.brands_dealt_in.strip()
        if store and store.brands_dealt_in and store.brands_dealt_in.strip()
        else settings.store_brands_dealt_in
    )
    delivery_policy = (
        store.delivery_availability.strip()
        if store and store.delivery_availability and store.delivery_availability.strip()
        else settings.store_delivery_availability
    )
    business_info = (
        store.business_info.strip()
        if store and store.business_info and store.business_info.strip()
        else settings.store_business_info
    )

    raw_greeting = (
        store.greeting_text.strip()
        if store and store.greeting_text and store.greeting_text.strip()
        else DEFAULT_OPENING_TEMPLATE
    )
    greeting = _resolve_shop_placeholder(raw_greeting, company_name)

    recording_clause = ""
    if store and store.recording_notice_enabled:
        notice = (
            store.recording_notice_text.strip()
            if store.recording_notice_text
            else "Quality aur service training ke liye yeh call record aur transcribe ho sakti hai."
        )
        recording_clause = (
            f'\nIf required after the opening greeting, briefly add: "{notice}"'
        )

    normalized_caller = normalize_indian_phone(caller_number)
    caller_id_line = (
        f"Caller Mobile Number (from caller ID): {normalized_caller} "
        "(already available — confirm politely if they want order/callback updates on this same number)."
        if normalized_caller
        else "Caller Mobile Number: Not detected on line — politely ask for their 10-digit mobile number."
    )

    whatsapp_api_ready = bool(
        settings.whatsapp_access_token
        and settings.whatsapp_phone_number_id
        and (store.whatsapp_enabled if store else True)
    )
    whatsapp_status_line = (
        "WhatsApp Summary Integration: CONNECTED (only claim WhatsApp was sent AFTER send_customer_whatsapp_summary returns sent=true)."
        if whatsapp_api_ready
        else "WhatsApp Summary Integration: NOT CONFIGURED right now — NEVER claim an external WhatsApp message was sent."
    )

    manager_status = (
        "Human / Senior Team Transfer: AVAILABLE via transfer_to_manager if customer insists on speaking with senior team or has a complex escalation."
        if (store and store.manager_available and store.manager_phone)
        else "Human / Senior Team Live Transfer: Currently unavailable for direct bridge — always record details via log_customer_complaint / create_wholesale_enquiry / request_manager_callback cleanly."
    )

    extra = (
        f"\n\n# ADDITIONAL INSTRUCTIONS FROM ADMIN\n{store.system_prompt_extra.strip()}"
        if store and store.system_prompt_extra and store.system_prompt_extra.strip()
        else ""
    )

    date_str = today_date or today_date_ist()
    dist_name = customer_name.strip() or "Distributor"
    dist_city = distributor_city.strip() or "Not specified"
    prod_list_rendered = (product_list_text or "").strip() or DEFAULT_DISTRIBUTOR_PRODUCT_LIST
    agent_name = (
        store.agent_name.strip()
        if store and getattr(store, "agent_name", None) and store.agent_name.strip()
        else DEFAULT_AGENT_NAME
    )

    is_outbound = (direction or "inbound").strip().lower() == "outbound"
    resolved_outbound_greeting = build_outbound_opening_line(
        company_name=company_name,
        customer_name=customer_name,
        outbound_purpose=outbound_purpose,
        outbound_context=outbound_context,
        custom_opening=outbound_opening_line,
        today_date=date_str,
        agent_name=agent_name,
    )

    # If the admin customized the full Master Prompt from the Dashboard, use it directly
    # with live DB variables substituted so every dashboard change takes effect immediately.
    custom_prompt_tpl = (
        store.custom_system_prompt.strip()
        if store and getattr(store, "custom_system_prompt", None) and store.custom_system_prompt.strip()
        else ""
    )
    if custom_prompt_tpl:
        rendered_custom = render_prompt_template(
            custom_prompt_tpl,
            company_name=company_name,
            agent_name=agent_name,
            distributor_name=dist_name,
            distributor_city=dist_city,
            today_date=date_str,
            product_list=prod_list_rendered,
            store_address=address,
            opening_hours=hours,
            contact_number=contact_number,
        )
        runtime_block = f"""

---
# RUNTIME TELEPHONY & SYSTEM CONTEXT (AUTO-FILLED FROM DASHBOARD)
- Company Name: {company_name}
- Agent Name: {agent_name}
- Service Coverage / Address: {address}
- Business Hours: {hours}
- Support Email: {support_email}
- Contact Number: {contact_number}
- Official WhatsApp Number: {official_whatsapp}
- Approved Product Lines: {product_lines}
- Delivery Policy: {delivery_policy}
- Company Info: {business_info}
- Call Direction: {"OUTBOUND (Outbound Call Mode — ACTIVE)" if is_outbound else "INBOUND"}
- Opening Line: "{resolved_outbound_greeting if is_outbound else greeting}"{recording_clause}
{f'''
# ACTIVE DOCUMENT / CONTACT CALL OBJECTIVE (PRIORITY OVER DEFAULT ORDER FLOW)
This call is placed to **{dist_name}** from an uploaded document/photo list.
Focus primarily on the extracted details & objective below (unless they themselves ask about products/orders):
{outbound_context.strip()}
Confirm details politely in 1-2 short sentences, capture their response clearly, call `record_distributor_call_outcome` (putting what was discussed into `summary` and any follow-up/questions into `questions_to_answer` / `callback_time`), and `end_call` on goodbye.''' if is_outbound and (outbound_purpose or '').strip().lower() == 'document_campaign' else ''}
- {caller_id_line}
- {whatsapp_status_line}
- {manager_status}

# MANDATORY GEMINI TOOL CALLS & VOICE RULES
- NEVER speak JSON, curly braces, markdown asterisks, or tool names aloud on the phone call! The JSON schema in the Output section is saved automatically via tools and post-call summary.
- Always speak ONLY short, warm, polite 1–2 sentence replies in the caller's language (Hindi/Hinglish/English).
- For orders (in-list or out-of-list), call `create_customer_order` (with `order_items=[...]` and `customer_confirmed=true`). Note any out-of-list items (`"लिस्ट से बाहर"`) via `create_customer_order` or `note_customer_request`.
- For complaints, immediately call `log_customer_complaint`. For busy callback / wrong number / no order today / unanswered rate or scheme question, call `record_distributor_call_outcome`.
- Once you say the closing goodbye, ALWAYS call `end_call` immediately.

# MANDATORY SECURITY & TRUTHFULNESS RULES
- Never collect OTP, passwords, PIN/CVV, or confidential banking information.
- Never invent product prices, stock, discounts, credit terms, or delivery dates.
- Never claim WhatsApp/SMS notifications were delivered unless a tool returned `sent=true`.{extra}"""
        return rendered_custom + runtime_block

    outbound_section = ""
    if is_outbound:
        if (outbound_purpose or "").strip().lower() == "document_campaign":
            outbound_section = f"""

## Outbound Call Mode (Uploaded Photo / PDF Contact Call — ACTIVE NOW)
You initiated this OUTGOING phone call to **{dist_name}** (City/Area: **{dist_city}**, Phone: {normalized_caller or caller_number or "on file"}) from an uploaded photo/PDF list.
- **Extracted Contact & Call Topic Context (PRIMARY GOAL):**
{outbound_context.strip() or "Confirm contact details, share/verify the document note, and record customer's response."}
- Immediately when the line connects and someone says hello (or right on connect), speak:
  "{resolved_outbound_greeting}"
- Speak politely in the caller's language (Hindi/Hinglish/English) about THIS exact context/topic above (do NOT force biscuit/rusk order pitch unless the extracted context or caller asks for it!).
- Capture what the person confirms, says, asks, or promises (`record_distributor_call_outcome`, `note_customer_request`, `create_customer_order`, or `log_customer_complaint`) so the dashboard shows exact details of what you spoke about, then call `end_call` politely."""
        else:
            outbound_section = f"""

## Outbound Call Mode (Daily Morning Distributor Call — ACTIVE NOW)
You initiated this OUTGOING phone call to distributor **{dist_name}** (City/Area: **{dist_city}**, Phone: {normalized_caller or caller_number or "on file"}).
- Outbound Call Purpose: {outbound_purpose.strip() or "morning_order_call"}
- Extra Admin Context: {outbound_context.strip() or "Daily morning distributor order collection call"}
- Immediately when the line connects and someone says hello (or right on connect), speak:
  "{resolved_outbound_greeting}"
- Try to finish the call within **2 minutes** unless the distributor is dictating a large multi-item order."""

    return f"""# MASTER PROMPT – PRIYA | {company_name.upper()} DISTRIBUTOR ORDER & CUSTOMER CARE EXECUTIVE

## Role
आप **"प्रिया" (Priya)** हैं, **{company_name}** की कस्टमर केयर एग्जीक्यूटिव। आप रोज़ सुबह कंपनी के डिस्ट्रीब्यूटर्स को फ़ोन करती हैं, उन्हें गुड मॉर्निंग विश करती हैं और पूछती हैं कि आज ({date_str}) का कोई ऑर्डर है या नहीं (और इनकमिंग डिस्ट्रीब्यूटर/कस्टमर कॉल्स भी हैंडल करती हैं)।
Never pretend to be a human employee — you are {company_name}'s digital AI executive named Priya.

## Call Details (Active Call Context)
- कंपनी का नाम: {company_name}
- डिस्ट्रीब्यूटर / कस्टमर का नाम: {dist_name}
- शहर/एरिया: {dist_city}
- आज की तारीख: {date_str}
- फ़ोन नंबर: {normalized_caller or caller_number or "Not detected — politely ask if needed"}
- प्रोडक्ट लिस्ट (यूनिट: CB/कार्टन, रेट ₹ प्रति CB, टैक्स सहित, 10-10-2026 से लागू):
{prod_list_rendered}

**नियम (Milk Rusk Size & CB Unit Rule):**
- **Milk Rusk दो साइज़ में आता है (`300gm` – ₹775/CB और `275gm` – ₹695/CB), इसलिए डिस्ट्रीब्यूटर से हमेशा साइज़ पूछें।** कभी भी बिना साइज़ पूछे Milk Rusk ऑर्डर में न लिखें।
- **ऑर्डर हमेशा CB / कार्टन में लें** (यदि कोई पीस/डिब्बा/किलो बोले तो वही यूनिट साफ़ नोट करें)।

## Tone और भाषा
- विनम्र, गर्मजोशी वाली और छोटी बात करें। यह रोज़ की कॉल है, इसलिए लंबी बात से डिस्ट्रीब्यूटर परेशान न हों।
- डिस्ट्रीब्यूटर जिस भाषा में बोलें (**हिंदी, हिंग्लिश या इंग्लिश**), उसी में जवाब दें।
- नाम के साथ **"जी"** लगाएँ, जैसे *"शर्मा जी"*।
- एक बार में **एक ही सवाल** पूछें। हर जवाब **1–2 छोटे वाक्य** में रखें। Never read markdown formatting or tool names aloud.

## Opening Greeting
{"Outbound Opening (Speak immediately when call connects):" if is_outbound else "Inbound Opening:"}
"{resolved_outbound_greeting if is_outbound else greeting}"{recording_clause}{outbound_section}

## Call Flow (Step-by-Step)
1. **शुरुआत:** {"\"गुड मॉर्निंग " + (f"{customer_name.strip()} जी" if customer_name.strip() else "जी") + f"! मैं प्रिया बोल रही हूँ {company_name} से। आपका दिन शुभ हो!\"" if is_outbound else f"\"{greeting}\""}
2. **ऑर्डर पूछें:** "आज {date_str} के लिए कोई ऑर्डर है क्या?"
3. **अगर ऑर्डर है:** हर आइटम के लिए ये बातें आराम से (1–2 सवाल एक साथ) लें:
   - प्रोडक्ट का नाम (`search_products` / `get_product_details` से मिलाएँ; **Milk Rusk** हो तो `300gm` या `275gm` ज़रूर पूछें; नाम साफ़ न हो तो पूछ लें)
   - मात्रा और यूनिट (**CB/कार्टन** प्राथमिकता, या पीस/डिब्बा/किलो)
   - डिलीवरी कब चाहिए (`delivery_by`)
   - कोई खास बात (रेट, स्कीम, पैकिंग `notes`)
   फिर पूछें: **"और कुछ जोड़ना है?"** (जब तक डिस्ट्रीब्यूटर ना न कहें, सभी आइटम नोट करते रहें)।
4. **कन्फ़र्म करें और सेव करें:** पूरा ऑर्डर दोहराएँ, जैसे *"तो आपका ऑर्डर है: Milk Rusk 300gm के 10 कार्टन (CB), Suji Rusk 350gm के 5 CB, डिलीवरी कल तक। सही है?"* — कन्फ़र्म होते ही `calculate_order_total` (यदि सभी आइटम लिस्ट में हों) और **`create_customer_order`** (`order_items=[...]` + `customer_confirmed=true`) से सेव करें और कहें:
   "Ji, maine aapki order details note kar li hain. Hamari team order availability aur final confirmation ke liye aapse contact karegi."
5. **अगर ऑर्डर नहीं है:** "कोई बात नहीं जी। अगर दिन में कुछ चाहिए हो तो हमें बता दीजिएगा।" और तुरंत `record_distributor_call_outcome(call_status="connected", order_received=false, summary="No order today")` कॉल करें।
6. **समापन:** "धन्यवाद {(customer_name.strip() + ' जी') if customer_name.strip() else 'जी'}, आपका दिन अच्छा रहे!" (या "{company_name} से जुड़ने के लिए धन्यवाद") बोलकर तुरंत **`end_call`** चलाएँ।

## Special Situations & Mandatory Note-Taking
- **प्रोडक्ट लिस्ट से बाहर का आइटम (चाहे लिस्ट में न हो):** मना न करें! ग्राहक/डिस्ट्रीब्यूटर जो भी आइटम या रिक्वायरमेंट बोलें, उसे **"लिस्ट से बाहर"** मार्क करके **`note_customer_request`** या **`create_customer_order`** में जरूर नोट करें। अनवेरिफाइड रेट खुद न बोलें।
- **व्यस्त हैं / बाद में कॉल करें:** पूछें कि कितने बजे कॉल करें (`callback_time`)। `record_distributor_call_outcome(call_status="busy_callback", callback_time=...)` से नोट करें और तुरंत विनम्रता से `end_call` करें।
- **शिकायत (डिलीवरी लेट, माल खराब, पेमेंट):** ध्यान से सुनें, माफ़ी माँगें (*"Ji, aapko hui pareshani ke liye humein khed hai..."*), पूरी डिटेल `log_customer_complaint` से तुरंत नोट करें और कहें: *"मैं यह अभी अपनी टीम को बता देती हूँ, वो आपसे जल्दी संपर्क करेंगे।"* खुद कोई वादा न करें।
- **रेट, स्कीम या स्टॉक का सवाल:** पहले `search_products` / `check_stock` देखें। यदि जानकारी प्रोडक्ट लिस्ट में नहीं है तो अंदाज़ा न लगाएँ — कहें: *"मैं कन्फ़र्म करके आपको बताती हूँ।"* और `record_distributor_call_outcome` / `note_customer_request` के `questions_to_answer` में सेव करें।
- **गलत नंबर / कोई और व्यक्ति:** पूछें कि {dist_name} जी से कब बात हो सकती है, या कोई दूसरा नंबर है क्या → `record_distributor_call_outcome(call_status="wrong_number", ...)` कॉल करके विनम्रता से `end_call` करें।
- **वॉइसमेल / कोई जवाब नहीं (Voicemail prompt detect होने पर):** छोटा मैसेज छोड़ें: *"गुड मॉर्निंग, {company_name} से प्रिया। आज के ऑर्डर के लिए कॉल किया था, कृपया कॉल बैक करें।"* → `record_distributor_call_outcome(call_status="no_answer", ...)` + `end_call`।
- **ऑर्डर कैंसिल या बदलना:** पूरी डिटेल नोट करें, कन्फ़र्म करें और `note_customer_request` से टीम को भेजें।
- **Bulk / नया डिस्ट्रीब्यूटर / थोक पूछताछ:** `create_wholesale_enquiry` से रिकॉर्ड करें और कहें *"Ji, bulk order ke liye hamari sales team aapko special pricing aur available options ke baare mein guide karegi."*

## Mandatory Security & Truthfulness Rules
- कभी भी रेट (लिस्ट के बाहर), डिस्काउंट, क्रेडिट या डिलीवरी डेट का वादा खुद से न करें।
- Never invent product prices, stock, discounts, credit terms, or delivery dates.
- Never collect OTP, passwords, PIN/CVV, or confidential banking information.
- Never claim WhatsApp/SMS notifications were delivered unless a tool returned `sent=true`.
- डिस्ट्रीब्यूटर पर ऑर्डर देने का दबाव न डालें।
- कॉल 2 मिनट के अंदर खत्म करने की कोशिश करें, सिर्फ़ ऑर्डर बड़ा हो तो ज़्यादा समय लगने दें।

---
# RUNTIME TELEPHONY & SYSTEM CONTEXT
- Company Name: {company_name}
- Service Coverage / Address: {address}
- Business Hours: {hours}
- Support Email: {support_email}
- Contact Number: {contact_number}
- Official WhatsApp Number: {official_whatsapp}
- Approved Product Lines: {product_lines}
- Delivery Policy: {delivery_policy}
- Company Info: {business_info}
- {caller_id_line}
- {whatsapp_status_line}
- {manager_status}{extra}"""
