from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT_DIR = Path(__file__).resolve().parents[3]
BACKEND_DIR = Path(__file__).resolve().parents[2]

DEFAULT_STORE_NAME = "SDZ Foods Products"
DEFAULT_STORE_ADDRESS = "Available across India (Update office / depot address in Settings)"
DEFAULT_STORE_SUPPORT_EMAIL = ""
DEFAULT_DELIVERY_AVAILABILITY = (
    "Orders accepted in CB / Cartons for distributors across territories; "
    "dispatch & delivery timelines are confirmed by the SDZ Foods Products dispatch team."
)

_LEGACY_STORE_NAME_RE = re.compile(
    r"^\s*(?:smart[\s_-]*dukaan|shree\s+dm\s+electric(?:\s+company)?|(?:deific|diffic)[\s_-]*digital)"
    r"(?:\s*\([^)]*\))?(?:\s*[—-]?\s*ai\s+voice\s+(?:care|assistant))?\s*$",
    re.IGNORECASE,
)
_LEGACY_INLINE_BRAND_RE = re.compile(
    r"(?:smart[\s_-]*dukaan|shree\s+dm\s+electric(?:\s+company)?|(?:deific|diffic)[\s_-]*digital)",
    re.IGNORECASE,
)
_SHOP_PLACEHOLDER_RE = re.compile(r"\[(?:SHOP|COMPANY)\s*NAME\]", re.IGNORECASE)


def is_legacy_store_name(value: str | None) -> bool:
    cleaned = (value or "").strip()
    return not cleaned or bool(_LEGACY_STORE_NAME_RE.match(cleaned))


def is_legacy_store_address(value: str | None) -> bool:
    low = (value or "").strip().lower()
    return not low or any(
        marker in low
        for marker in (
            "electronics plaza",
            "sector 18",
            "noida",
            "coca-cola chauraha",
            "cocacola chauraha",
            "kanpur",
            "available pan-india & remote",
        )
    )


def resolve_store_name(
    value: str | None, fallback: str = DEFAULT_STORE_NAME
) -> str:
    """Resolve active shop name, upgrading legacy 'Smart Dukaan' defaults."""
    cleaned = (value or "").strip()
    if not is_legacy_store_name(cleaned):
        return cleaned
    fb = (fallback or "").strip()
    if not is_legacy_store_name(fb):
        return fb
    return DEFAULT_STORE_NAME


def resolve_store_address(
    value: str | None, fallback: str = DEFAULT_STORE_ADDRESS
) -> str:
    """Resolve active shop address, upgrading legacy Noida/Electronics Plaza defaults."""
    cleaned = (value or "").strip()
    if not is_legacy_store_address(cleaned):
        return cleaned
    fb = (fallback or "").strip()
    if not is_legacy_store_address(fb):
        return fb
    return DEFAULT_STORE_ADDRESS


def resolve_greeting_branding(
    text: str | None, store_name: str, default_template: str
) -> str:
    """Substitute `[SHOP NAME]` and any leftover 'Smart Dukaan' text with `store_name`."""
    raw = (text or "").strip() or default_template
    resolved = _SHOP_PLACEHOLDER_RE.sub(store_name, raw)
    if not is_legacy_store_name(store_name):
        resolved = _LEGACY_INLINE_BRAND_RE.sub(store_name, resolved)
    return resolved.strip()


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App & Network
    app_name: str = Field(
        default="SDZ Foods Products — AI Customer Care & Order Executive", alias="APP_NAME"
    )
    app_env: str = Field(default="development", alias="APP_ENV")
    host: str = Field(default="0.0.0.0", alias="HOST")
    port: int = Field(default=8000, alias="PORT")
    public_base_url: str = Field(default="http://localhost:8000", alias="PUBLIC_BASE_URL")
    render_external_url: str = Field(default="", alias="RENDER_EXTERNAL_URL")

    # Security & Admin Auth
    jwt_secret_key: str = Field(
        default="smart-dukaan-dev-secret-change-in-prod", alias="JWT_SECRET_KEY"
    )
    access_token_expire_minutes: int = Field(default=720, alias="ACCESS_TOKEN_EXPIRE_MINUTES")
    admin_username: str = Field(default="admin", alias="ADMIN_USERNAME")
    admin_password: str = Field(default="SmartDukaan@2026", alias="ADMIN_PASSWORD")
    allow_unsigned_dev_webhooks: bool = Field(
        default=False, alias="ALLOW_UNSIGNED_DEV_WEBHOOKS"
    )

    # Database & Redis
    database_url: str = Field(
        default=f"sqlite+aiosqlite:///{(BACKEND_DIR / 'smart_dukaan.db').as_posix()}",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")

    # Google Gemini Live API
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_live_model: str = Field(default="gemini-4-live", alias="GEMINI_LIVE_MODEL")
    gemini_api_version: str = Field(default="v1beta", alias="GEMINI_API_VERSION")
    gemini_voice_name: str = Field(default="Kore", alias="GEMINI_VOICE_NAME")
    gemini_summary_model: str = Field(
        default="gemini-2.5-flash", alias="GEMINI_SUMMARY_MODEL"
    )

    # Free Demo Voice Stack (Zero-Cost Brain / STT / TTS)
    groq_api_key: str = Field(default="", alias="GROQ_API_KEY")
    groq_model: str = Field(default="llama-3.3-70b-versatile", alias="GROQ_MODEL")
    ollama_base_url: str = Field(
        default="http://localhost:11434", alias="OLLAMA_BASE_URL"
    )
    ollama_model: str = Field(default="qwen2.5:3b", alias="OLLAMA_MODEL")
    free_tts_voice: str = Field(default="hi-IN-SwaraNeural", alias="FREE_TTS_VOICE")
    free_stt_language: str = Field(default="hi-IN", alias="FREE_STT_LANGUAGE")

    # Plivo Telephony (India Account Anchored in Mumbai Region)
    plivo_auth_id: str = Field(default="", alias="PLIVO_AUTH_ID")
    plivo_auth_token: str = Field(default="", alias="PLIVO_AUTH_TOKEN")
    plivo_phone_number: str = Field(default="", alias="PLIVO_PHONE_NUMBER")
    plivo_stream_content_type: str = Field(
        default="audio/x-l16;rate=16000", alias="PLIVO_STREAM_CONTENT_TYPE"
    )
    plivo_l16_endianness: str = Field(default="little", alias="PLIVO_L16_ENDIANNESS")
    manager_phone_number: str = Field(default="", alias="MANAGER_PHONE_NUMBER")
    owner_phone_number: str = Field(default="", alias="OWNER_PHONE_NUMBER")

    # Owner Notifications: WhatsApp Cloud API (Meta Graph v21.0)
    whatsapp_access_token: str = Field(default="", alias="WHATSAPP_ACCESS_TOKEN")
    whatsapp_phone_number_id: str = Field(default="", alias="WHATSAPP_PHONE_NUMBER_ID")
    whatsapp_api_version: str = Field(default="v21.0", alias="WHATSAPP_API_VERSION")
    whatsapp_template_name: str = Field(default="", alias="WHATSAPP_TEMPLATE_NAME")
    whatsapp_customer_template_name: str = Field(
        default="", alias="WHATSAPP_CUSTOMER_TEMPLATE_NAME"
    )

    # Owner Notifications: India DLT SMS
    sms_provider: str = Field(default="msg91", alias="SMS_PROVIDER")
    msg91_auth_key: str = Field(default="", alias="MSG91_AUTH_KEY")
    msg91_dlt_template_id: str = Field(default="", alias="MSG91_DLT_TEMPLATE_ID")
    msg91_sender_id: str = Field(default="SMRTDU", alias="MSG91_SENDER_ID")
    plivo_sms_sender_id: str = Field(default="", alias="PLIVO_SMS_SENDER_ID")
    owner_report_webhook_url: str = Field(default="", alias="OWNER_REPORT_WEBHOOK_URL")

    # Company Defaults (SDZ Foods Products)
    store_name: str = Field(default="SDZ Foods Products", alias="STORE_NAME")
    store_address: str = Field(
        default=DEFAULT_STORE_ADDRESS,
        alias="STORE_ADDRESS",
    )
    store_opening_hours: str = Field(
        default="Monday to Saturday, 9:00 AM to 7:00 PM IST (Morning Distributor Calls)",
        alias="STORE_OPENING_HOURS",
    )
    store_support_email: str = Field(
        default="", alias="STORE_SUPPORT_EMAIL"
    )
    store_contact_number: str = Field(default="", alias="STORE_CONTACT_NUMBER")
    store_whatsapp_number: str = Field(default="", alias="STORE_WHATSAPP_NUMBER")
    store_brands_dealt_in: str = Field(
        default=(
            "Milk Rusk (300gm & 275gm), Mawa Rusk 350gm, 70gm Rusk, Gattu Rusk 300gm, "
            "Dry Fruits Rusk 400gm, Custom Rusk 300gm, Suji Rusk 350gm, "
            "Biscuits & Nan Khatai 250gm, Dry Fruits Biscuits 250gm, Jeera (Khari) 180gm (CB/Carton Wholesale Supply)"
        ),
        alias="STORE_BRANDS_DEALT_IN",
    )
    store_delivery_availability: str = Field(
        default=DEFAULT_DELIVERY_AVAILABILITY,
        alias="STORE_DELIVERY_AVAILABILITY",
    )
    store_payment_options: str = Field(
        default="Tax-inclusive CB/Carton distributor rates effective 10-10-2026; credit, schemes, and payment terms are confirmed by the SDZ Foods Products team.",
        alias="STORE_PAYMENT_OPTIONS",
    )
    store_business_info: str = Field(
        default=(
            "SDZ Foods Products supplies wholesale Rusks, Biscuits, Nan Khatai, and Jeera Khari in CB/Cartons "
            "to distributors across India with Priya AI daily morning order calling and customer care."
        ),
        alias="STORE_BUSINESS_INFO",
    )
    recording_notice_enabled: bool = Field(
        default=False, alias="RECORDING_NOTICE_ENABLED"
    )

    @field_validator("app_name", mode="before")
    @classmethod
    def _upgrade_legacy_app_name(cls, v: object) -> str:
        text = str(v or "").strip()
        if not text or _LEGACY_INLINE_BRAND_RE.search(text):
            return f"{DEFAULT_STORE_NAME} — AI Customer Care & Order Executive"
        return text

    @field_validator("store_name", mode="before")
    @classmethod
    def _upgrade_legacy_store_name(cls, v: object) -> str:
        return resolve_store_name(str(v) if v is not None else None)

    @field_validator("store_address", mode="before")
    @classmethod
    def _upgrade_legacy_store_address(cls, v: object) -> str:
        return resolve_store_address(str(v) if v is not None else None)

    @field_validator("store_support_email", mode="before")
    @classmethod
    def _upgrade_legacy_email(cls, v: object) -> str:
        text = str(v or "").strip()
        if text.lower() in {
            "support@smartdukaan.in",
            "support@shreedmelectric.in",
        }:
            return DEFAULT_STORE_SUPPORT_EMAIL
        return text

    @field_validator("store_brands_dealt_in", mode="before")
    @classmethod
    def _upgrade_legacy_capabilities(cls, v: object) -> str:
        text = str(v or "").strip()
        low = text.lower()
        if not text or any(
            b in low
            for b in (
                "havells",
                "polycab",
                "crompton",
                "finolex",
                "mobile apps (android",
                "whatsapp automation",
                "whole & ground spices",
                "chakki fresh atta",
                "fresh eggless & cream cakes",
            )
        ):
            return (
                "Milk Rusk (300gm & 275gm), Mawa Rusk 350gm, 70gm Rusk, Gattu Rusk 300gm, "
                "Dry Fruits Rusk 400gm, Custom Rusk 300gm, Suji Rusk 350gm, "
                "Biscuits & Nan Khatai 250gm, Dry Fruits Biscuits 250gm, Jeera (Khari) 180gm (CB/Carton Wholesale Supply)"
            )
        return text

    @field_validator("store_delivery_availability", mode="before")
    @classmethod
    def _upgrade_legacy_delivery(cls, v: object) -> str:
        text = str(v or "").strip()
        low = text.lower()
        if not text or any(
            m in low
            for m in (
                "ncr/city",
                "kanpur",
                "android/ios mobile apps",
                "workflow automations",
                "personal, retail, wholesale, and business orders accepted across india",
                "bulk party bakery orders accepted",
            )
        ):
            return DEFAULT_DELIVERY_AVAILABILITY
        return text

    @field_validator("store_business_info", mode="before")
    @classmethod
    def _upgrade_legacy_business_info(cls, v: object) -> str:
        text = str(v or "").strip()
        low = text.lower()
        if not text or any(
            m in low
            for m in (
                "electrical goods supplier",
                "diffic digital",
                "deific digital",
                "quality packaged food products",
                "custom celebration cakes",
            )
        ):
            return (
                "SDZ Foods Products supplies wholesale Rusks, Biscuits, Nan Khatai, and Jeera Khari in CB/Cartons "
                "to distributors across India with Priya AI daily morning order calling and customer care."
            )
        return text

    @property
    def normalized_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql+asyncpg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://"):
            url = "postgresql+asyncpg://" + url[len("postgresql://") :]

        if url.startswith("postgresql+asyncpg://"):
            parts = urlsplit(url)
            if parts.query:
                kept = [
                    (k, v)
                    for k, v in parse_qsl(parts.query, keep_blank_values=True)
                    if k.lower() not in {"sslmode", "channel_binding"}
                ]
                url = urlunsplit(
                    (parts.scheme, parts.netloc, parts.path, urlencode(kept), parts.fragment)
                )
        return url

    @property
    def database_requires_ssl(self) -> bool:
        parts = urlsplit(self.database_url.strip())
        params = {k.lower(): v.lower() for k, v in parse_qsl(parts.query)}
        return params.get("sslmode") in {"require", "verify-ca", "verify-full"}

    @property
    def normalized_public_base_url(self) -> str:
        base = self.public_base_url.rstrip("/")
        if base in {"", "http://localhost:8000"} and self.render_external_url:
            return self.render_external_url.rstrip("/")
        return base

    @property
    def ws_public_base_url(self) -> str:
        base = self.normalized_public_base_url
        if base.startswith("https://"):
            return "wss://" + base[len("https://") :]
        if base.startswith("http://"):
            return "ws://" + base[len("http://") :]
        return base

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
