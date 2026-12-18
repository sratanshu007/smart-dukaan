from decimal import Decimal
from unittest.mock import AsyncMock, patch

from sqlalchemy import inspect, select, text

from app.core.config import get_settings
import app.db.base as db_base
from app.db.base import AsyncSessionLocal, init_db
from app.db.models import CallbackRequest, CallSession, CustomerEnquiry, Product, StoreSetting
from app.db.seed import (
    DISTRIBUTOR_PRODUCTS,
    EXACT_AI_GREETING,
    LEGACY_ELECTRICAL_GREETING,
    LEGACY_ELECTRONICS_GREETING,
    ensure_seed_data,
)
from app.services.catalogue import build_prompt_product_list_text
from app.tools.store_tools import (
    ToolRuntimeContext,
    calculate_order_total,
    create_customer_order,
    create_wholesale_enquiry,
    execute_gemini_tool,
    get_gemini_tool_declarations,
    get_store_information,
    log_customer_complaint,
    record_distributor_call_outcome,
    send_customer_whatsapp_summary,
)
from app.voice.prompts import build_outbound_opening_line, build_smart_dukaan_system_instruction


async def test_sdz_foods_priya_catalog_prompt_orders_and_outcomes(monkeypatch) -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)

        products = list(
            (await db.execute(select(Product).where(Product.is_active.is_(True)))).scalars().all()
        )
        assert len(products) == 11
        by_sku = {p.sku: p for p in products}
        assert set(by_sku.keys()) == {f"SDZ-DST-{i:03d}" for i in range(1, 12)}
        expected_rates = {
            "SDZ-DST-001": 775.0,
            "SDZ-DST-002": 695.0,
            "SDZ-DST-003": 1033.0,
            "SDZ-DST-004": 197.0,
            "SDZ-DST-005": 880.0,
            "SDZ-DST-006": 828.0,
            "SDZ-DST-007": 780.0,
            "SDZ-DST-008": 920.0,
            "SDZ-DST-009": 680.0,
            "SDZ-DST-010": 980.0,
            "SDZ-DST-011": 692.0,
        }
        for sku, rate in expected_rates.items():
            assert float(by_sku[sku].final_price_inr) == rate

        categories = {p.category for p in products}
        assert categories == {
            "Milk & Premium Rusks",
            "Value & Special Rusks",
            "Biscuits, Nan Khatai & Khari",
        }

        # Milk Rusk 300gm vs 275gm disambiguation enforcement across tools
        ambig_search = await execute_gemini_tool(
            "search_products",
            {"query": "Milk Rusk"},
            ToolRuntimeContext(),
        )
        assert ambig_search["found"] is True
        assert ambig_search["needs_size_clarification"] is True
        assert {p["sku"] for p in ambig_search["products"]} >= {"SDZ-DST-001", "SDZ-DST-002"}

        ambig_det = await execute_gemini_tool(
            "get_product_details",
            {"product_name_or_sku": "Milk Rusk"},
            ToolRuntimeContext(),
        )
        assert ambig_det["found"] is False
        assert ambig_det["needs_size_clarification"] is True

        ambig_tot = await calculate_order_total(
            db,
            items=[{"product_name_or_sku": "Milk Rusk", "quantity": 5, "unit": "CB"}],
        )
        assert ambig_tot["verified_total_available"] is False
        assert ambig_tot["needs_size_clarification"] is True

        ambig_order = await create_customer_order(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543210"),
            customer_name="Sharma Ji",
            product_name="Milk Rusk",
            quantity=5,
        )
        assert ambig_order["saved"] is False
        assert ambig_order["needs_size_clarification"] is True

        # Sized product lookup & exact CB order calculation (tax included)
        det = await execute_gemini_tool(
            "get_product_details",
            {"product_name_or_sku": "Milk Rusk 300gm"},
            ToolRuntimeContext(),
        )
        assert det["found"] is True
        assert det["product"]["sku"] == "SDZ-DST-001"
        assert det["product"]["approved_price_inr"] == 775.0

        tot_ok = await calculate_order_total(
            db,
            items=[
                {"product_name_or_sku": "Milk Rusk 300gm", "quantity": 10, "unit": "CB"},
                {"product_name_or_sku": "Suji Rusk 350gm", "quantity": 5, "unit": "CB"},
            ],
        )
        assert tot_ok["verified_total_available"] is True
        assert tot_ok["order_total_inr"] == 12350.0

        tot_missing = await calculate_order_total(
            db,
            items=[{"product_name_or_sku": "Special Rose Biscuit", "quantity": 1}],
        )
        assert tot_missing["verified_total_available"] is False

        # Out-of-list item ('लिस्ट से बाहर') noted cleanly without inventing rates
        miss_search = await execute_gemini_tool(
            "search_products",
            {"query": "Special Elaichi Rusk 500gm"},
            ToolRuntimeContext(),
        )
        assert miss_search["found"] is False
        assert "note_customer_request" in miss_search["message"]

        noted_res = await execute_gemini_tool(
            "note_customer_request",
            {
                "customer_name": "Sharma Ji",
                "phone_number": "+919876500111",
                "requested_item": "Special Elaichi Rusk 500gm",
                "quantity_text": "8 CB",
                "unit": "CB",
                "request_summary": "Needs 8 CB Special Elaichi Rusk 500gm & asked about scheme rate",
                "preferred_date_or_time": "Kal dopahar",
                "delivery_city_or_address": "Kanpur",
                "questions_to_answer": "Special Elaichi Rusk 500gm ka CB rate aur scheme confirm karein",
                "request_type": "rate_or_scheme_question",
            },
            ToolRuntimeContext(caller_number="+919876500111"),
        )
        assert noted_res["saved"] is True
        assert noted_res["noted"] is True
        assert noted_res["in_catalog"] is False
        assert noted_res["out_of_list_tag"] == "लिस्ट से बाहर"
        assert noted_res["enquiry_id"].startswith("SDZ-")

        info = await get_store_information(db)
        assert info["company_name"] == "SDZ Foods Products"
        assert info["opening_hours"]

        # Verify Priya Hindi/Hinglish/English Inbound & Outbound Prompts + dynamic product list
        store = await db.get(StoreSetting, 1)
        prompt_list_text = await build_prompt_product_list_text(db)
        assert "Milk Rusk 300gm" in prompt_list_text and "₹775" in prompt_list_text
        assert "Jeera (Khari) 180gm" in prompt_list_text and "₹692" in prompt_list_text

        prompt = build_smart_dukaan_system_instruction(
            store,
            caller_number="+919876543210",
            product_list_text=prompt_list_text,
        )
        assert "Main Priya bol rahi hoon" in prompt
        assert "Milk Rusk दो साइज़ में आता है" in prompt
        assert "लिस्ट से बाहर" in prompt
        assert "मैं कन्फ़र्म करके आपको बताती हूँ।" in prompt
        assert "Never collect OTP, passwords, PIN/CVV, or confidential banking information." in prompt
        assert "+919876543210" in prompt

        opening = build_outbound_opening_line(
            "SDZ Foods Products",
            customer_name="शर्मा",
            outbound_purpose="morning_order_call",
            today_date="15-10-2026",
        )
        assert opening == (
            "गुड मॉर्निंग शर्मा जी! मैं प्रिया बोल रही हूँ SDZ Foods Products से। "
            "आपका दिन शुभ हो! आज 15-10-2026 के लिए कोई ऑर्डर है क्या?"
        )

        outbound_prompt = build_smart_dukaan_system_instruction(
            store,
            caller_number="+919876500111",
            direction="outbound",
            customer_name="शर्मा",
            distributor_city="Kanpur",
            outbound_purpose="morning_order_call",
            product_list_text=prompt_list_text,
            today_date="15-10-2026",
        )
        assert "Outbound Call Mode" in outbound_prompt
        assert "शहर/एरिया: Kanpur" in outbound_prompt
        assert "आज की तारीख: 15-10-2026" in outbound_prompt
        assert "गुड मॉर्निंग शर्मा जी! मैं प्रिया बोल रही हूँ SDZ Foods Products से।" in outbound_prompt

        # Section 3-4: Multi-item Distributor CB Order (catalog + 'लिस्ट से बाहर' item)
        ctx = ToolRuntimeContext(caller_number="+919876543210")
        ord_res = await create_customer_order(
            db,
            ctx=ctx,
            customer_name="Amit Tiwari",
            phone_number="+919876543210",
            order_items=[
                {"product": "Milk Rusk 300gm", "quantity": 10, "unit": "CB", "delivery_by": "Kal subah"},
                {"product": "Jeera (Khari) 180gm", "quantity": 5, "unit": "CB", "delivery_by": "Kal subah", "notes": "Fresh batch"},
                {"product": "Kesar Elaichi Toast 400gm", "quantity": 2, "unit": "CB", "delivery_by": "Kal subah"},
            ],
            order_purpose="wholesale",
            delivery_address="42/10 Ashok Nagar",
            city="Kanpur",
            state="Uttar Pradesh",
            pincode="208012",
            customer_confirmed=True,
        )
        assert ord_res["saved"] is True
        assert ord_res["order_request_id"].startswith("SDZ-")
        assert ord_res["contains_out_of_list_item"] is True
        assert ord_res["verified_total_inr"] is None  # contains unlisted item -> do not guess full total
        assert len(ord_res["order_items"]) == 3
        assert "लिस्ट से बाहर" in ord_res["order_items"][2]["notes"]
        assert all(n["status"] == "pending" for n in ord_res["notifications"])

        # Catalog-only multi-item CB order calculates exact INR total
        ord_cat = await create_customer_order(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543299"),
            customer_name="Verma Agency",
            order_items=[
                {"product": "Milk Rusk 275gm", "quantity": 2, "unit": "CB", "delivery_by": "Today"},
                {"product": "70gm Rusk", "quantity": 4, "unit": "CB", "delivery_by": "Today"},
            ],
            city="Lucknow",
            customer_confirmed=True,
        )
        assert ord_cat["saved"] is True
        assert ord_cat["contains_out_of_list_item"] is False
        assert ord_cat["verified_total_inr"] == (2 * 695.0 + 4 * 197.0)

        # Call outcome tool for Busy / Wrong Number situations
        call_sess = CallSession(
            call_uuid="outcome-test-call-1",
            caller_number="+912240011223",
            called_number="+919876543255",
            customer_name="Gupta Agencies",
            distributor_city="Agra",
            direction="outbound",
            status="in_progress",
        )
        db.add(call_sess)
        await db.commit()
        await db.refresh(call_sess)

        busy_res = await record_distributor_call_outcome(
            db,
            ctx=ToolRuntimeContext(call_session_id=call_sess.id, caller_number="+919876543255", direction="outbound"),
            call_status="busy_callback",
            order_received=False,
            callback_time="4:00 PM",
            questions_to_answer="Distributor asked for festive scheme details",
            summary="Distributor busy right now, asked Priya to call back at 4:00 PM.",
        )
        assert busy_res["saved"] is True
        assert busy_res["call_status"] == "busy_callback"
        assert busy_res["callback_time"] == "4:00 PM"
        assert busy_res["enquiry_id"].startswith("SDZ-")
        await db.refresh(call_sess)
        assert call_sess.call_outcome_status == "busy_callback"
        assert call_sess.callback_time == "4:00 PM"

        # Wholesale & Complaint flows remain intact
        ws_res = await create_wholesale_enquiry(
            db,
            ctx=ToolRuntimeContext(caller_number="+919876543211"),
            business_name="Gupta Bakery & Mart",
            customer_name="Suresh Gupta",
            phone_number="+919876543211",
            product_requirement="Milk Rusk 300gm and Biscuits & Nan Khatai 250gm",
            approximate_quantity="20 CB",
            delivery_city="Lucknow",
        )
        assert ws_res["saved"] is True
        assert ws_res["wholesale_lead_id"].startswith("SDZ-")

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
        assert saved_order.order_purpose == "wholesale"
        assert len(saved_order.order_items_json) == 3
        assert len(DISTRIBUTOR_PRODUCTS) == 11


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
        db.add(
            Product(
                sku="SDZ-CAK-001",
                name="Old Bakery Cake Demo",
                brand="SDZ Bakery",
                model="500g Box",
                category="Cakes & Pastries",
                price_inr=Decimal("495"),
                final_price_inr=Decimal("495"),
                stock_quantity=10,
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
        assert "Milk Rusk" in store.brands_dealt_in
        assert "Main Priya bol rahi hoon" in store.greeting_text
        assert store.greeting_text == EXACT_AI_GREETING

        old_dd = (
            await db.execute(select(Product).where(Product.sku == "DD-APP-001"))
        ).scalar_one_or_none()
        assert old_dd is None
        old_cake = (
            await db.execute(select(Product).where(Product.sku == "SDZ-CAK-001"))
        ).scalar_one_or_none()
        assert old_cake is None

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
        "note_customer_request",
        "record_distributor_call_outcome",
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
        tables = await conn.run_sync(lambda sc: set(inspect(sc).get_table_names()))
        cols_call = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("call_sessions")}
        )
        cols_enq = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("customer_enquiries")}
        )
        cols_notif = await conn.run_sync(
            lambda sc: {c["name"] for c in inspect(sc).get_columns("notification_deliveries")}
        )
    assert "distributors" in tables
    assert {
        "customer_phone",
        "distributor_id",
        "distributor_city",
        "outbound_purpose",
        "outbound_context",
        "plivo_request_uuid",
        "related_enquiry_id",
        "related_callback_id",
        "call_classification",
        "call_outcome_status",
        "callback_time",
        "questions_to_answer",
        "report_json",
        "ended_by_ai",
        "end_call_reason",
    }.issubset(cols_call)
    assert {
        "order_purpose",
        "business_name",
        "order_items_json",
        "questions_to_answer",
        "callback_time",
        "delivery_city",
        "delivery_state",
        "delivery_pincode",
        "unit_price_inr",
        "estimated_total_inr",
        "complaint_details",
        "order_reference",
    }.issubset(cols_enq)
    assert "recipient_type" in cols_notif
