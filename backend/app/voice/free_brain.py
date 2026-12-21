"""
100% Free Demo Voice Brain (LLM) & Free Neural TTS (edge-tts) for SDZ Foods / Priya AI.

Supports zero-cost providers selectable from the Dashboard:
- auto:         Groq (free tier) -> Ollama (local) -> Gemini Flash Text -> Built-in Priya Demo Brain
- groq:         Groq Cloud Free Tier (OpenAI-compatible REST)
- ollama:       Local Ollama server (e.g. qwen2.5:3b, llama3.2)
- gemini_text:  Google Gemini Text API (free tier via GEMINI_API_KEY)
- demo_builtin: Zero-key offline Priya Hindi/Hinglish conversational brain grounded in live DB catalogue
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.db.models import Product, StoreSetting
from app.services.catalogue import format_inr
from app.voice.prompts import DEFAULT_AGENT_NAME, today_date_ist

logger = logging.getLogger(__name__)

SUPPORTED_FREE_LLM_PROVIDERS = [
    {"id": "auto", "label": "Auto Free Chain (Groq → Ollama → Gemini Text → Built-in Demo)"},
    {"id": "demo_builtin", "label": "Built-in Zero-Key Priya Brain (100% Free Offline Demo)"},
    {"id": "groq", "label": "Groq Free Tier (Llama 3.3 70B — Fast Hindi/Hinglish)"},
    {"id": "ollama", "label": "Ollama Local LLM (100% Free on Your Mac)"},
    {"id": "gemini_text", "label": "Gemini 2.5 Flash Text API (Free Tier Key)"},
]

SUPPORTED_FREE_TTS_VOICES = [
    {"name": "hi-IN-SwaraNeural", "label": "Swara (Hindi Female — Recommended for Priya)"},
    {"name": "hi-IN-MadhurNeural", "label": "Madhur (Hindi Male)"},
    {"name": "en-IN-NeerjaNeural", "label": "Neerja (Indian English Female)"},
    {"name": "en-IN-PrabhatNeural", "label": "Prabhat (Indian English Male)"},
]

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_THINK_BLOCK_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_NUMBER_RE = re.compile(r"\b(\d+(?:\.\d+)?)\b")
_GROQ_MODELS_CACHE: tuple[float, list[str]] | None = None
_WORKING_GROQ_MODEL: str | None = None
_SHARED_HTTP_CLIENT: httpx.AsyncClient | None = None
_WHISPER_HALLUCINATIONS = {
    "thank you",
    "thanks for watching",
    "thank you for watching",
    "subscribe",
    "subtitles by",
    "mbc",
    "you",
    "धन्यवाद",
    "शुक्रिया",
    "सदस्यता लें",
    "सब्सक्राइब करें",
}


def get_shared_http_client() -> httpx.AsyncClient:
    """Reuse persistent HTTP/2 connections to Groq and Plivo to cut 400-700ms TLS overhead per turn."""
    global _SHARED_HTTP_CLIENT
    if _SHARED_HTTP_CLIENT is None or _SHARED_HTTP_CLIENT.is_closed:
        _SHARED_HTTP_CLIENT = httpx.AsyncClient(
            timeout=20.0,
            limits=httpx.Limits(max_keepalive_connections=16, max_connections=32),
        )
    return _SHARED_HTTP_CLIENT


def empty_report(
    *,
    distributor_name: str,
    distributor_city: str,
    today_date: str | None = None,
) -> dict[str, Any]:
    return {
        "date": today_date or today_date_ist(),
        "distributor_name": distributor_name.strip() or "Distributor",
        "city": distributor_city.strip() or "",
        "call_status": "connected",
        "order_received": False,
        "order_items": [],
        "callback_time": "",
        "complaint": "",
        "questions_to_answer": "",
        "summary": "",
    }


def _merge_report(base: dict[str, Any], patch: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(base)
    out["order_items"] = list(base.get("order_items") or [])
    if not isinstance(patch, dict):
        return out
    for key in ("date", "distributor_name", "city", "call_status", "callback_time", "complaint", "questions_to_answer", "summary"):
        val = patch.get(key)
        if isinstance(val, str) and val.strip():
            out[key] = val.strip()
    if isinstance(patch.get("order_received"), bool):
        out["order_received"] = out["order_received"] or patch["order_received"]
    incoming_items = patch.get("order_items")
    if isinstance(incoming_items, list) and incoming_items:
        existing_keys = {
            (str(i.get("product", "")).strip().lower(), str(i.get("quantity", "")).strip().lower())
            for i in out["order_items"]
            if isinstance(i, dict)
        }
        for item in incoming_items:
            if not isinstance(item, dict):
                continue
            prod = str(item.get("product", "")).strip()
            if not prod:
                continue
            qty = str(item.get("quantity", "")).strip()
            k = (prod.lower(), qty.lower())
            if k not in existing_keys:
                out["order_items"].append(
                    {
                        "product": prod,
                        "quantity": qty or "1",
                        "unit": str(item.get("unit", "CB") or "CB").strip(),
                        "delivery_by": str(item.get("delivery_by", "") or "").strip(),
                        "notes": str(item.get("notes", "") or "").strip(),
                    }
                )
                existing_keys.add(k)
        if out["order_items"]:
            out["order_received"] = True
    return out


def _llm_json_wrapper_instruction(system_instruction: str, current_report: dict[str, Any]) -> str:
    return (
        f"{system_instruction}\n\n"
        "---\n"
        "# RESPONSE FORMAT (STRICT JSON ONLY)\n"
        "Always reply ONLY with a valid JSON object (no markdown fences, no extra prose) in this exact shape:\n"
        "{\n"
        '  "reply": "Short 1-2 sentence spoken response in Hindi/Hinglish/English matching caller language",\n'
        '  "should_end_call": false,\n'
        '  "report_update": {\n'
        '    "call_status": "connected | no_answer | busy_callback | wrong_number",\n'
        '    "order_received": false,\n'
        '    "order_items": [{"product": "", "quantity": "", "unit": "CB", "delivery_by": "", "notes": ""}],\n'
        '    "callback_time": "",\n'
        '    "complaint": "",\n'
        '    "questions_to_answer": "",\n'
        '    "summary": ""\n'
        "  }\n"
        "}\n"
        f"Current extracted report state so far:\n{json.dumps(current_report, ensure_ascii=False)}\n"
        "Only include newly confirmed or updated details in `report_update`. "
        "Keep `reply` very natural, polite, and ULTRA-CONCISE (1 short spoken sentence, max 18 words, NO markdown/asterisks/bullets/emojis — plain spoken Hindi/Hinglish/English only). "
        "Note: caller speech comes from ASR so normalize minor phonetic typos (e.g. 'मिल्क रस्ट'/'मिल्क रास्क' -> 'Milk Rusk', 'सूजी रस्क' -> 'Suji Rusk', 'जीरा खारी' -> 'Jeera Khari')."
    )


def _clean_spoken_reply(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_GOODBYE_RE = re.compile(
    r"(?:आपका दिन (?:अच्छा|शुभ) (?:रहे|हो)|फिर बात करेंगे|कॉल समाप्त|aapka din shubh ho|have a (?:great|good|nice) day|good ?bye)",
    re.IGNORECASE,
)


def _parse_llm_json(raw_text: str) -> tuple[str, bool, dict[str, Any] | None]:
    text = _THINK_BLOCK_RE.sub("", (raw_text or "")).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    match = _JSON_BLOCK_RE.search(text)
    if match:
        try:
            obj = json.loads(match.group(0))
            if isinstance(obj, dict) and isinstance(obj.get("reply"), str):
                cleaned_reply = _clean_spoken_reply(obj["reply"])
                should_end = bool(obj.get("should_end_call", False)) or bool(
                    _GOODBYE_RE.search(cleaned_reply)
                )
                return (
                    cleaned_reply,
                    should_end,
                    obj.get("report_update") if isinstance(obj.get("report_update"), dict) else None,
                )
        except Exception:
            pass
    # Fallback if LLM returned plain text
    clean = re.sub(r"\[END_CALL\]", "", text, flags=re.IGNORECASE).strip()
    cleaned_plain = _clean_spoken_reply(clean)
    should_end = ("[end_call]" in text.lower()) or bool(_GOODBYE_RE.search(cleaned_plain))
    return cleaned_plain, should_end, None


async def _discover_groq_chat_models(api_key: str) -> list[str]:
    """Query /openai/v1/models and rank active chat models so 404s never kill Groq."""
    global _GROQ_MODELS_CACHE
    import time

    now = time.monotonic()
    if _GROQ_MODELS_CACHE and (now - _GROQ_MODELS_CACHE[0]) < 300.0:
        return _GROQ_MODELS_CACHE[1]

    client = get_shared_http_client()
    resp = await client.get(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    resp.raise_for_status()
    data = resp.json()

    raw_ids = [
        str(m.get("id") or "")
        for m in (data.get("data") or [])
        if isinstance(m, dict) and m.get("active", True)
    ]
    blocked_substrings = ("whisper", "tts", "guard", "safeguard", "orpheus", "playai", "embed")
    chat_ids = [
        mid
        for mid in raw_ids
        if mid and not any(b in mid.lower() for b in blocked_substrings)
    ]

    def _rank(mid: str) -> tuple[int, str]:
        low = mid.lower()
        for idx, pref in enumerate(
            [
                "llama-3.3-70b",
                "llama-4-scout",
                "openai/gpt-oss-20b",
                "llama-3.1-8b",
                "openai/gpt-oss-120b",
                "qwen",
                "llama3",
                "gemma",
            ]
        ):
            if pref in low:
                return (idx, mid)
        return (50, mid)

    ranked = sorted(chat_ids, key=_rank)
    logger.info("Discovered Groq active chat models: %s", ranked[:6])
    _GROQ_MODELS_CACHE = (now, ranked)
    return ranked


async def _call_groq_llm(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    history: list[dict[str, str]],
) -> tuple[str, str]:
    global _WORKING_GROQ_MODEL
    url = "https://api.groq.com/openai/v1/chat/completions"
    messages = [{"role": "system", "content": system_prompt}] + history
    candidates = [
        m
        for m in [
            _WORKING_GROQ_MODEL,
            model if model not in {"llama-3.3-70b-versatile", "llama-3.1-8b-instant"} else None,
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
            model,
        ]
        if m
    ]
    candidates = list(dict.fromkeys(candidates))

    last_exc: Exception | None = None
    discovered_added = False
    client = get_shared_http_client()
    idx = 0
    while idx < len(candidates):
        cand_model = candidates[idx]
        idx += 1
        try:
            payload: dict[str, Any] = {
                "model": cand_model,
                "messages": messages,
                "temperature": 0.3,
                "max_tokens": 700,
            }
            # Strict json_object validation on gpt-oss / qwen often throws 400 json_validate_failed on Hindi text;
            # prompt instructions + _parse_llm_json extract clean JSON reliably without forcing schema mode.
            if "llama" in cand_model.lower() and "guard" not in cand_model.lower():
                payload["response_format"] = {"type": "json_object"}
            if "gpt-oss" in cand_model.lower():
                payload["reasoning_effort"] = "low"
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code == 400 and (
                "response_format" in resp.text
                or "reasoning_effort" in resp.text
                or "json_validate_failed" in resp.text
            ):
                payload.pop("response_format", None)
                payload.pop("reasoning_effort", None)
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
            if resp.status_code >= 400:
                logger.warning(
                    "Groq model %s HTTP %s: %s",
                    cand_model,
                    resp.status_code,
                    resp.text[:250],
                )
                if resp.status_code == 404 and not discovered_added:
                    discovered_added = True
                    try:
                        for dm in await _discover_groq_chat_models(api_key):
                            if dm not in candidates:
                                candidates.append(dm)
                    except Exception as disc_exc:
                        logger.warning("Groq model discovery failed: %s", disc_exc)
                resp.raise_for_status()
            data = resp.json()
            content = str(data["choices"][0]["message"]["content"] or "")
            if content.strip():
                _WORKING_GROQ_MODEL = cand_model
                return content, cand_model
        except Exception as exc:
            last_exc = exc
    assert last_exc is not None
    raise last_exc


async def transcribe_audio_with_groq(
    audio_bytes: bytes,
    *,
    api_key: str,
    filename: str = "caller.mp3",
    language: str = "hi",
    prompt: str = "",
) -> str:
    """Free Whisper STT using Groq's whisper-large-v3-turbo with silence filtering."""
    if not audio_bytes or len(audio_bytes) < 2500 or not api_key:
        return ""
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    form_data: dict[str, str] = {
        "model": "whisper-large-v3-turbo",
        "language": language,
        "response_format": "verbose_json",
        "temperature": "0",
    }
    if prompt.strip():
        form_data["prompt"] = prompt.strip()[:260]
    client = get_shared_http_client()
    resp = await client.post(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        data=form_data,
        files={"file": (filename, audio_bytes, "audio/mpeg")},
    )
    resp.raise_for_status()
    data = resp.json()
    text = str(data.get("text") or "").strip()
    if not text:
        return ""
    segments = data.get("segments") or []
    if segments and all(
        float(seg.get("no_speech_prob", 0.0)) > 0.78 for seg in segments if isinstance(seg, dict)
    ):
        logger.info("Filtered Whisper silence segment text=%r", text[:80])
        return ""
    norm_text = re.sub(r"[।.,!?\"'\s]+", " ", text.lower()).strip()
    if not norm_text or norm_text in _WHISPER_HALLUCINATIONS:
        logger.info("Filtered Whisper hallucination text=%r", text[:80])
        return ""
    if prompt.strip() and norm_text in prompt.lower():
        logger.info("Filtered Whisper prompt-echo text=%r", text[:80])
        return ""
    return text


async def _call_ollama_llm(
    *,
    base_url: str,
    model: str,
    system_prompt: str,
    history: list[dict[str, str]],
) -> str:
    endpoint = base_url.rstrip("/") + "/api/chat"
    messages = [{"role": "system", "content": system_prompt}] + history
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            endpoint,
            json={
                "model": model or "qwen2.5:3b",
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.35},
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return str((data.get("message") or {}).get("content") or "")


async def _call_gemini_text_llm(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    history: list[dict[str, str]],
) -> str:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    contents = []
    for msg in history:
        role = "model" if msg["role"] == "assistant" else "user"
        contents.append(types.Content(role=role, parts=[types.Part.from_text(text=msg["content"])]))
    resp = await client.aio.models.generate_content(
        model=model or "gemini-2.5-flash",
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.35,
            response_mime_type="application/json",
        ),
    )
    return str(resp.text or "")


def _match_products_from_text(text: str, products: list[Product]) -> list[Product]:
    low = (text or "").lower()
    low_norm = re.sub(r"\b(\d+)\s*(?:g|gm|gms|gram|grams)\b", r"\1gm", low)
    matches: list[Product] = []
    for p in products:
        p_low = p.name.lower()
        p_norm = re.sub(r"\b(\d+)\s*(?:g|gm|gms|gram|grams)\b", r"\1gm", p_low)
        if p_norm in low_norm:
            matches.append(p)
            continue
        # Match key product tokens (strictly require matching product keyword in p_norm!)
        if "milk" in low_norm and "milk" in p_norm:
            if "300" in low_norm and "300" in p_norm:
                matches.append(p)
            elif "275" in low_norm and "275" in p_norm:
                matches.append(p)
        elif "mawa" in low_norm and "mawa" in p_norm:
            matches.append(p)
        elif ("suji" in low_norm or "sooji" in low_norm) and "suji" in p_norm:
            matches.append(p)
        elif re.search(r"\b70\s*(?:gm)?\b", low_norm) and "70gm" in p_norm:
            matches.append(p)
        elif "gattu" in low_norm and "gattu" in p_norm:
            matches.append(p)
        elif "dry fruit" in low_norm and "rusk" in low_norm and "dry fruits rusk" in p_norm:
            matches.append(p)
        elif "dry fruit" in low_norm and "biscuit" in low_norm and "dry fruits biscuit" in p_norm:
            matches.append(p)
        elif "custom" in low_norm and "rusk" in low_norm and "custom" in p_norm:
            matches.append(p)
        elif ("nan khatai" in low_norm or "nankhatai" in low_norm or "khatai" in low_norm) and "nan khatai" in p_norm:
            matches.append(p)
        elif ("jeera" in low_norm or "khari" in low_norm) and "khari" in p_norm:
            matches.append(p)
    # Deduplicate preserving order
    seen: set[int] = set()
    uniq: list[Product] = []
    for p in matches:
        if p.id not in seen:
            uniq.append(p)
            seen.add(p.id)
    return uniq


def _extract_qty_and_unit(text: str) -> tuple[str, str]:
    low = (text or "").lower()
    m = _NUMBER_RE.search(low)
    qty = m.group(1) if m else ""
    if any(w in low for w in ("cb", "carton", "cartons", "कार्टन")):
        unit = "CB"
    elif any(w in low for w in ("box", "dabba", "डिब्ब", "डिब्बा", "डिब्बे")):
        unit = "डिब्बा"
    elif any(w in low for w in ("pkt", "packet", "पैकेट")):
        unit = "पैकेट"
    elif any(w in low for w in ("kg", "kilo", "किलो")):
        unit = "किलो"
    elif any(w in low for w in ("piece", "pcs", "पीस")):
        unit = "पीस"
    else:
        unit = "CB"
    return qty, unit


def _extract_delivery_by(text: str) -> str:
    low = (text or "").lower()
    for token, label in [
        ("aaj", "आज"),
        ("today", "आज"),
        ("आज", "आज"),
        ("kal", "कल तक"),
        ("tomorrow", "कल तक"),
        ("कल", "कल तक"),
        ("parso", "परसों"),
        ("परसों", "परसों"),
        ("subah", "कल सुबह"),
        ("सुबह", "सुबह"),
        ("shaam", "शाम तक"),
        ("शाम", "शाम तक"),
    ]:
        if token in low:
            return label
    return ""


def _run_builtin_priya_brain(
    *,
    user_text: str,
    products: list[Product],
    current_report: dict[str, Any],
    company_name: str,
    agent_name: str,
    distributor_name: str,
) -> tuple[str, bool, dict[str, Any]]:
    """
    Zero-key deterministic Priya Hindi/Hinglish demo brain grounded in the live DB catalogue
    and dashboard settings (company_name, agent_name, distributor_name, products).
    """
    text = (user_text or "").strip()
    low = text.lower()
    dist_ji = f"{distributor_name.strip()} जी" if distributor_name.strip() else "जी"
    report = dict(current_report)
    report["order_items"] = list(current_report.get("order_items") or [])

    # 1. Wrong number
    if any(k in low for k in ("wrong number", "galat number", "गलत नंबर", "nahi rehte", "main wo nahi")):
        report["call_status"] = "wrong_number"
        report["summary"] = f"गलत नंबर — {dist_ji} से संपर्क नहीं हो पाया।"
        return (
            f"माफ़ कीजिएगा जी। क्या आप बता सकते हैं कि {dist_ji} से कब बात हो सकती है या कोई दूसरा नंबर है? धन्यवाद।",
            True,
            report,
        )

    # 2. Busy / Call back later
    if any(k in low for k in ("busy", "baad mein", "baad me", "abhi nahi", "व्यस्त", "बाद में", "driving", "meeting")):
        time_match = re.search(r"(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे)?)", low)
        if time_match:
            cb_time = time_match.group(1).strip()
            report["call_status"] = "busy_callback"
            report["callback_time"] = cb_time
            report["summary"] = f"{dist_ji} व्यस्त थे, {cb_time} पर कॉल बैक करना है।"
            return (
                f"ठीक है {dist_ji}, मैं {cb_time} पर कॉल करती हूँ। धन्यवाद, आपका दिन शुभ हो!",
                True,
                report,
            )
        report["call_status"] = "busy_callback"
        report["summary"] = f"{dist_ji} अभी व्यस्त हैं, बाद में कॉल बैक करना है।"
        return (
            f"कोई बात नहीं {dist_ji}। मैं आपको कितने बजे कॉल करूँ?",
            False,
            report,
        )

    # If previous turn asked for callback time and user replies with a time
    if report.get("call_status") == "busy_callback" and not report.get("callback_time"):
        time_match = re.search(r"(\d{1,2}(?::\d{2})?\s*(?:am|pm|baje|बजे)?|shaam|subah|dopahar|शाम|सुबह|दोपहर)", low)
        if time_match:
            cb_time = time_match.group(1).strip()
            report["callback_time"] = cb_time
            report["summary"] = f"{dist_ji} व्यस्त थे, {cb_time} पर कॉल बैक करना है।"
            return (
                f"जी नोट कर लिया {dist_ji}, {cb_time} पर कॉल करती हूँ। धन्यवाद!",
                True,
                report,
            )

    # 3. Complaint
    if any(k in low for k in ("complaint", "shikayat", "शिकायत", "late", "delay", "kharab", "खराब", "damaged", "damage", "payment issue", "toota")):
        prev = report.get("complaint", "")
        report["complaint"] = f"{prev}; {text}".strip("; ") if prev else text
        report["summary"] = f"शिकायत दर्ज: {text[:90]}"
        return (
            "जी, आपको हुई परेशानी के लिए हमें खेद है। मैंने आपकी शिकायत नोट कर ली है — मैं यह अभी अपनी टीम को बता देती हूँ, वो आपसे जल्दी संपर्क करेंगे।",
            False,
            report,
        )

    # 4. Closing / confirmation after items already collected
    if report["order_items"] and (
        re.sub(r"[.!?\s]+", " ", low).strip() in {"nai", "nahi", "nahin", "no", "nope", "nothing", "नहीं", "जी नहीं", "ना"}
        or any(
            k in low
            for k in (
                "sahi hai",
                "confirm",
                "bas",
                "nahi aur",
                "aur kuch nahi",
                "kuch nahi",
                "done",
                "ok",
                "haan sahi",
                "सही है",
                "बस",
                "और कुछ नहीं",
                "कुछ नहीं",
                "धन्यवाद",
                "thank",
                "bata to diya",
                "bata diya",
            )
        )
    ):
        items_desc = ", ".join(
            f"{i['product']} के {i['quantity']} {i['unit']}" + (f" ({i['delivery_by']})" if i.get("delivery_by") else "")
            for i in report["order_items"]
        )
        report["order_received"] = True
        report["summary"] = f"ऑर्डर प्राप्त: {items_desc}"
        return (
            f"तो आपका ऑर्डर कन्फ़र्म है: {items_desc}। धन्यवाद {dist_ji}, आपका दिन अच्छा रहे!",
            True,
            report,
        )

    # 5. No order today
    if not report["order_items"] and any(
        k in low for k in ("nai", "nahi", "no order", "koi order nahi", "aaj nahi", "नहीं", "कुछ नहीं", "nahin", "nothing")
    ):
        report["order_received"] = False
        report["summary"] = f"आज {dist_ji} का कोई ऑर्डर नहीं है।"
        return (
            f"कोई बात नहीं {dist_ji}। अगर दिन में कुछ चाहिए हो तो हमें बता दीजिएगा। धन्यवाद, आपका दिन अच्छा रहे!",
            True,
            report,
        )

    # 6. Milk Rusk size disambiguation rule
    if "milk" in low and "300" not in low and "275" not in low:
        return (
            f"{dist_ji}, Milk Rusk दो साइज़ में आता है — 300gm और 275gm। आपको कौन-सा साइज़ और कितने CB चाहिए?",
            False,
            report,
        )

    # 7. Rate / Scheme / Stock question
    is_question = any(k in low for k in ("rate", "price", "kitne", "kya bhaav", "scheme", "discount", "stock", "available", "रेट", "स्कीम", "स्टॉक", "डिस्काउंट"))
    matched = _match_products_from_text(text, products)
    if is_question:
        if any(k in low for k in ("scheme", "discount", "credit", "स्कीम", "डिस्काउंट", "उधार")):
            prev_q = report.get("questions_to_answer", "")
            report["questions_to_answer"] = f"{prev_q}; {text}".strip("; ") if prev_q else text
            report["summary"] = f"रेट/स्कीम सवाल नोट किया: {text[:80]}"
            return (
                "मैं कन्फ़र्म करके आपको बताती हूँ। मैंने यह नोट कर लिया है। आज के लिए कोई ऑर्डर लिखूँ क्या?",
                False,
                report,
            )
        if matched:
            p = matched[0]
            rate_str = format_inr(p.final_price_inr)
            return (
                f"{p.name} ({p.model}) का रेट {rate_str} प्रति CB टैक्स सहित है। क्या इसका ऑर्डर जोड़ दूँ?",
                False,
                report,
            )
        prev_q = report.get("questions_to_answer", "")
        report["questions_to_answer"] = f"{prev_q}; {text}".strip("; ") if prev_q else text
        return (
            "इसकी जानकारी मेरी लिस्ट में नहीं है, मैं कन्फ़र्म करके आपको बताती हूँ। और कोई ऑर्डर या सवाल है?",
            False,
            report,
        )

    # 8. Order matching from live DB catalogue
    if matched:
        qty, unit = _extract_qty_and_unit(text)
        delivery_by = _extract_delivery_by(text)
        if not qty:
            names = ", ".join(p.name for p in matched[:2])
            return (
                f"जी {dist_ji}, {names} के कितने {unit} लिखूँ और डिलीवरी कब तक चाहिए?",
                False,
                report,
            )
        added_parts = []
        for p in matched:
            item = {
                "product": p.name,
                "quantity": qty,
                "unit": unit,
                "delivery_by": delivery_by or "कल तक",
                "notes": f"{p.model} @ {format_inr(p.final_price_inr)}/CB",
            }
            report["order_items"].append(item)
            report["order_received"] = True
            added_parts.append(f"{p.name} के {qty} {unit}")
        added_str = ", ".join(added_parts)
        report["summary"] = f"ऑर्डर नोट हो रहा है: {len(report['order_items'])} आइटम।"
        return (
            f"जी नोट कर लिया: {added_str}। और कुछ जोड़ना है?",
            False,
            report,
        )

    # 9. Out-of-catalogue item request ("लिस्ट से बाहर")
    qty, unit = _extract_qty_and_unit(text)
    if qty or any(k in low for k in ("order", "chahiye", "bhej", "bhejna", "daal do", "likh", "चाहिए", "ऑर्डर", "भेज", "लिख")):
        report["order_items"].append(
            {
                "product": text[:80],
                "quantity": qty or "1",
                "unit": unit,
                "delivery_by": _extract_delivery_by(text),
                "notes": "लिस्ट से बाहर",
            }
        )
        report["order_received"] = True
        report["summary"] = f"ऑर्डर नोट (लिस्ट से बाहर आइटम सहित): {len(report['order_items'])} आइटम।"
        return (
            f"जी मैंने यह नोट कर लिया है (लिस्ट से बाहर मार्क करके टीम को भेज दूँगी)। और कुछ जोड़ना है?",
            False,
            report,
        )

    # 10. Greeting / generic fallback
    if any(k in low for k in ("hello", "hi", "namaste", "good morning", "हेलो", "नमस्ते", "गुड मॉर्निंग")):
        return (
            f"गुड मॉर्निंग {dist_ji}! मैं {agent_name} बोल रही हूँ {company_name} से। आज {report['date']} के लिए कोई ऑर्डर है क्या?",
            False,
            report,
        )

    return (
        f"जी {dist_ji}, कृपया बताइए आज कौन-सा प्रोडक्ट और कितने CB लिखूँ, या कोई और जानकारी चाहिए?",
        False,
        report,
    )


async def generate_free_brain_reply(
    *,
    store: StoreSetting | None,
    products: list[Product],
    system_instruction: str,
    history: list[dict[str, str]],
    user_text: str,
    current_report: dict[str, Any],
    company_name: str,
    distributor_name: str,
) -> tuple[str, bool, dict[str, Any], str]:
    """
    Returns (reply_text, should_end_call, updated_report_json, provider_used).
    """
    settings = get_settings()
    selected = (
        (store.free_llm_provider if store and getattr(store, "free_llm_provider", None) else "auto")
        .strip()
        .lower()
    )
    groq_key = (
        (store.groq_api_key.strip() if store and getattr(store, "groq_api_key", None) else "")
        or settings.groq_api_key
    )
    groq_model = (
        (store.groq_model.strip() if store and getattr(store, "groq_model", None) else "")
        or settings.groq_model
        or "llama-3.3-70b-versatile"
    )
    ollama_url = (
        (store.ollama_base_url.strip() if store and getattr(store, "ollama_base_url", None) else "")
        or settings.ollama_base_url
        or "http://localhost:11434"
    )
    ollama_model = (
        (store.ollama_model.strip() if store and getattr(store, "ollama_model", None) else "")
        or settings.ollama_model
        or "qwen2.5:3b"
    )
    agent_name = (
        store.agent_name.strip()
        if store and getattr(store, "agent_name", None) and store.agent_name.strip()
        else DEFAULT_AGENT_NAME
    )

    wrapped_system = _llm_json_wrapper_instruction(system_instruction, current_report)
    conv = list(history) + [{"role": "user", "content": user_text}]

    order = [selected] if selected in {"groq", "ollama", "gemini_text", "demo_builtin"} else ["groq", "ollama", "gemini_text", "demo_builtin"]
    # Always guarantee fallback to built-in demo brain if a selected provider fails
    if "demo_builtin" not in order:
        order.append("demo_builtin")

    for provider in order:
        try:
            if provider == "groq" and groq_key:
                raw, used_model = await _call_groq_llm(
                    api_key=groq_key,
                    model=groq_model,
                    system_prompt=wrapped_system,
                    history=conv,
                )
                reply, should_end, patch = _parse_llm_json(raw)
                if reply:
                    return reply, should_end, _merge_report(current_report, patch), f"groq ({used_model})"

            if provider == "ollama" and ollama_url:
                if selected != "ollama" and settings.render_external_url and "localhost" in ollama_url:
                    continue
                raw = await _call_ollama_llm(
                    base_url=ollama_url,
                    model=ollama_model,
                    system_prompt=wrapped_system,
                    history=conv,
                )
                reply, should_end, patch = _parse_llm_json(raw)
                return reply, should_end, _merge_report(current_report, patch), f"ollama ({ollama_model})"

            if provider == "gemini_text" and settings.gemini_api_key:
                raw = await _call_gemini_text_llm(
                    api_key=settings.gemini_api_key,
                    model=settings.gemini_summary_model or "gemini-2.5-flash",
                    system_prompt=wrapped_system,
                    history=conv,
                )
                reply, should_end, patch = _parse_llm_json(raw)
                return reply, should_end, _merge_report(current_report, patch), f"gemini_text ({settings.gemini_summary_model})"

            if provider == "demo_builtin":
                reply, should_end, updated = _run_builtin_priya_brain(
                    user_text=user_text,
                    products=products,
                    current_report=current_report,
                    company_name=company_name,
                    agent_name=agent_name,
                    distributor_name=distributor_name,
                )
                return reply, should_end, updated, "demo_builtin (free)"
        except Exception as exc:
            logger.warning("Free LLM provider '%s' failed: %s — trying next", provider, exc)

    reply, should_end, updated = _run_builtin_priya_brain(
        user_text=user_text,
        products=products,
        current_report=current_report,
        company_name=company_name,
        agent_name=agent_name,
        distributor_name=distributor_name,
    )
    return reply, should_end, updated, "demo_builtin (free)"


async def synthesize_edge_tts_mp3(
    text: str, voice: str = "hi-IN-SwaraNeural", timeout_seconds: float = 5.0
) -> tuple[bytes | None, str | None]:
    """
    Generate free neural Hindi/Indian-English MP3 audio via Microsoft Edge TTS (`edge-tts`)
    bounded by a strict timeout so live phone webhooks never stall.
    """
    import asyncio

    clean = (text or "").strip()
    if not clean:
        return None, "empty_text"
    try:
        import edge_tts  # type: ignore
    except ImportError:
        return None, "edge_tts_not_installed"

    async def _run_tts() -> bytes:
        try:
            communicate = edge_tts.Communicate(
                text=clean,
                voice=voice or "hi-IN-SwaraNeural",
                volume="+65%",
                rate="+8%",
                pitch="+3Hz",
            )
        except TypeError:
            communicate = edge_tts.Communicate(text=clean, voice=voice or "hi-IN-SwaraNeural")
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        return b"".join(chunks)

    try:
        audio = await asyncio.wait_for(_run_tts(), timeout=timeout_seconds)
        if not audio:
            return None, "empty_audio"
        return audio, None
    except asyncio.TimeoutError:
        logger.warning("edge-tts timed out after %.1fs — using Plivo <Speak> fallback", timeout_seconds)
        return None, "edge_tts_timeout"
    except Exception as exc:
        logger.warning("edge-tts synthesis failed: %s", exc)
        return None, str(exc)


async def probe_free_voice_status(store: StoreSetting | None = None) -> dict[str, Any]:
    """Report readiness of zero-cost demo voice stack (LLM, STT, TTS)."""
    settings = get_settings()
    try:
        import edge_tts  # type: ignore  # noqa: F401
        edge_installed = True
    except ImportError:
        edge_installed = False

    groq_ready = bool(
        (store.groq_api_key.strip() if store and getattr(store, "groq_api_key", None) else "")
        or settings.groq_api_key
    )
    ollama_url = (
        (store.ollama_base_url.strip() if store and getattr(store, "ollama_base_url", None) else "")
        or settings.ollama_base_url
    )
    ollama_ready = False
    if ollama_url:
        try:
            async with httpx.AsyncClient(timeout=1.2) as client:
                r = await client.get(ollama_url.rstrip("/") + "/api/tags")
                ollama_ready = r.status_code == 200
        except Exception:
            ollama_ready = False

    return {
        "mode": (store.voice_engine_mode if store and getattr(store, "voice_engine_mode", None) else "free_demo"),
        "selected_llm_provider": (store.free_llm_provider if store and getattr(store, "free_llm_provider", None) else "auto"),
        "demo_builtin_ready": True,
        "groq_ready": groq_ready,
        "ollama_ready": ollama_ready,
        "gemini_text_ready": bool(settings.gemini_api_key),
        "edge_tts_installed": edge_installed,
        "tts_provider": (store.free_tts_provider if store and getattr(store, "free_tts_provider", None) else "edge_tts"),
        "tts_voice": (store.free_tts_voice if store and getattr(store, "free_tts_voice", None) else settings.free_tts_voice),
        "stt_provider": "browser_web_speech_api",
        "stt_language": (store.free_stt_language if store and getattr(store, "free_stt_language", None) else settings.free_stt_language),
    }
