from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import inspect, select, text

from app.core.config import get_settings
import app.db.base as db_base
from app.db.base import AsyncSessionLocal, init_db
from app.db.models import CallbackRequest, CustomerEnquiry, Product, StoreSetting
from app.db.seed import LEGACY_ELECTRICAL_GREETING, LEGACY_ELECTRONICS_GREETING, ensure_seed_data
from app.tools.store_tools import (
    ToolRuntimeContext,
    calculate_order_total,
    create_customer_order,
    create_wholesale_enquiry,
    execute_gemini_tool,
    get_gemini_tool_declarations,
    get_store_information,
    log_customer_complaint,
    send_customer_whatsapp_summary,
)
from app.voice.prompts import build_smart_dukaan_system_instruction


async def test_sdz_foods_catalog_prompt_orders_wholesale_and_complaints(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)

        products = list(
            (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
        )
        assert len(products) >= 20
        categories = {p.category for p in products}
        assert {
            "Spices & Masalas",
            "Atta & Flours",
            "Basmati & Daily Rice",
            "Cooking Oils & Ghee",
            "Pulses & Dals",
            "Dry Fruits & Snacks",
        }.issubset(categories)

        # Approved pricing & pack size retrieval
        search_res = await execute_gemini_tool(
            "search_products",
            {"query": "Haldi Turmeric Powder"},
            ToolRuntimeContext(),
        )
        assert search_res["found"] is True
        assert any("Haldi" in p["name"] and p["approved_price_inr"] > 0 for p in search_res["products"])

        det = await execute_gemini_tool(
            "get_product_details",
            {"product_name_or_sku": "SDZ-SPC-001"},
            ToolRuntimeContext(),
        )
        assert det["found"] is True
        assert det["product"]["approved_price_inr"] == 140.0

        # Order total calculation works only for verified catalog items
        tot_ok = await calculate_order_total(
            db,
            items=[
                {"product_name_or_sku": "SDZ-SPC-001", "quantity": 3},
                {"product_name_or_sku": "SDZ-ATT-001", "quantity": 2},
            ],
        )
        assert tot_ok["verified_total_available"] is True
        assert tot_ok["order_total_inr"] == 1220.0

        tot_missing = await calculate_order_total(
            db,
            items=[{"product_name_or_sku": "NonExistent Spice Mix", "quantity": 2}],
        )
        assert tot_missing["verified_total_available"] is False

        info = await get_store_information(db)
        assert info["company_name"] == "SDZ Foods Products"
        assert info["opening_hours"]

        # Verify SDZ Foods Master Prompt content
        store = await db.get(StoreSetting, 1)
        prompt = build_smart_dukaan_system_instruction(store, caller_number="+919876543210")
        assert (
            "Namaste! SDZ Foods Products mein aapka swagat hai. "
            "Main aapki customer care executive hoon. "
            "Batayein, main aapki kya sahayata kar sakti hoon?"
        ) in prompt
        assert "Ji, maine aapki order details note kar li hain. Hamari team order availability aur final confirmation ke liye aapse contact karegi." in prompt
        assert "Ji, bulk order ke liye hamari sales team aapko special pricing aur available options ke baare mein guide karegi." in prompt
        assert "Ji, aapko hui pareshani ke liye humein khed hai." in prompt
        assert "Never collect OTP, passwords, PIN/CVV, or confidential banking information." in prompt
        assert "SDZ Foods Products se judne ke liye aapka bahut-bahut dhanyavaad." in prompt
        assert "+919876543210" in prompt

        # Section 4: Order Booking
        ctx = ToolRuntimeContext(caller_number="+919876543210")
        ord_res = await create_customer_order(
            db,
            ctx=ctx,
            customer_name="Amit Tiwari",
            phone_number="+919876543210",
            product_name="SDZ-SPC-001",
            quantity=5,
            order_purpose="retail",
            delivery_address="42/10 Ashok Nagar",
            city="Kanpur",
            state="Uttar Pradesh",
            pincode="208012",
            customer_confirmed=True,
        )
        assert ord_res["saved"] is True
        assert ord_res["order_request_id"].startswith("SDZ-")
        assert ord_res["verified_total_inr"] == 700.0
        assert all(n["status"] == "pending" for n in ord_res["notifications"])

        # Section 6: Wholesale Lead
        ws_res = await create_wholesale_enquiry(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543211"),
            business_name="Gupta Kirana Bhandar",
            customer_name="Suresh Gupta",
            phone_number="+919876543211",
            product_requirement="Chakki Atta 10kg and Mustard Oil 5L",
            approximate_quantity="50 sacks atta + 40 jars oil",
            delivery_city="Lucknow",
        )
        assert ws_res["saved"] is True
        assert ws_res["wholesale_lead_id"].startswith("SDZ-")

        # Section 7: Customer Complaint
        cmp_res = await log_customer_complaint(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543212"),
            customer_name="Priya Nair",
            phone_number="+919876543212",
            order_reference="SDZ-10001",
            complaint_details="Outer carton seal was damaged on delivery.",
        )
        assert cmp_res["saved"] is True
        cb = await db.get(CallbackRequest, cmp_res["callback_id"])
        assert cb is not None
        assert cb.priority == "urgent"

        # WhatsApp summary truthful when credentials set & Meta returns 200
        monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "test_wa_token")
        monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1234567890")
        get_settings.cache_clear()

        class FakeResp:
            status_code = 200
            content = b'{"messages":[{"id":"wamid.sdz123"}]}'
            text = content.decode()

            def json(self):
                return {"messages": [{"id": "wamid.sdz123"}]}

        with patch("app.services.notifications.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=FakeResp())
            mock_client_cls.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client_cls.return_value.__aexit__ = AsyncMock(return_value=False)

            wa_sent = await send_customer_whatsapp_summary(
                db,
                ctx=ctx,
                whatsapp_number="+919876543210",
                enquiry_code=ord_res["order_request_id"],
            )
        get_settings.cache_clear()
        assert wa_sent["sent"] is True
        assert wa_sent["provider_message_id"] == "wamid.sdz123"

        saved_order = (
            await db.execute(
                select(CustomerEnquiry).where(CustomerEnquiry.enquiry_code == ord_res["order_request_id"])
            )
        ).scalar_one()
        assert saved_order.delivery_city == "Kanpur"
        assert saved_order.delivery_pincode == "208012"
        assert saved_order.order_purpose == "retail"
        assert float(saved_order.estimated_total_inr) == 700.0


async def test_legacy_brands_and_catalogs_upgrade_cleanly_to_sdz_foods(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        db.add(
            StoreSetting(
                id=1,
                store_name="Deific Digital",
                address="Available Pan-India & Remote",
                greeting_text=LEGACY_ELECTRICAL_GREETING,
                brands_dealt_in="Mobile Apps (Android & iOS), WhatsApp Automation",
            )
        )
        db.add(
            Product(
                sku="DD-APP-001",
                name="Legacy Mobile App",
                brand="Application",
                model="Android",
                category="Mobile Applications",
                price_inr=Decimal("0"),
                final_price_inr=Decimal("0"),
                stock_quantity=1,
                in_stock=True,
                is_demo_data=True,
                is_active=True,
            )
        )
        await db.commit()

        await ensure_seed_data(db)

        store = await db.get(StoreSetting, 1)
        assert store is not None
        assert store.store_name == "SDZ Foods Products"
        assert "SDZ" in store.brands_dealt_in or "Spices" in store.brands_dealt_in
        assert "Main aapki customer care executive hoon" in store.greeting_text

        old_dd = (
            await db.execute(select(Product).where(Product.sku == "DD-APP-001"))
        ).scalar_one_or_none()
        assert old_dd is None

    for legacy_name in ("Smart Dukaan", "Shree DM Electric Company", "Diffic Digital", "Deific Digital"):
        monkeypatch.setenv("STORE_NAME", legacy_name)
        get_settings.cache_clear()
        assert get_settings().store_name == "SDZ Foods Products"

    monkeypatch.setenv("STORE_NAME", "Custom Food Mart")
    get_settings.cache_clear()
    assert get_settings().store_name == "Custom Food Mart"
    assert LEGACY_ELECTRONICS_GREETING
    get_settings.cache_clear()


async def test_gemini_tool_declarations_and_additive_schema_upgrade() -> None:
    tools = get_gemini_tool_declarations()
    names = {fd.name for t in tools for fd in (t.function_declarations or [])}
    assert {
        "get_company_information",
        "search_products",
        "get_product_details",
        "check_stock",
        "calculate_order_total",
        "create_customer_order",
        "create_wholesale_enquiry",
        "log_customer_complaint",
        "request_manager_callback",
        "transfer_to_manager",
        "send_customer_whatsapp_summary",
        "end_call",
    } == names

    async with db_base.engine.begin() as conn:
        await conn.execute(
            text("CREATE TABLE call_sessions (id INTEGER PRIMARY KEY, call_uuid VARCHAR(120) NOT NULL)")
        )
        await conn.execute(
            text("CREATE TABLE customer_enquiries (id INTEGER PRIMARY KEY, enquiry_code VARCHAR(24) NOT NULL)")
        )
        await conn.execute(
            text("CREATE TABLE notification_deliveries (id INTEGER PRIMARY KEY, channel VARCHAR(24) NOT NULL)")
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
        "order_purpose",
        "business_name",
        "delivery_city",
        "delivery_state",
        "delivery_pincode",
        "unit_price_inr",
        "estimated_total_inr",
        "complaint_details",
        "order_reference",
    }.issubset(cols_enq)
    assert "recipient_type" in cols_notif
