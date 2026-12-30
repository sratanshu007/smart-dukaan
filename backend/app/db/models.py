from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    brand: Mapped[str] = mapped_column(String(100), index=True)
    model: Mapped[str] = mapped_column(String(120), index=True)
    category: Mapped[str] = mapped_column(String(80), index=True)
    price_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0"))
    discount_label: Mapped[str] = mapped_column(String(160), default="")
    final_price_inr: Mapped[Decimal] = mapped_column(Numeric(10, 2), index=True)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0)
    in_stock: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    specifications: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    description: Mapped[str] = mapped_column(Text, default="")
    warranty: Mapped[str] = mapped_column(String(200), default="1 Year Manufacturer Warranty")
    highlights: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_demo_data: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class StoreSetting(Base):
    __tablename__ = "store_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    store_name: Mapped[str] = mapped_column(String(160), default="SDZ Foods Products")
    address: Mapped[str] = mapped_column(Text, default="")
    opening_hours: Mapped[str] = mapped_column(String(200), default="")
    support_email: Mapped[str] = mapped_column(String(160), default="")
    contact_number: Mapped[str] = mapped_column(String(48), default="")
    official_whatsapp_number: Mapped[str] = mapped_column(String(48), default="")
    brands_dealt_in: Mapped[str] = mapped_column(Text, default="")
    delivery_availability: Mapped[str] = mapped_column(Text, default="")
    payment_options: Mapped[str] = mapped_column(Text, default="")
    business_info: Mapped[str] = mapped_column(Text, default="")
    greeting_text: Mapped[str] = mapped_column(Text, default="")
    system_prompt_extra: Mapped[str] = mapped_column(Text, default="")
    custom_system_prompt: Mapped[str] = mapped_column(Text, default="")
    custom_catalogue_text: Mapped[str] = mapped_column(Text, default="")
    agent_name: Mapped[str] = mapped_column(String(80), default="प्रिया")
    voice_engine_mode: Mapped[str] = mapped_column(String(32), default="gemini_live")
    free_llm_provider: Mapped[str] = mapped_column(String(32), default="auto")
    ollama_base_url: Mapped[str] = mapped_column(
        String(200), default="http://localhost:11434"
    )
    ollama_model: Mapped[str] = mapped_column(String(120), default="qwen2.5:3b")
    groq_api_key: Mapped[str] = mapped_column(String(255), default="")
    groq_model: Mapped[str] = mapped_column(
        String(120), default="llama-3.3-70b-versatile"
    )
    free_tts_provider: Mapped[str] = mapped_column(String(32), default="edge_tts")
    free_tts_voice: Mapped[str] = mapped_column(
        String(120), default="hi-IN-SwaraNeural"
    )
    free_stt_language: Mapped[str] = mapped_column(String(32), default="hi-IN")
    recording_notice_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    recording_notice_text: Mapped[str] = mapped_column(Text, default="")
    gemini_model: Mapped[str] = mapped_column(String(120), default="gemini-4-live")
    gemini_voice: Mapped[str] = mapped_column(String(80), default="Kore")
    manager_name: Mapped[str] = mapped_column(String(120), default="SDZ Foods Team")
    manager_phone: Mapped[str] = mapped_column(String(32), default="")
    manager_available: Mapped[bool] = mapped_column(Boolean, default=True)
    owner_phone: Mapped[str] = mapped_column(String(32), default="")
    whatsapp_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sms_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    language_mode: Mapped[str] = mapped_column(String(64), default="auto-hi-en-hinglish")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class CallSession(Base):
    __tablename__ = "call_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_uuid: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    stream_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    caller_number: Mapped[str] = mapped_column(String(48), index=True, default="Unknown")
    called_number: Mapped[str] = mapped_column(String(48), default="")
    customer_name: Mapped[str] = mapped_column(String(160), default="")
    customer_phone: Mapped[str] = mapped_column(String(48), index=True, default="")
    direction: Mapped[str] = mapped_column(String(24), default="inbound")
    outbound_purpose: Mapped[str] = mapped_column(String(80), default="")
    outbound_context: Mapped[str] = mapped_column(Text, default="")
    outbound_opening_line: Mapped[str] = mapped_column(Text, default="")
    plivo_request_uuid: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    distributor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    distributor_city: Mapped[str] = mapped_column(String(120), default="")
    call_outcome_status: Mapped[str] = mapped_column(String(32), default="")
    callback_time: Mapped[str] = mapped_column(String(120), default="")
    questions_to_answer: Mapped[str] = mapped_column(Text, default="")
    report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    related_enquiry_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    related_callback_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    document_contact_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), index=True, default="ringing")
    detected_language: Mapped[str] = mapped_column(String(32), default="hinglish")
    recording_consent_announced: Mapped[bool] = mapped_column(Boolean, default=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    hangup_cause: Mapped[str | None] = mapped_column(String(120), nullable=True)
    call_classification: Mapped[str] = mapped_column(String(48), default="genuine_inquiry", index=True)
    ended_by_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    end_call_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    transfer_status: Mapped[str | None] = mapped_column(String(64), nullable=True)
    transfer_target: Mapped[str | None] = mapped_column(String(48), nullable=True)
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    customer_sentiment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tool_calls_count: Mapped[int] = mapped_column(Integer, default=0)
    gemini_model_used: Mapped[str] = mapped_column(String(120), default="gemini-4-live")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    transcripts: Mapped[list["CallTranscriptTurn"]] = relationship(
        back_populates="call_session", cascade="all, delete-orphan", order_by="CallTranscriptTurn.id"
    )
    enquiries: Mapped[list["CustomerEnquiry"]] = relationship(back_populates="call_session")


class CallTranscriptTurn(Base):
    __tablename__ = "call_transcript_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_session_id: Mapped[int] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="CASCADE"), index=True
    )
    speaker: Mapped[str] = mapped_column(String(24))  # caller | assistant | tool | system
    text: Mapped[str] = mapped_column(Text)
    language_hint: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tool_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    call_session: Mapped["CallSession"] = relationship(back_populates="transcripts")


class CustomerEnquiry(Base):
    __tablename__ = "customer_enquiries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enquiry_code: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    call_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    customer_name: Mapped[str] = mapped_column(String(160), default="Unknown Caller")
    phone_number: Mapped[str] = mapped_column(String(48), default="")
    alternate_phone: Mapped[str] = mapped_column(String(48), default="")
    email: Mapped[str] = mapped_column(String(160), default="")
    whatsapp_number: Mapped[str] = mapped_column(String(48), default="")
    requirement_type: Mapped[str] = mapped_column(String(48), default="Application")
    product_interested: Mapped[str] = mapped_column(String(200), default="")
    platform_target: Mapped[str] = mapped_column(String(160), default="")
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    brand_preference: Mapped[str] = mapped_column(String(160), default="")
    budget_inr: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    quantity_text: Mapped[str] = mapped_column(String(160), default="")
    specifications: Mapped[str] = mapped_column(Text, default="")
    business_problem: Mapped[str] = mapped_column(Text, default="")
    expected_solution: Mapped[str] = mapped_column(Text, default="")
    important_features: Mapped[str] = mapped_column(Text, default="")
    current_workflow_tools: Mapped[str] = mapped_column(Text, default="")
    customer_message: Mapped[str] = mapped_column(Text, default="")
    lead_category: Mapped[str] = mapped_column(String(32), default="order")
    order_purpose: Mapped[str] = mapped_column(String(32), default="personal")
    business_name: Mapped[str] = mapped_column(String(160), default="")
    delivery_city: Mapped[str] = mapped_column(String(100), default="")
    delivery_state: Mapped[str] = mapped_column(String(100), default="")
    delivery_pincode: Mapped[str] = mapped_column(String(16), default="")
    unit_price_inr: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    estimated_total_inr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    complaint_details: Mapped[str] = mapped_column(Text, default="")
    order_reference: Mapped[str] = mapped_column(String(80), default="")
    order_items_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    questions_to_answer: Mapped[str] = mapped_column(Text, default="")
    callback_time: Mapped[str] = mapped_column(String(120), default="")
    project_application: Mapped[str] = mapped_column(String(200), default="")
    delivery_location: Mapped[str] = mapped_column(String(200), default="")
    additional_instructions: Mapped[str] = mapped_column(Text, default="")
    requirement: Mapped[str] = mapped_column(Text, default="")
    ai_summary: Mapped[str] = mapped_column(Text, default="")
    action_required: Mapped[str] = mapped_column(String(200), default="SDZ Foods team order & enquiry follow-up")
    callback_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    whatsapp_summary_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    customer_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    follow_up_required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32), index=True, default="new")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    call_session: Mapped["CallSession | None"] = relationship(back_populates="enquiries")


class CallbackRequest(Base):
    __tablename__ = "callback_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enquiry_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_enquiries.id", ondelete="SET NULL"), nullable=True
    )
    call_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="SET NULL"), nullable=True
    )
    customer_name: Mapped[str] = mapped_column(String(160), default="Unknown Caller")
    phone_number: Mapped[str] = mapped_column(String(48), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    preferred_time: Mapped[str] = mapped_column(String(120), default="As soon as possible")
    priority: Mapped[str] = mapped_column(String(24), default="normal")
    assigned_manager_phone: Mapped[str] = mapped_column(String(48), default="")
    transfer_attempted: Mapped[bool] = mapped_column(Boolean, default=False)
    transfer_result: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True, default="pending")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    enquiry_id: Mapped[int | None] = mapped_column(
        ForeignKey("customer_enquiries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    callback_id: Mapped[int | None] = mapped_column(
        ForeignKey("callback_requests.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(24), index=True)  # whatsapp | sms
    provider: Mapped[str] = mapped_column(String(48))  # meta_cloud_api | msg91_dlt | plivo_sms
    recipient_type: Mapped[str] = mapped_column(String(24), default="owner")  # owner | customer
    recipient: Mapped[str] = mapped_column(String(48))
    message_body: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), index=True, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="plivo")
    endpoint: Mapped[str] = mapped_column(String(80))
    call_uuid: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Distributor(Base):
    __tablename__ = "distributors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), index=True)
    phone_number: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    city: Mapped[str] = mapped_column(String(120), default="")
    area: Mapped[str] = mapped_column(String(160), default="")
    preferred_call_time: Mapped[str] = mapped_column(String(64), default="09:30 AM")
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    last_called_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_call_status: Mapped[str] = mapped_column(String(48), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AdminUser(Base):
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="admin")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DocumentCampaign(Base):
    __tablename__ = "document_campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), default="Uploaded Contact List")
    filename: Mapped[str] = mapped_column(String(255), default="")
    mime_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    document_summary: Mapped[str] = mapped_column(Text, default="")
    call_topic: Mapped[str] = mapped_column(Text, default="")
    extractor_used: Mapped[str] = mapped_column(String(80), default="gemini-vision")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    contacts: Mapped[list["DocumentContact"]] = relationship(
        back_populates="campaign",
        cascade="all, delete-orphan",
        order_by="DocumentContact.id",
    )


class DocumentContact(Base):
    __tablename__ = "document_campaign_contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("document_campaigns.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(160), default="")
    phone_number: Mapped[str] = mapped_column(String(48), index=True)
    raw_phone: Mapped[str] = mapped_column(String(64), default="")
    city: Mapped[str] = mapped_column(String(120), default="")
    topic_or_purpose: Mapped[str] = mapped_column(String(240), default="")
    extracted_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    notes: Mapped[str] = mapped_column(Text, default="")
    call_status: Mapped[str] = mapped_column(String(32), index=True, default="pending")
    last_call_session_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    last_call_summary: Mapped[str] = mapped_column(Text, default="")
    last_call_outcome: Mapped[str] = mapped_column(String(64), default="")
    is_selected: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    campaign: Mapped["DocumentCampaign"] = relationship(back_populates="contacts")
