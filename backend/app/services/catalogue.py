from decimal import Decimal
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Product, StoreSetting

CATEGORY_SYNONYMS: dict[str, str] = {
    "phone": "Smartphones",
    "phones": "Smartphones",
    "mobile": "Smartphones",
    "mobiles": "Smartphones",
    "smartphone": "Smartphones",
    "smartphones": "Smartphones",
    "5g phone": "Smartphones",
    "android": "Smartphones",
    "laptop": "Laptops",
    "laptops": "Laptops",
    "notebook": "Laptops",
    "macbook": "Laptops",
    "computer": "Laptops",
    "tv": "Televisions",
    "tvs": "Televisions",
    "television": "Televisions",
    "televisions": "Televisions",
    "smart tv": "Televisions",
    "led tv": "Televisions",
    "qled": "Televisions",
    "fridge": "Refrigerators",
    "fridges": "Refrigerators",
    "refrigerator": "Refrigerators",
    "refrigerators": "Refrigerators",
    "freezer": "Refrigerators",
    "double door": "Refrigerators",
    "ac": "Air Conditioners",
    "acs": "Air Conditioners",
    "air conditioner": "Air Conditioners",
    "air conditioners": "Air Conditioners",
    "split ac": "Air Conditioners",
    "inverter ac": "Air Conditioners",
    "washing machine": "Washing Machines",
    "washing machines": "Washing Machines",
    "washer": "Washing Machines",
    "front load": "Washing Machines",
    "top load": "Washing Machines",
    "headphone": "Headphones",
    "headphones": "Headphones",
    "earphone": "Headphones",
    "earphones": "Headphones",
    "earbuds": "Headphones",
    "tws": "Headphones",
    "airpods": "Headphones",
    "audio": "Headphones",
    "watch": "Smartwatches",
    "smartwatch": "Smartwatches",
    "smartwatches": "Smartwatches",
    "smart watch": "Smartwatches",
    "ghadi": "Smartwatches",
    "appliance": "Home Appliances",
    "appliances": "Home Appliances",
    "home appliance": "Home Appliances",
    "home appliances": "Home Appliances",
    "air fryer": "Home Appliances",
    "fryer": "Home Appliances",
    "microwave": "Home Appliances",
    "oven": "Home Appliances",
    "mixer": "Home Appliances",
    "grinder": "Home Appliances",
    "purifier": "Home Appliances",
    "ro": "Home Appliances",
    "fan": "Home Appliances",
    "vacuum": "Home Appliances",
    "accessory": "Accessories",
    "accessories": "Accessories",
    "charger": "Accessories",
    "adapter": "Accessories",
    "power bank": "Accessories",
    "powerbank": "Accessories",
    "keyboard": "Accessories",
    "mouse": "Accessories",
    "sd card": "Accessories",
    "memory card": "Accessories",
}

STOPWORDS = {
    "ka",
    "ke",
    "ki",
    "ko",
    "mein",
    "me",
    "wala",
    "wali",
    "chahiye",
    "dikhao",
    "batao",
    "hai",
    "hain",
    "kya",
    "price",
    "rate",
    "kitne",
    "kitna",
    "milega",
    "available",
    "achha",
    "best",
    "good",
    "under",
    "tak",
    "below",
    "and",
    "or",
    "the",
    "for",
    "with",
    "a",
    "an",
    "in",
    "is",
    "on",
    "of",
}


def format_inr(amount: Decimal | float | int) -> str:
    value = int(round(float(amount)))
    s = str(value)
    if len(s) <= 3:
        return f"₹{s}"
    last3 = s[-3:]
    rest = s[:-3]
    parts = []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    return f"₹{','.join(reversed(parts))},{last3}"


def serialize_product(p: Product) -> dict[str, Any]:
    mrp = float(p.price_inr)
    final_p = float(p.final_price_inr)
    savings = max(0.0, mrp - final_p)
    return {
        "id": p.id,
        "sku": p.sku,
        "name": p.name,
        "brand": p.brand,
        "model": p.model,
        "category": p.category,
        "mrp_inr": round(mrp, 2),
        "discount_percent": float(p.discount_percent),
        "discount_label": p.discount_label,
        "selling_price_inr": round(final_p, 2),
        "selling_price_formatted": format_inr(final_p),
        "mrp_formatted": format_inr(mrp),
        "savings_formatted": format_inr(savings) if savings >= 1 else "₹0",
        "stock_quantity": p.stock_quantity,
        "in_stock": p.in_stock and p.stock_quantity > 0,
        "stock_status": (
            f"In Stock ({p.stock_quantity} units available)"
            if (p.in_stock and p.stock_quantity > 0)
            else "Currently Out of Stock"
        ),
        "specifications": p.specifications or {},
        "description": p.description,
        "warranty": p.warranty,
        "highlights": p.highlights or [],
        "is_demo_data": p.is_demo_data,
    }


def _normalize_category(raw: str | None) -> str | None:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in CATEGORY_SYNONYMS:
        return CATEGORY_SYNONYMS[low]
    for key, cat in CATEGORY_SYNONYMS.items():
        if key in low:
            return cat
    return raw.strip()


def _tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in tokens if t not in STOPWORDS and len(t) >= 2]


def _score_product(
    p: Product,
    tokens: list[str],
    brand_filter: str | None,
    inferred_category: str | None,
) -> float:
    score = 0.0
    name_low = p.name.lower()
    brand_low = p.brand.lower()
    model_low = p.model.lower()
    cat_low = p.category.lower()
    specs_text = " ".join(f"{k} {v}" for k, v in (p.specifications or {}).items()).lower()
    highlights_text = " ".join(p.highlights or []).lower()
    desc_low = (p.description or "").lower()
    sku_low = p.sku.lower()

    if inferred_category and cat_low == inferred_category.lower():
        score += 4.0
    if brand_filter and brand_filter.lower() in brand_low:
        score += 4.0

    for tok in tokens:
        if tok in sku_low:
            score += 6.0
        if tok in brand_low:
            score += 4.5
        if tok in name_low:
            score += 3.5
        if tok in model_low:
            score += 3.0
        if tok in cat_low:
            score += 2.5
        if tok in specs_text:
            score += 2.5
        if tok in highlights_text:
            score += 1.5
        if tok in desc_low:
            score += 1.0
    return score


async def search_products_db(
    db: AsyncSession,
    query: str | None = None,
    category: str | None = None,
    brand: str | None = None,
    max_budget_inr: float | None = None,
    min_budget_inr: float | None = None,
    in_stock_only: bool = False,
    limit: int = 8,
) -> list[dict[str, Any]]:
    stmt = select(Product).where(Product.is_active.is_(True))
    if in_stock_only:
        stmt = stmt.where(Product.in_stock.is_(True), Product.stock_quantity > 0)
    if max_budget_inr is not None:
        stmt = stmt.where(Product.final_price_inr <= Decimal(str(max_budget_inr)))
    if min_budget_inr is not None:
        stmt = stmt.where(Product.final_price_inr >= Decimal(str(min_budget_inr)))

    res = await db.execute(stmt)
    products = list(res.scalars().all())

    norm_cat = _normalize_category(category)
    inferred_cat = norm_cat or _normalize_category(query)
    tokens = _tokenize(query or "")

    # Remove category synonym words from strict token penalty when category was matched
    matched_items: list[tuple[float, Product]] = []
    for p in products:
        if norm_cat and p.category.lower() != norm_cat.lower():
            # Allow cross-category if explicit query matches strongly (e.g. brand search)
            if not query:
                continue
        if brand and brand.strip().lower() not in p.brand.lower():
            continue

        if tokens or inferred_cat or brand:
            s = _score_product(p, tokens, brand, inferred_cat)
            # If user provided specific non-category tokens (e.g., "Samsung 256 GB" or "iPhone"),
            # require meaningful match if tokens exist
            non_cat_tokens = [t for t in tokens if t not in CATEGORY_SYNONYMS]
            if non_cat_tokens:
                combined = (
                    f"{p.sku} {p.name} {p.brand} {p.model} {p.category} "
                    f"{' '.join(f'{k} {v}' for k, v in (p.specifications or {}).items())} "
                    f"{p.description}"
                ).lower()
                if not any(t in combined for t in non_cat_tokens):
                    continue
            elif inferred_cat and p.category.lower() != inferred_cat.lower():
                continue
            matched_items.append((s, p))
        else:
            matched_items.append((1.0 if p.in_stock else 0.5, p))

    matched_items.sort(
        key=lambda item: (
            round(item[0], 2),
            1 if (item[1].in_stock and item[1].stock_quantity > 0) else 0,
            -float(item[1].final_price_inr),
        ),
        reverse=True,
    )
    return [serialize_product(p) for _, p in matched_items[:limit]]


async def find_single_product(db: AsyncSession, identifier: str | int) -> Product | None:
    if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
        prod = await db.get(Product, int(identifier))
        if prod and prod.is_active:
            return prod

    ident_str = str(identifier).strip()
    sku_res = await db.execute(
        select(Product).where(Product.sku.ilike(ident_str), Product.is_active.is_(True))
    )
    exact_sku = sku_res.scalar_one_or_none()
    if exact_sku:
        return exact_sku

    exact_name_res = await db.execute(
        select(Product).where(Product.name.ilike(f"%{ident_str}%"), Product.is_active.is_(True))
    )
    candidates = list(exact_name_res.scalars().all())
    if candidates:
        return candidates[0]

    scored = await search_products_db(db, query=ident_str, limit=1)
    if scored:
        return await db.get(Product, scored[0]["id"])
    return None


async def get_store_info_dict(db: AsyncSession) -> dict[str, Any]:
    setting = await db.get(StoreSetting, 1)
    if setting is None:
        return {
            "store_name": "Smart Dukaan",
            "address": "Shop No. 14, Electronics Plaza, Sector 18, Noida",
            "opening_hours": "Monday to Sunday, 10:00 AM to 9:00 PM IST",
            "support_email": "support@smartdukaan.in",
            "manager_available": True,
            "catalogue_note": "Catalogue prices and stock shown are demo inventory figures stored in Smart Dukaan database.",
        }
    return {
        "store_name": setting.store_name,
        "address": setting.address,
        "opening_hours": setting.opening_hours,
        "support_email": setting.support_email,
        "manager_name": setting.manager_name,
        "manager_available": bool(setting.manager_available and bool(setting.manager_phone)),
        "catalogue_note": "Catalogue prices and stock shown are demo inventory figures stored in Smart Dukaan database.",
    }
