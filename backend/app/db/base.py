from collections.abc import AsyncGenerator
import logging

from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def _build_engine() -> AsyncEngine:
    settings = get_settings()
    url = settings.normalized_database_url
    kwargs: dict = {"echo": False, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 300
        kwargs["pool_size"] = 10
        kwargs["max_overflow"] = 20
        if settings.database_requires_ssl:
            kwargs["connect_args"] = {"ssl": "require"}
    return create_async_engine(url, **kwargs)


engine: AsyncEngine = _build_engine()
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


_SCHEMA_COLUMN_MIGRATIONS: dict[str, list[tuple[str, str]]] = {
    "store_settings": [
        ("contact_number", "VARCHAR(48) NOT NULL DEFAULT ''"),
        ("official_whatsapp_number", "VARCHAR(48) NOT NULL DEFAULT ''"),
        ("brands_dealt_in", "TEXT NOT NULL DEFAULT ''"),
        ("delivery_availability", "TEXT NOT NULL DEFAULT ''"),
        ("payment_options", "TEXT NOT NULL DEFAULT ''"),
        ("business_info", "TEXT NOT NULL DEFAULT ''"),
        ("custom_system_prompt", "TEXT NOT NULL DEFAULT ''"),
        ("custom_catalogue_text", "TEXT NOT NULL DEFAULT ''"),
        ("agent_name", "VARCHAR(80) NOT NULL DEFAULT 'प्रिया'"),
        ("voice_engine_mode", "VARCHAR(32) NOT NULL DEFAULT 'gemini_live'"),
        ("free_llm_provider", "VARCHAR(32) NOT NULL DEFAULT 'auto'"),
        ("ollama_base_url", "VARCHAR(200) NOT NULL DEFAULT 'http://localhost:11434'"),
        ("ollama_model", "VARCHAR(120) NOT NULL DEFAULT 'qwen2.5:3b'"),
        ("groq_api_key", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("groq_model", "VARCHAR(120) NOT NULL DEFAULT 'llama-3.3-70b-versatile'"),
        ("free_tts_provider", "VARCHAR(32) NOT NULL DEFAULT 'edge_tts'"),
        ("free_tts_voice", "VARCHAR(120) NOT NULL DEFAULT 'hi-IN-SwaraNeural'"),
        ("free_stt_language", "VARCHAR(32) NOT NULL DEFAULT 'hi-IN'"),
    ],
    "call_sessions": [
        ("customer_name", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("customer_phone", "VARCHAR(48) NOT NULL DEFAULT ''"),
        ("direction", "VARCHAR(24) NOT NULL DEFAULT 'inbound'"),
        ("outbound_purpose", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("outbound_context", "TEXT NOT NULL DEFAULT ''"),
        ("outbound_opening_line", "TEXT NOT NULL DEFAULT ''"),
        ("plivo_request_uuid", "VARCHAR(120)"),
        ("distributor_id", "INTEGER"),
        ("distributor_city", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("call_outcome_status", "VARCHAR(32) NOT NULL DEFAULT ''"),
        ("callback_time", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("questions_to_answer", "TEXT NOT NULL DEFAULT ''"),
        ("report_json", "JSON"),
        ("related_enquiry_id", "INTEGER"),
        ("related_callback_id", "INTEGER"),
        ("document_contact_id", "INTEGER"),
        ("call_classification", "VARCHAR(48) NOT NULL DEFAULT 'genuine_inquiry'"),
        ("ended_by_ai", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("end_call_reason", "VARCHAR(200)"),
    ],
    "customer_enquiries": [
        ("whatsapp_number", "VARCHAR(48) NOT NULL DEFAULT ''"),
        ("alternate_phone", "VARCHAR(48) NOT NULL DEFAULT ''"),
        ("email", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("requirement_type", "VARCHAR(48) NOT NULL DEFAULT 'Application'"),
        ("platform_target", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("brand_preference", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("quantity_text", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("specifications", "TEXT NOT NULL DEFAULT ''"),
        ("business_problem", "TEXT NOT NULL DEFAULT ''"),
        ("expected_solution", "TEXT NOT NULL DEFAULT ''"),
        ("important_features", "TEXT NOT NULL DEFAULT ''"),
        ("current_workflow_tools", "TEXT NOT NULL DEFAULT ''"),
        ("customer_message", "TEXT NOT NULL DEFAULT ''"),
        ("lead_category", "VARCHAR(32) NOT NULL DEFAULT 'order'"),
        ("order_purpose", "VARCHAR(32) NOT NULL DEFAULT 'personal'"),
        ("business_name", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("delivery_city", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("delivery_state", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("delivery_pincode", "VARCHAR(16) NOT NULL DEFAULT ''"),
        ("unit_price_inr", "NUMERIC(10, 2)"),
        ("estimated_total_inr", "NUMERIC(12, 2)"),
        ("complaint_details", "TEXT NOT NULL DEFAULT ''"),
        ("order_reference", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("order_items_json", "JSON"),
        ("questions_to_answer", "TEXT NOT NULL DEFAULT ''"),
        ("callback_time", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("project_application", "VARCHAR(200) NOT NULL DEFAULT ''"),
        ("delivery_location", "VARCHAR(200) NOT NULL DEFAULT ''"),
        ("additional_instructions", "TEXT NOT NULL DEFAULT ''"),
        ("whatsapp_summary_sent", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("customer_confirmed", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("follow_up_required", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ],
    "notification_deliveries": [
        ("recipient_type", "VARCHAR(24) NOT NULL DEFAULT 'owner'"),
    ],
}


def _apply_additive_column_migrations(sync_conn) -> None:
    inspector = inspect(sync_conn)
    existing_tables = set(inspector.get_table_names())
    for table_name, columns in _SCHEMA_COLUMN_MIGRATIONS.items():
        if table_name not in existing_tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
        for col_name, col_ddl in columns:
            if col_name not in existing_cols:
                sync_conn.execute(
                    text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}")
                )
                logger.info("Added missing column %s.%s", table_name, col_name)


async def init_db() -> None:
    """Create database tables and safely apply additive column upgrades if needed."""
    from app.db import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_apply_additive_column_migrations)
    logger.info(
        "Database schema verified (%s)",
        get_settings().normalized_database_url.split("://")[0],
    )
