from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import inspect, select, text

from app.core.config import get_settings
import app.db.base as db_base
from app.db.base import AsyncSessionLocal, init_db
from app.db.models import CustomerEnquiry, NotificationDelivery, Product, StoreSetting
from app.db.seed import LEGACY_ELECTRONICS_GREETING, ensure_seed_data
from app.tools.store_tools import (
    ToolRuntimeContext,
    create_customer_enquiry,
    execute_gemini_tool,
    get_gemini_tool_declarations,
    get_store_information,
    request_manager_callback,
    send_customer_whatsapp_summary,
)
from app.voice.prompts import build_smart_dukaan_system_instruction


async def test_seeded_electrical_catalogue_tools_and_whatsapp_flow(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)

        prods = list(
            (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
        )
        assert len(prods) >= 50
        categories = {p.category for p in prods}
        assert {
            "LED Panel Lights",
            "LED Bulbs & Battens",
            "Ceiling & Exhaust Fans",
            "Wires & Cables",
            "MCB & Distribution Boards",
            "Modular Switches & Sockets",
            "Inverters & Stabilizers",
            "Conduits & Accessories",
            "Water Heaters & Geysers",
            "Motors, Pumps & Industrial",
        }.issubset(categories)

        # Gemini live tools must omit pricing so assistant defers to quotation executive
        search_res = await execute_gemini_tool(
            "search_products",
            {"query": "18W LED panel light Philips"},
            ToolRuntimeContext(),
        )
        assert search_res["found"] is True
        assert any("Philips" in p["brand"] and "18W" in p["name"] for p in search_res["products"])
        assert all("selling_price_inr" not in p for p in search_res["products"])
        assert all("mrp_formatted" not in p for p in search_res["products"])

        wire_res = await execute_gemini_tool(
            "search_products",
            {"query": "2.5 sq mm Polycab wire"},
            ToolRuntimeContext(),
        )
        assert wire_res["found"] is True
        assert any("2.5 sq mm" in p["name"] for p in wire_res["products"])

        det = await execute_gemini_tool(
            "get_product_details",
            {"product_name_or_sku": "SD-LED-001"},
            ToolRuntimeContext(),
        )
        assert det["found"] is True
        assert "selling_price_inr" not in det["product"]

        stk = await execute_gemini_tool(
            "check_stock",
            {"product_name_or_sku": "Crompton Energion 1200mm"},
            ToolRuntimeContext(),
        )
        assert stk["found"] is True
        assert stk["in_stock"] is True
        assert "selling_price_formatted" not in stk

        # Store info covers all # BASIC SHOP INFORMATION items
        info = await get_store_information(db)
        assert info["store_name"] == "Shree DM Electric Company"
        assert "Coca-Cola Chauraha, Kanpur" in info["address"]
        assert info["opening_hours"]
        assert info["brands_dealt_in"]
        assert info["delivery_availability"]
        assert info["payment_options"]
        assert info["business_info"]
        assert len(info["available_categories"]) >= 10

        # Prompt integrity check
        store = await db.get(StoreSetting, 1)
        prompt = build_smart_dukaan_system_instruction(store, caller_number="+919876543210")
        assert "Namaste! Shree DM Electric Company mein aapka swagat hai. Main shop ki AI assistant bol rahi hoon." in prompt
        assert "Coca-Cola Chauraha, Kanpur" in prompt
        assert "experienced female sales receptionist" in prompt
        assert "Ask only one question at a time" in prompt
        assert "Hamari quotation executive aapko exact pricing share kar dengi." in prompt
        assert "+919876543210" in prompt

        # Create structured enquiry with all # ENQUIRY MANAGEMENT fields
        ctx = ToolRuntimeContext(caller_number="+919876543210")
        enq = await create_customer_enquiry(
            db,
            ctx=ctx,
            customer_name="Ramesh Verma",
            phone_number="+919876543210",
            whatsapp_number="+919876543210",
            product_interested="18W LED Panel Lights & Ceiling Fans",
            brand_preference="Philips or Havells",
            quantity=30,
            quantity_text="20 LED panel lights + 10 ceiling fans",
            specifications="18W round recessed cool daylight 6500K; 1200mm ceiling fans",
            project_application="Office Renovation",
            delivery_location="Kakadeo, Kanpur",
            additional_instructions="Need GST bill and delivery by Friday",
            requirement="20x 18W LED panel lights (Philips/Havells) and 10 ceiling fans for Kakadeo Kanpur office",
            customer_confirmed=True,
            follow_up_required=True,
        )
        assert enq["saved"] is True
        assert enq["enquiry_id"].startswith("SD-")
        assert enq["customer_confirmed"] is True
        assert all(n["status"] == "pending" for n in enq["notifications"])

        # Customer WhatsApp summary when credentials missing MUST NOT report sent=True
        wa_pending = await send_customer_whatsapp_summary(
            db,
            ctx=ctx,
            whatsapp_number="+919876543210",
            enquiry_code=enq["enquiry_id"],
        )
        assert wa_pending["sent"] is False
        assert wa_pending["status"] == "pending"
        assert wa_pending["manual_follow_up_flagged"] is True

        # Customer WhatsApp summary succeeds ONLY when Meta Cloud API returns 200
        monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test_wa_token")
        monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1234567890")
        get_settings.cache_clear()

        class FakeResp:
            status_code = 200
            content = b'{"messages":[{"id":"wamid.test123"}]}'
            text = content.decode()

            def json(self):
                return {"messages": [{"id": "wamid.test123"}]}

        with patch("app.services.notifications.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=FakeResp())
            mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)

            wa_sent = await send_customer_whatsapp_summary(
                db,
                ctx=ctx,
                whatsapp_number="+919876543210",
                enquiry_code=enq["enquiry_id"],
            )
        get_settings.cache_clear()

        assert wa_sent["sent"] is True
        assert wa_sent["status"] == "sent"
        assert wa_sent["provider_message_id"] == "wamid.test123"

        saved_enq = (
            await db.execute(
                select(CustomerEnquiry).where(CustomerEnquiry.enquiry_code == enq["enquiry_id"])
            )
        ).scalar_one()
        assert saved_enq.whatsapp_summary_sent is True
        assert saved_enq.customer_confirmed is True
        assert saved_enq.brand_preference == "Philips or Havells"
        assert saved_enq.delivery_location == "Kakadeo, Kanpur"

        # Manager / quotation callback
        cb = await request_manager_callback(
            db,
            ctx=ctx,
            customer_name="Ramesh Verma",
            reason="Talk to quotation executive",
            priority="high",
        )
        assert cb["scheduled"] is True

        notif_rows = list((await db.execute(select(NotificationDelivery))).scalars().all())
        assert any(n.recipient_type == "customer" and n.status == "sent" for n in notif_rows)
        assert any(n.recipient_type == "owner" and "Pending external setup" in (n.last_error or "") for n in notif_rows)


async def test_legacy_electronics_migration_cleanup() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        # Simulate pre-existing legacy consumer electronics DB state
        db.add(
            StoreSetting(
                id=1,
                store_name="Smart Dukaan",
                address="Shop 1, Electronics Plaza",
                greeting_text=LEGACY_ELECTRONICS_GREETING,
            )
        )
        db.add(
            Product(
                sku="SD-PHN-001",
                name="Legacy Smartphone",
                brand="Samsung",
                model="M35",
                category="Smartphones",
                price_inr=Decimal("20000"),
                final_price_inr=Decimal("18000"),
                stock_quantity=5,
                in_stock=True,
                is_demo_data=True,
                is_active=True,
            )
        )
        await db.commit()

        await ensure_seed_data(db)

        store = await db.get(StoreSetting, 1)
        assert store is not None
        assert store.store_name == "Shree DM Electric Company"
        assert "Coca-Cola Chauraha, Kanpur" in store.address
        assert "Main shop ki AI assistant bol rahi hoon" in store.greeting_text
        assert store.brands_dealt_in

        legacy_phone = (
            await db.execute(select(Product).where(Product.sku == "SD-PHN-001"))
        ).scalar_one_or_none()
        assert legacy_phone is None


async def test_legacy_env_overrides_and_mixed_case_greeting_upgrade(monkeypatch) -> None:
    monkeypatch.setenv("STORE_NAME", "Smart Dukaan")
    monkeypatch.setenv(
        "STORE_ADDRESS",
        "Shop No. 14, Ground Floor, Electrical Market, Sector 18, Noida, Uttar Pradesh 201301",
    )
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.store_name == "Shree DM Electric Company"
    assert settings.store_address == "Coca-Cola Chauraha, Kanpur, Uttar Pradesh"

    legacy_row = StoreSetting(
        id=1,
        store_name="smartdukaan",
        address="Sector 18, Noida",
        greeting_text="Namaste! smart dukaan mein aapka swagat hai.",
    )
    prompt = build_smart_dukaan_system_instruction(legacy_row)
    assert "Namaste! Shree DM Electric Company mein aapka swagat hai." in prompt
    assert "Coca-Cola Chauraha, Kanpur, Uttar Pradesh" in prompt
    assert "Smart Dukaan" not in prompt

    # Non-legacy custom store names continue to work unchanged
    monkeypatch.setenv("STORE_NAME", "Kanpur Electrical Mart")
    get_settings.cache_clear()
    assert get_settings().store_name == "Kanpur Electrical Mart"
    get_settings.cache_clear()


async def test_gemini_tool_declarations_and_additive_schema_upgrade() -> None:
    tools = get_gemini_tool_declarations()
    names = {fd.name for t in tools for fd in (t.function_declarations or [])}
    assert names == {
        "get_store_information",
        "search_products",
        "get_product_details",
        "check_stock",
        "create_customer_enquiry",
        "send_customer_whatsapp_summary",
        "request_manager_callback",
        "transfer_to_manager",
    }
    assert "get_product_price" not in names
    assert "recommend_products" not in names

    # Simulate legacy table schema missing new columns before init_db()
    async with db_base.engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE store_settings (id INTEGER PRIMARY KEY, store_name VARCHAR(160) NOT NULL)"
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
        cols_store = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("store_settings")}
        )
        cols_enq = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("customer_enquiries")}
        )
        cols_notif = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("notification_deliveries")}
        )
    assert {"official_whatsapp_number", "brands_dealt_in", "payment_options"}.issubset(cols_store)
    assert {
        "whatsapp_number",
        "brand_preference",
        "quantity_text",
        "specifications",
        "delivery_location",
        "whatsapp_summary_sent",
        "customer_confirmed",
        "follow_up_required",
    }.issubset(cols_enq)
    assert "recipient_type" in cols_notif
