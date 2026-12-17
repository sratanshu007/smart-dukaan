from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import inspect, select, text

from app.core.config import get_settings
import app.db.base as db_base
from app.db.base import AsyncSessionLocal, init_db
from app.db.models import CallbackRequest, CustomerEnquiry, NotificationDelivery, Product, StoreSetting
from app.db.seed import LEGACY_ELECTRICAL_GREETING, LEGACY_ELECTRONICS_GREETING, ensure_seed_data
from app.tools.store_tools import (
    ToolRuntimeContext,
    execute_gemini_tool,
    get_gemini_tool_declarations,
    get_store_information,
    record_owner_message_and_callback,
    save_business_lead,
    send_customer_whatsapp_summary,
)
from app.voice.prompts import build_smart_dukaan_system_instruction


async def test_deific_digital_catalog_master_prompt_leads_and_owner_messages(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)

        solutions = list(
            (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
        )
        assert len(solutions) >= 10
        categories = {p.category for p in solutions}
        assert {
            "Mobile Applications",
            "Web Applications",
            "Custom CRM & Dashboards",
            "WhatsApp Automation",
            "AI Calling & Voice Agents",
            "Invoice & Workflow Automation",
        }.issubset(categories)

        # Gemini search_services omits pricing and enforces Deific Digital scope policy
        search_res = await execute_gemini_tool(
            "search_services",
            {"query": "WhatsApp automation CRM"},
            ToolRuntimeContext(),
        )
        assert search_res["found"] is True
        assert all("selling_price_inr" not in s for s in search_res["services"])
        assert "exact pricing and delivery timeline" in search_res["policy"].lower()

        info = await get_store_information(db)
        assert info["company_name"] == "Deific Digital"
        assert info["opening_hours"]
        assert info["core_offerings"]

        # Master Prompt integrity checks (all key sections)
        store = await db.get(StoreSetting, 1)
        prompt = build_smart_dukaan_system_instruction(store, caller_number="+919876543210")
        assert (
            "Hello! Thank you for calling Deific Digital. I am your AI Assistant. "
            "Could you please tell me what kind of application you want to build "
            "or what type of automation you need for your business?"
        ) in prompt
        assert "IVR and Recorded Calls" in prompt
        assert "Telemarketing and Promotional Calls" in prompt
        assert "Time-Wasting and Irrelevant Conversations" in prompt
        assert "Of course, I understand. They are currently busy and unable to answer the call at the moment." in prompt
        assert "The exact pricing and delivery timeline can only be confirmed after understanding your complete requirements." in prompt
        assert "+919876543210" in prompt
        assert "end_call" in prompt

        # Save structured Deific Digital Lead (Section 11 Checklist)
        ctx = ToolRuntimeContext(caller_number="+919876543210")
        lead = await save_business_lead(
            db,
            ctx=ctx,
            customer_name="Ankit Verma",
            phone_number="+919876543210",
            alternate_phone="+919811112222",
            email="ankit@vermaenterprise.in",
            requirement_type="Both",
            application_or_automation_details="Custom Web CRM & WhatsApp Lead Automation",
            platform_target="Web Dashboard + WhatsApp Cloud API",
            business_problem="Sales team loses incoming leads tracked in spreadsheets",
            expected_solution="Centralized CRM with instant WhatsApp follow-up",
            important_features="Lead assignment, auto-followup, daily reports",
            current_workflow_tools="Google Sheets and manual WhatsApp",
            requirement_summary="Custom Web CRM + WhatsApp automation for 15-person sales team",
            customer_confirmed=True,
            callback_requested=True,
        )
        assert lead["saved"] is True
        assert lead["lead_id"].startswith("DD-")
        assert lead["customer_confirmed"] is True
        assert lead["owner_notification_delivered"] is False
        assert all(n["status"] == "pending" for n in lead["notifications"])

        # Section 7 Owner Message & Callback Flow
        owner_msg = await record_owner_message_and_callback(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543210"),
            customer_name="Rohan Kapoor",
            phone_number="+919876543210",
            message="Please ask the Deific Digital founder to call me back regarding our enterprise AI calling project.",
            priority="urgent",
        )
        assert owner_msg["saved"] is True
        assert owner_msg["lead_id"].startswith("DD-")

        cb_row = await db.get(CallbackRequest, owner_msg["callback_id"])
        assert cb_row is not None
        assert "enterprise AI calling" in cb_row.reason

        # Customer WhatsApp summary respects configured credentials truthfully
        monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test_wa_token")
        monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1234567890")
        get_settings.cache_clear()

        class FakeResp:
            status_code = 200
            content = b'{"messages":[{"id":"wamid.dd123"}]}'
            text = content.decode()

            def json(self):
                return {"messages": [{"id": "wamid.dd123"}]}

        with patch("app.services.notifications.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=FakeResp())
            mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)

            wa_sent = await send_customer_whatsapp_summary(
                db,
                ctx=ctx,
                whatsapp_number="+919876543210",
                enquiry_code=lead["lead_id"],
            )
        get_settings.cache_clear()
        assert wa_sent["sent"] is True
        assert wa_sent["provider_message_id"] == "wamid.dd123"

        saved_lead = (
            await db.execute(
                select(CustomerEnquiry).where(CustomerEnquiry.enquiry_code == lead["lead_id"])
            )
        ).scalar_one()
        assert saved_lead.email == "ankit@vermaenterprise.in"
        assert saved_lead.alternate_phone == "+919811112222"
        assert saved_lead.requirement_type == "Both"


async def test_legacy_brand_and_electrical_catalog_migration_to_deific_digital(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        db.add(
            StoreSetting(
                id=1,
                store_name="Shree DM Electric Company",
                address="Coca-Cola Chauraha, Kanpur, Uttar Pradesh",
                greeting_text=LEGACY_ELECTRICAL_GREETING,
                brands_dealt_in="Philips, Havells, Polycab, Crompton",
            )
        )
        db.add(
            Product(
                sku="SD-LED-001",
                name="Legacy Electrical Panel",
                brand="Philips",
                model="18W",
                category="LED Panel Lights",
                price_inr=Decimal("650"),
                final_price_inr=Decimal("550"),
                stock_quantity=50,
                in_stock=True,
                is_demo_data=True,
                is_active=True,
            )
        )
        await db.commit()

        await ensure_seed_data(db)

        store = await db.get(StoreSetting, 1)
        assert store is not None
        assert store.store_name == "Deific Digital"
        assert "Thank you for calling [COMPANY NAME]" in store.greeting_text
        assert "Mobile Apps" in store.brands_dealt_in

        old_led = (
            await db.execute(select(Product).where(Product.sku == "SD-LED-001"))
        ).scalar_one_or_none()
        assert old_led is None

    # Verify legacy env variables upgrade to Deific Digital while custom names still work
    monkeypatch.setenv("STORE_NAME", "Smart Dukaan")
    monkeypatch.setenv("STORE_ADDRESS", "Sector 18, Noida")
    get_settings.cache_clear()
    assert get_settings().store_name == "Deific Digital"

    monkeypatch.setenv("STORE_NAME", "Shree DM Electric Company")
    get_settings.cache_clear()
    assert get_settings().store_name == "Deific Digital"

    monkeypatch.setenv("STORE_NAME", "Diffic Digital")
    get_settings.cache_clear()
    assert get_settings().store_name == "Deific Digital"

    monkeypatch.setenv("STORE_NAME", "Acme Automation Labs")
    get_settings.cache_clear()
    assert get_settings().store_name == "Acme Automation Labs"
    assert LEGACY_ELECTRONICS_GREETING
    get_settings.cache_clear()


async def test_gemini_tool_declarations_and_additive_schema_upgrade() -> None:
    tools = get_gemini_tool_declarations()
    names = {fd.name for t in tools for fd in (t.function_declarations or [])}
    assert names == {
        "get_company_information",
        "search_services",
        "save_business_lead",
        "record_owner_message_and_callback",
        "send_customer_whatsapp_summary",
        "end_call",
    }

    async with db_base.engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE call_sessions (id INTEGER PRIMARY KEY, call_uuid VARCHAR(120) NOT NULL)"
            )
        )
        await conn.execute(
            text(
                "CREATE TABLE customer_enquiries (id INTEGER PRIMARY KEY, enquiry_code VARCHAR(24) NOT NULL)"
            )
        )
        await conn.execute(
            text(
                "CREATE TABLE notification_deliveries (id INTEGER PRIMARY KEY, channel VARCHAR(24) NOT NULL)"
            )
        )

    await init_db()

    async with db_base.engine.connect() as conn:
        cols_call = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("call_sessions")}
        )
        cols_enq = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("customer_enquiries")}
        )
        cols_notif = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("notification_deliveries")}
        )
    assert {"call_classification", "ended_by_ai", "end_call_reason"}.issubset(cols_call)
    assert {
        "alternate_phone",
        "email",
        "requirement_type",
        "platform_target",
        "business_problem",
        "expected_solution",
        "important_features",
        "current_workflow_tools",
        "customer_message",
        "lead_category",
    }.issubset(cols_enq)
    assert "recipient_type" in cols_notif
