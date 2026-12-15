from sqlalchemy import select

from app.db.base import AsyncSessionLocal, init_db
from app.db.models import NotificationDelivery, Product
from app.db.seed import ensure_seed_data
from app.tools.store_tools import (
    ToolRuntimeContext,
    check_stock,
    compare_products,
    create_customer_enquiry,
    get_product_details,
    get_product_price,
    get_store_information,
    recommend_products,
    request_manager_callback,
    search_products,
)


async def test_seeded_catalogue_and_all_store_tools() -> None:
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)

        prods = list((await db.execute(select(Product))).scalars().all())
        assert len(prods) >= 50
        categories = {p.category for p in prods}
        assert {
            "Smartphones",
            "Laptops",
            "Televisions",
            "Refrigerators",
            "Air Conditioners",
            "Washing Machines",
            "Headphones",
            "Smartwatches",
            "Home Appliances",
            "Accessories",
        }.issubset(categories)

        # Scenario 1: 20 hazaar budget smartphone recommendation
        rec = await recommend_products(db, "smartphone", max_budget_inr=20000)
        assert rec["found_within_budget"] is True
        assert len(rec["recommendations"]) >= 1
        assert all(p["selling_price_inr"] <= 20000 for p in rec["recommendations"])

        # Scenario 2: Samsung 256 GB availability
        stk = await check_stock(db, "Samsung 256 GB")
        assert stk["found"] is True
        assert stk["in_stock"] is True
        assert "256" in stk["product_name"]

        # Final success test: Samsung phone price lookup
        price_res = await get_product_price(db, "Samsung Galaxy M35")
        assert price_res["found"] is True
        assert price_res["primary_match"]["selling_price_inr"] > 0

        # Details + Search
        search_res = await search_products(db, query="1.5 ton split ac")
        assert search_res["found"] is True
        det = await get_product_details(db, "SD-PHN-001")
        assert det["found"] is True

        # Scenario 3: Compare Samsung vs Vivo
        cmp_res = await compare_products(db, ["Samsung", "Vivo"], customer_priority="camera")
        assert cmp_res["found"] is True
        assert len(cmp_res["products_compared"]) >= 2

        # Store info
        info = await get_store_information(db)
        assert info["store_name"] == "Smart Dukaan"

        # Enquiry + pending notification queue when credentials are missing
        ctx = ToolRuntimeContext(caller_number="+919876543210")
        enq = await create_customer_enquiry(
            db,
            ctx=ctx,
            customer_name="Rahul",
            product_interested="Samsung Galaxy M35 5G (128GB)",
            budget_inr=20000,
            requirement="Wants to buy a 5G phone under 20,000",
            callback_requested=True,
        )
        assert enq["saved"] is True
        assert enq["enquiry_id"].startswith("SD-")
        assert all(n["status"] == "pending" for n in enq["notifications"])

        # Manager callback
        cb = await request_manager_callback(
            db,
            ctx=ctx,
            customer_name="Rahul",
            reason="Talk to store manager",
            priority="high",
        )
        assert cb["scheduled"] is True

        # Confirm notifications exist in DB with honest pending reason
        notif_rows = list((await db.execute(select(NotificationDelivery))).scalars().all())
        assert len(notif_rows) >= 2
        assert any("Pending external setup" in (n.last_error or "") for n in notif_rows)
