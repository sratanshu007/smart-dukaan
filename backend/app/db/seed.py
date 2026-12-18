from decimal import Decimal
import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    get_settings,
    resolve_store_address,
    resolve_store_name,
)
from app.core.security import hash_password
from app.db.models import AdminUser, CustomerEnquiry, Product, StoreSetting

logger = logging.getLogger(__name__)

LEGACY_ELECTRONICS_GREETING = (
    "Namaste! Smart Dukaan mein aapka swagat hai. "
    "Main Smart Dukaan ka AI customer-care assistant hoon. "
    "Aapko kis product ya service ke baare mein jaankari chahiye?"
)

LEGACY_ELECTRICAL_GREETING = (
    "Namaste! [SHOP NAME] mein aapka swagat hai. "
    "Main shop ki AI assistant bol rahi hoon. "
    "Bataiye, main aapki kya help kar sakti hoon?"
)

EXACT_AI_GREETING = (
    "Namaste! [COMPANY NAME] mein aapka swagat hai. "
    "Main aapki customer care executive hoon. "
    "Batayein, main aapki kya sahayata kar sakti hoon?"
)

DEFAULT_RECORDING_NOTICE = (
    "Quality aur service training ke liye yeh call record aur transcribe ho sakti hai."
)

LEGACY_DEMO_PREFIXES = (
    "SD-",
    "DD-",
    "SDZ-SPC-",
    "SDZ-ATT-",
    "SDZ-RIC-",
    "SDZ-OIL-",
    "SDZ-DAL-",
    "SDZ-DRY-",
    "SDZ-SNK-",
    "SDZ-TEA-",
    "SDZ-HNY-",
    "SDZ-PCK-",
    "SDZ-PPD-",
)


def _final_price(price: float, discount_pct: float) -> Decimal:
    p = Decimal(str(price))
    d = Decimal(str(discount_pct))
    return (p * (Decimal("100") - d) / Decimal("100")).quantize(Decimal("0.01"))


DEMO_BAKERY_PRODUCTS: list[dict] = [
    # --- Cakes & Pastries (8) ---
    {
        "sku": "SDZ-CAK-001",
        "name": "SDZ Eggless Belgian Chocolate Truffle Cake 500g",
        "brand": "SDZ Bakery",
        "model": "500g Bakery Cake Box (100% Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 550,
        "discount_percent": 10.0,
        "discount_label": "Bakery Approved Price (Demo)",
        "stock_quantity": 40,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "500g (Half Kg)",
            "Eggless": "100% Vegetarian / Eggless",
            "Serving": "4–6 People",
            "Packaging": "Hygienic Bakery Cake Box",
        },
        "description": "Editable demo bakery product: Rich layered chocolate sponge finished with silky dark chocolate truffle ganache.",
        "highlights": ["500g Eggless Cake", "Rich Chocolate Truffle", "Custom Cake Message Option"],
    },
    {
        "sku": "SDZ-CAK-002",
        "name": "SDZ Eggless Belgian Chocolate Truffle Cake 1 kg",
        "brand": "SDZ Bakery",
        "model": "1 kg Party Cake Box (100% Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 1000,
        "discount_percent": 10.0,
        "discount_label": "1 kg Celebration Pack (Demo)",
        "stock_quantity": 25,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "1 kg",
            "Eggless": "100% Vegetarian / Eggless",
            "Serving": "8–12 People",
            "Packaging": "Sturdy Carry Cake Box",
        },
        "description": "Editable demo bakery product: Party-size 1 kg chocolate truffle celebration cake for birthdays and anniversaries.",
        "highlights": ["1 kg Party Pack", "Eggless", "Birthday & Anniversary Special"],
    },
    {
        "sku": "SDZ-CAK-003",
        "name": "SDZ Classic Black Forest Cream Cake 500g",
        "brand": "SDZ Bakery",
        "model": "500g Bakery Cake Box (Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 450,
        "discount_percent": 10.0,
        "discount_label": "Bakery Approved Price (Demo)",
        "stock_quantity": 35,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "500g",
            "Eggless": "100% Vegetarian / Eggless",
            "Flavor": "Chocolate Sponge, Whipped Cream, Cherry & Choco Flakes",
        },
        "description": "Editable demo bakery product: Soft chocolate sponge layered with fresh whipped cream, cherries, and chocolate shavings.",
        "highlights": ["500g Eggless", "Fresh Whipped Cream", "Classic Favorite"],
    },
    {
        "sku": "SDZ-CAK-004",
        "name": "SDZ Fresh Pineapple Cream Cake 500g",
        "brand": "SDZ Bakery",
        "model": "500g Bakery Cake Box (Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 400,
        "discount_percent": 10.0,
        "discount_label": "Bakery Approved Price (Demo)",
        "stock_quantity": 45,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "500g",
            "Eggless": "100% Vegetarian / Eggless",
            "Flavor": "Light Vanilla Sponge with Pineapple Compote",
        },
        "description": "Editable demo bakery product: Light and fluffy vanilla sponge layered with fresh cream and pineapple bits.",
        "highlights": ["500g Eggless", "Light & Refreshing"],
    },
    {
        "sku": "SDZ-CAK-005",
        "name": "SDZ Roasted Crunch Butterscotch Cake 500g",
        "brand": "SDZ Bakery",
        "model": "500g Bakery Cake Box (Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 500,
        "discount_percent": 10.0,
        "discount_label": "Bakery Approved Price (Demo)",
        "stock_quantity": 30,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "500g",
            "Eggless": "100% Vegetarian / Eggless",
            "Flavor": "Caramel Drizzle & Crunchy Cashew Praline",
        },
        "description": "Editable demo bakery product: Creamy caramel butterscotch cake topped with crunchy caramelized praline.",
        "highlights": ["500g Eggless", "Caramel Praline Crunch"],
    },
    {
        "sku": "SDZ-CAK-006",
        "name": "SDZ Velvet Red Velvet Cream Cheese Cake 500g",
        "brand": "SDZ Bakery",
        "model": "500g Gift Cake Box (Eggless)",
        "category": "Cakes & Pastries",
        "price_inr": 600,
        "discount_percent": 10.0,
        "discount_label": "Signature Bakery Cake (Demo)",
        "stock_quantity": 20,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Net Weight": "500g",
            "Eggless": "100% Vegetarian / Eggless",
            "Frosting": "Whipped Cream Cheese Frosting",
        },
        "description": "Editable demo bakery product: Velvety red cocoa sponge paired with smooth cream cheese frosting.",
        "highlights": ["500g Signature", "Cream Cheese Frosting"],
    },
    {
        "sku": "SDZ-CAK-007",
        "name": "SDZ Assorted Fresh Cream Pastry Box (Pack of 4)",
        "brand": "SDZ Bakery",
        "model": "Pack of 4 Pastries (Truffle, Black Forest, Pineapple, Butterscotch)",
        "category": "Cakes & Pastries",
        "price_inr": 300,
        "discount_percent": 10.0,
        "discount_label": "4-Pastry Combo Pack (Demo)",
        "stock_quantity": 55,
        "warranty": "Best within 48 hours refrigerated",
        "specifications": {
            "Pack Size": "4 Assorted Slices (~440g)",
            "Eggless": "100% Vegetarian / Eggless",
        },
        "description": "Editable demo bakery product: Mixed box of 4 popular eggless fresh cream pastries.",
        "highlights": ["Pack of 4", "4 Mixed Flavors", "Eggless"],
    },
    {
        "sku": "SDZ-CAK-008",
        "name": "SDZ Rich Dry Fruit Plum Cake Loaf 400g",
        "brand": "SDZ Bakery",
        "model": "400g Sealed Cake Tin / Loaf Box",
        "category": "Cakes & Pastries",
        "price_inr": 350,
        "discount_percent": 10.0,
        "discount_label": "Tea & Gifting Cake (Demo)",
        "stock_quantity": 80,
        "warranty": "30 Days Shelf Life (Sealed)",
        "specifications": {
            "Net Weight": "400g",
            "Eggless": "100% Vegetarian / Non-Alcoholic",
            "Highlights": "Almonds, Cashews, Raisins & Tutti-Frutti",
        },
        "description": "Editable demo bakery product: Dense, aromatic non-alcoholic dry fruit plum cake for tea-time and festive gifting.",
        "highlights": ["400g Loaf", "Non-Alcoholic", "30-Day Shelf Life"],
    },
    # --- Cookies & Biscuits (6) ---
    {
        "sku": "SDZ-COK-001",
        "name": "SDZ Bakery Special Butter Jeera Cookies 250g",
        "brand": "SDZ Bakery",
        "model": "250g Airtight Jar / Box",
        "category": "Cookies & Biscuits",
        "price_inr": 150,
        "discount_percent": 10.0,
        "discount_label": "Tea-Time Bestseller (Demo)",
        "stock_quantity": 180,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Packaging": "Food-Grade Airtight Box",
            "Taste": "Savory Roasted Cumin & Pure Butter",
        },
        "description": "Editable demo bakery product: Crisp melt-in-mouth butter cookies speckled with roasted jeera.",
        "highlights": ["250g Pack", "Roasted Jeera", "100% Veg"],
    },
    {
        "sku": "SDZ-COK-002",
        "name": "SDZ Royal Kaju Pista Badam Cookies 300g",
        "brand": "SDZ Bakery",
        "model": "300g Festive Container",
        "category": "Cookies & Biscuits",
        "price_inr": 250,
        "discount_percent": 10.0,
        "discount_label": "Dry Fruit Cookies (Demo)",
        "stock_quantity": 140,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "300g",
            "Packaging": "Sealed Box",
            "Ingredients Highlight": "Cashews, Pistachios & Almonds",
        },
        "description": "Editable demo bakery product: Rich dry fruit butter biscuits studded with sliced almonds, cashews, and pistachios.",
        "highlights": ["300g Box", "Triple Dry Fruit", "Eggless"],
    },
    {
        "sku": "SDZ-COK-003",
        "name": "SDZ Desi Ghee Whole Wheat Atta Biscuits 400g",
        "brand": "SDZ Bakery",
        "model": "400g Family Bakery Pack",
        "category": "Cookies & Biscuits",
        "price_inr": 200,
        "discount_percent": 10.0,
        "discount_label": "Desi Ghee Bakery Pack (Demo)",
        "stock_quantity": 210,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Packaging": "Zip-Lock Fresh Pack",
            "Base": "Whole Wheat Chakki Atta & Desi Ghee",
        },
        "description": "Editable demo bakery product: Traditional crisp bakery atta biscuits baked with desi ghee for daily chai.",
        "highlights": ["400g Pack", "No Maida", "Desi Ghee"],
    },
    {
        "sku": "SDZ-COK-004",
        "name": "SDZ Crispy Coconut Macaroon Cookies 250g",
        "brand": "SDZ Bakery",
        "model": "250g Bakery Box",
        "category": "Cookies & Biscuits",
        "price_inr": 160,
        "discount_percent": 0.0,
        "discount_label": "Approved Retail Price (Demo)",
        "stock_quantity": 130,
        "warranty": "3 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Packaging": "Moisture-Lock Box",
        },
        "description": "Editable demo bakery product: Golden toasted desiccated coconut cookies with crisp edges and soft center.",
        "highlights": ["250g Pack", "Eggless Coconut Cookies"],
    },
    {
        "sku": "SDZ-COK-005",
        "name": "SDZ Classic Osmania Tea Biscuits 300g",
        "brand": "SDZ Bakery",
        "model": "300g Bakery Tin / Box",
        "category": "Cookies & Biscuits",
        "price_inr": 180,
        "discount_percent": 0.0,
        "discount_label": "Approved Retail Price (Demo)",
        "stock_quantity": 160,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "300g",
            "Flavor": "Sweet & Salty Milk Butter",
        },
        "description": "Editable demo bakery product: Signature soft-crisp sweet-and-salty Osmania tea biscuits.",
        "highlights": ["300g Pack", "Perfect Chai Companion"],
    },
    {
        "sku": "SDZ-COK-006",
        "name": "SDZ Double Choco-Chip Bakery Cookies 250g",
        "brand": "SDZ Bakery",
        "model": "250g Jar / Box",
        "category": "Cookies & Biscuits",
        "price_inr": 200,
        "discount_percent": 10.0,
        "discount_label": "Kids & Gifting Favorite (Demo)",
        "stock_quantity": 150,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Flavor": "Dark Chocolate Dough with Choco Chips",
        },
        "description": "Editable demo bakery product: Crunchy bakery chocolate cookies loaded with dark chocolate chips.",
        "highlights": ["250g Pack", "Eggless Choco Chips"],
    },
    # --- Breads, Pav & Buns (5) ---
    {
        "sku": "SDZ-BRD-001",
        "name": "SDZ Fresh Milk White Sandwich Bread 400g",
        "brand": "SDZ Bakery",
        "model": "400g Sliced Loaf",
        "category": "Breads, Pav & Buns",
        "price_inr": 50,
        "discount_percent": 0.0,
        "discount_label": "Daily Fresh Bake (Demo)",
        "stock_quantity": 250,
        "warranty": "3 Days Best Before (Fresh Daily)",
        "specifications": {
            "Net Weight": "400g",
            "Type": "Pre-Sliced Soft Sandwich Loaf",
        },
        "description": "Editable demo bakery product: Soft, freshly baked milk sandwich bread for toast and sandwiches.",
        "highlights": ["400g Sliced Loaf", "Baked Fresh Daily"],
    },
    {
        "sku": "SDZ-BRD-002",
        "name": "SDZ 100% Whole Wheat Brown Bread 400g",
        "brand": "SDZ Bakery",
        "model": "400g Sliced Loaf",
        "category": "Breads, Pav & Buns",
        "price_inr": 60,
        "discount_percent": 0.0,
        "discount_label": "Daily Fresh Bake (Demo)",
        "stock_quantity": 220,
        "warranty": "4 Days Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Type": "Whole Wheat Sliced Brown Bread",
        },
        "description": "Editable demo bakery product: High-fiber soft brown bread prepared from whole wheat flour.",
        "highlights": ["400g Whole Wheat", "Soft Texture"],
    },
    {
        "sku": "SDZ-BRD-003",
        "name": "SDZ Roasted Super-Seed Multigrain Bread 400g",
        "brand": "SDZ Bakery",
        "model": "400g Artisan Loaf",
        "category": "Breads, Pav & Buns",
        "price_inr": 80,
        "discount_percent": 0.0,
        "discount_label": "Healthy Loaf (Demo)",
        "stock_quantity": 120,
        "warranty": "4 Days Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Seeds": "Flax, Sunflower, Pumpkin, Sesame & Oats",
        },
        "description": "Editable demo bakery product: Nutritious multigrain bakery bread crusted with roasted seeds and oats.",
        "highlights": ["400g Loaf", "5 Seeds & Oats"],
    },
    {
        "sku": "SDZ-BRD-004",
        "name": "SDZ Soft Bakery Ladi Pav (Pack of 6)",
        "brand": "SDZ Bakery",
        "model": "Pack of 6 Fresh Pav (~250g)",
        "category": "Breads, Pav & Buns",
        "price_inr": 45,
        "discount_percent": 0.0,
        "discount_label": "Daily Fresh Pack (Demo)",
        "stock_quantity": 200,
        "warranty": "2 Days Best Before",
        "specifications": {
            "Pack Size": "6 Fluffy Pav",
            "Ideal For": "Pav Bhaji, Vada Pav, Masala Pav",
        },
        "description": "Editable demo bakery product: Pillow-soft classic Indian ladi pav baked fresh in small batches.",
        "highlights": ["6 Pav Pack", "Vada Pav & Pav Bhaji Style"],
    },
    {
        "sku": "SDZ-BRD-005",
        "name": "SDZ Sesame Soft Burger Buns (Pack of 4)",
        "brand": "SDZ Bakery",
        "model": "Pack of 4 Buns (~240g)",
        "category": "Breads, Pav & Buns",
        "price_inr": 55,
        "discount_percent": 0.0,
        "discount_label": "Daily Fresh Pack (Demo)",
        "stock_quantity": 150,
        "warranty": "3 Days Best Before",
        "specifications": {
            "Pack Size": "4 Sesame-Topped Buns",
            "Eggless": "100% Vegetarian",
        },
        "description": "Editable demo bakery product: Soft domed burger buns topped with toasted white sesame seeds.",
        "highlights": ["Pack of 4", "Café & Home Use"],
    },
    # --- Rusk & Khari (4) ---
    {
        "sku": "SDZ-RSK-001",
        "name": "SDZ Shahi Elaichi Milk Rusk (Toast) 400g",
        "brand": "SDZ Bakery",
        "model": "400g Double-Baked Family Pack",
        "category": "Rusk & Khari",
        "price_inr": 150,
        "discount_percent": 10.0,
        "discount_label": "Chai-Time Classic (Demo)",
        "stock_quantity": 260,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Flavor": "Green Cardamom & Milk",
            "Packaging": "Sealed Stay-Crisp Sleeve",
        },
        "description": "Editable demo bakery product: Crispy double-baked elaichi milk rusk for morning and evening tea.",
        "highlights": ["400g Pack", "Aromatic Elaichi", "Extra Crispy"],
    },
    {
        "sku": "SDZ-RSK-002",
        "name": "SDZ Crispy Sooji / Suji Rusk 400g",
        "brand": "SDZ Bakery",
        "model": "400g Sealed Bakery Pack",
        "category": "Rusk & Khari",
        "price_inr": 120,
        "discount_percent": 0.0,
        "discount_label": "Approved Retail Price (Demo)",
        "stock_quantity": 240,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "400g",
            "Base": "Semolina (Suji) & Refined Vegetable Oil",
        },
        "description": "Editable demo bakery product: Golden crunchy suji rusk baked to light honeycomb crispness.",
        "highlights": ["400g Pack", "Light & Crunchy"],
    },
    {
        "sku": "SDZ-RSK-003",
        "name": "SDZ Flaky Butter Puff Khari 250g",
        "brand": "SDZ Bakery",
        "model": "250g Airtight Box / Pouch",
        "category": "Rusk & Khari",
        "price_inr": 110,
        "discount_percent": 0.0,
        "discount_label": "Approved Retail Price (Demo)",
        "stock_quantity": 180,
        "warranty": "3 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Texture": "Multi-Layered Flaky Puff",
        },
        "description": "Editable demo bakery product: Light, flaky golden puff khari biscuits ideal with masala chai.",
        "highlights": ["250g Pack", "Flaky Layers"],
    },
    {
        "sku": "SDZ-RSK-004",
        "name": "SDZ Roasted Jeera Masala Khari 250g",
        "brand": "SDZ Bakery",
        "model": "250g Stay-Fresh Pouch",
        "category": "Rusk & Khari",
        "price_inr": 120,
        "discount_percent": 0.0,
        "discount_label": "Approved Retail Price (Demo)",
        "stock_quantity": 165,
        "warranty": "3 Months Best Before",
        "specifications": {
            "Net Weight": "250g",
            "Flavor": "Roasted Cumin & Black Pepper Hint",
        },
        "description": "Editable demo bakery product: Savory spiced jeera puff khari with crisp buttery crunch.",
        "highlights": ["250g Pack", "Roasted Jeera"],
    },
    # --- Puffs, Patties & Muffins (4) ---
    {
        "sku": "SDZ-PUF-001",
        "name": "SDZ Fresh Crispy Aloo Masala Veg Patties (Pack of 4)",
        "brand": "SDZ Bakery",
        "model": "Pack of 4 Baked Puff Patties",
        "category": "Puffs, Patties & Muffins",
        "price_inr": 140,
        "discount_percent": 0.0,
        "discount_label": "Fresh Oven Bake (Demo)",
        "stock_quantity": 90,
        "warranty": "Consume same day (oven fresh)",
        "specifications": {
            "Pack Size": "4 Hot Baked Aloo Patties",
            "Eggless": "100% Vegetarian",
        },
        "description": "Editable demo bakery product: Golden flaky puff pastry stuffed with spiced masala potato filling.",
        "highlights": ["Pack of 4", "Baked Fresh", "Popular Party Snack"],
    },
    {
        "sku": "SDZ-PUF-002",
        "name": "SDZ Smoky Paneer Tikka Bakery Puff (Pack of 4)",
        "brand": "SDZ Bakery",
        "model": "Pack of 4 Baked Paneer Puffs",
        "category": "Puffs, Patties & Muffins",
        "price_inr": 180,
        "discount_percent": 0.0,
        "discount_label": "Fresh Oven Bake (Demo)",
        "stock_quantity": 75,
        "warranty": "Consume same day (oven fresh)",
        "specifications": {
            "Pack Size": "4 Paneer Tikka Puffs",
            "Eggless": "100% Vegetarian",
        },
        "description": "Editable demo bakery product: Flaky savory bakery puff filled with rich marinated paneer tikka.",
        "highlights": ["Pack of 4", "Rich Paneer Filling"],
    },
    {
        "sku": "SDZ-PUF-003",
        "name": "SDZ Vanilla & Chocolate Muffins Box (Pack of 6)",
        "brand": "SDZ Bakery",
        "model": "6 Eggless Bakery Cupcakes / Muffins",
        "category": "Puffs, Patties & Muffins",
        "price_inr": 200,
        "discount_percent": 10.0,
        "discount_label": "Snack & Kids Box (Demo)",
        "stock_quantity": 110,
        "warranty": "5 Days Best Before",
        "specifications": {
            "Pack Size": "6 Eggless Muffins (3 Choco + 3 Vanilla)",
            "Eggless": "100% Vegetarian",
        },
        "description": "Editable demo bakery product: Soft center-baked eggless vanilla and choco-chip muffins for tiffin and snacks.",
        "highlights": ["6 Muffins Box", "Eggless", "Tiffin & Party Ready"],
    },
    {
        "sku": "SDZ-PUF-004",
        "name": "SDZ Classic French Butter Croissants (Pack of 2)",
        "brand": "SDZ Bakery",
        "model": "Pack of 2 Baked Butter Croissants",
        "category": "Puffs, Patties & Muffins",
        "price_inr": 160,
        "discount_percent": 0.0,
        "discount_label": "Artisan Viennoiserie (Demo)",
        "stock_quantity": 65,
        "warranty": "Best within 48 hours",
        "specifications": {
            "Pack Size": "2 Croissants (~140g)",
            "Eggless": "100% Vegetarian / Pure Butter",
        },
        "description": "Editable demo bakery product: Flaky laminated crescent pastries made with rich dairy butter.",
        "highlights": ["Pack of 2", "Pure Butter Flaky Layers"],
    },
    # --- Gift Hampers & Bulk Boxes (3) ---
    {
        "sku": "SDZ-HMP-001",
        "name": "SDZ Festive Bakery Gift Hamper (Cookies, Rusk & Plum Cake 800g)",
        "brand": "SDZ Bakery",
        "model": "Luxury Festive Carry Gift Box 800g",
        "category": "Gift Hampers & Bulk Boxes",
        "price_inr": 650,
        "discount_percent": 10.0,
        "discount_label": "Festive & Corporate Gift (Demo)",
        "stock_quantity": 60,
        "warranty": "30 Days Best Before",
        "specifications": {
            "Box Weight": "800g Assorted Bakery Box",
            "Contents": "Kaju Pista Cookies, Jeera Cookies, Elaichi Rusk & Dry Fruit Plum Cake",
        },
        "description": "Editable demo bakery product: Ready-to-gift festive assortment box of bakery cookies, rusk, and dry fruit cake.",
        "highlights": ["800g Gift Box", "Custom Ribbons / Bulk Branding Available"],
    },
    {
        "sku": "SDZ-HMP-002",
        "name": "SDZ Corporate & Birthday Snack Box (Pack of 10 Individual Boxes)",
        "brand": "SDZ Bakery",
        "model": "10 Snack Boxes (Pastry + Patty + Cookie + Muffin)",
        "category": "Gift Hampers & Bulk Boxes",
        "price_inr": 1500,
        "discount_percent": 10.0,
        "discount_label": "Event & Office Pack (Demo)",
        "stock_quantity": 40,
        "warranty": "Prepared Fresh on Order",
        "specifications": {
            "Pack Size": "10 Individual Event Snack Boxes",
            "Box Contents": "1 Veg Patty, 1 Muffin, 2 Cookies & 1 Cream Pastry Slice",
        },
        "description": "Editable demo bakery product: Convenient pre-packed bakery refreshment boxes for office meetings, school events, and birthday parties.",
        "highlights": ["10 Snack Boxes", "Freshly Packed for Events"],
    },
    {
        "sku": "SDZ-HMP-003",
        "name": "SDZ Wholesale Tea-Time Cookies & Rusk Carton (5 kg Bulk Pack)",
        "brand": "SDZ Bakery",
        "model": "5 kg Wholesale Master Carton",
        "category": "Gift Hampers & Bulk Boxes",
        "price_inr": 1800,
        "discount_percent": 10.0,
        "discount_label": "Wholesale Carton (Demo)",
        "stock_quantity": 50,
        "warranty": "4 Months Best Before",
        "specifications": {
            "Net Weight": "5 kg Master Carton",
            "Suitable For": "Retail Kirana Shops, Hostels, Offices & Cafes",
        },
        "description": "Editable demo bakery product: Bulk 5 kg assorted cookies and elaichi rusk master carton for retail shops and institutions.",
        "highlights": ["5 kg Bulk Carton", "Wholesale Rate Ready"],
    },
]

# Backward-compatible alias
DEMO_FOOD_PRODUCTS = DEMO_BAKERY_PRODUCTS


def _is_old_greeting(text: str | None) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    low = raw.lower()
    return (
        raw == LEGACY_ELECTRONICS_GREETING
        or raw == LEGACY_ELECTRICAL_GREETING
        or "main shop ki ai assistant bol rahi hoon" in low
        or "smart dukaan" in low
        or "shree dm electric" in low
        or "diffic digital" in low
        or "deific digital" in low
        or "application you want to build" in low
    )


async def ensure_seed_data(db: AsyncSession) -> dict[str, int]:
    """Idempotently seed StoreSetting, AdminUser, and editable SDZ Foods demo product catalogue."""
    settings = get_settings()
    created_products = 0

    # 1. Company settings singleton
    existing_store = await db.get(StoreSetting, 1)
    if existing_store is None:
        db.add(
            StoreSetting(
                id=1,
                store_name=settings.store_name,
                address=settings.store_address,
                opening_hours=settings.store_opening_hours,
                support_email=settings.store_support_email,
                contact_number=settings.store_contact_number or settings.plivo_phone_number or settings.owner_phone_number,
                official_whatsapp_number=settings.store_whatsapp_number or settings.owner_phone_number,
                brands_dealt_in=settings.store_brands_dealt_in,
                delivery_availability=settings.store_delivery_availability,
                payment_options=settings.store_payment_options,
                business_info=settings.store_business_info,
                greeting_text=EXACT_AI_GREETING,
                system_prompt_extra="",
                recording_notice_enabled=settings.recording_notice_enabled,
                recording_notice_text=DEFAULT_RECORDING_NOTICE,
                gemini_model=settings.gemini_live_model,
                gemini_voice=settings.gemini_voice_name,
                manager_name="SDZ Foods Team",
                manager_phone=settings.manager_phone_number,
                manager_available=True,
                owner_phone=settings.owner_phone_number,
                whatsapp_enabled=True,
                sms_enabled=True,
                language_mode="auto-hi-en-hinglish",
            )
        )
    else:
        existing_store.store_name = resolve_store_name(
            existing_store.store_name, settings.store_name
        )
        if _is_old_greeting(existing_store.greeting_text):
            existing_store.greeting_text = EXACT_AI_GREETING
        existing_store.address = resolve_store_address(
            existing_store.address, settings.store_address
        )
        if (existing_store.support_email or "").strip().lower() in {
            "support@smartdukaan.in",
            "support@shreedmelectric.in",
        }:
            existing_store.support_email = settings.store_support_email
        if (existing_store.recording_notice_text or "").strip().startswith("This call may be recorded"):
            existing_store.recording_notice_text = DEFAULT_RECORDING_NOTICE
        if (existing_store.manager_name or "").strip() in {
            "Rajesh Sharma (Quotation Executive)",
            "Diffic Digital Team",
            "Deific Digital Team",
        }:
            existing_store.manager_name = "SDZ Foods Team"
        if (existing_store.opening_hours or "").strip() in {
            "Monday to Saturday, 9:30 AM to 8:30 PM IST",
            "Monday to Saturday, 10:00 AM to 7:00 PM IST",
        }:
            existing_store.opening_hours = settings.store_opening_hours
        brands_low = (existing_store.brands_dealt_in or "").lower()
        if not brands_low.strip() or any(
            m in brands_low
            for m in (
                "havells",
                "polycab",
                "mobile apps",
                "whatsapp automation",
                "whole & ground spices",
                "chakki fresh atta",
            )
        ):
            existing_store.brands_dealt_in = settings.store_brands_dealt_in
        deliv_low = (existing_store.delivery_availability or "").lower()
        if not deliv_low.strip() or any(
            m in deliv_low
            for m in (
                "ncr/city",
                "kanpur",
                "android/ios mobile apps",
                "workflow automations",
                "personal, retail, wholesale, and business orders accepted across india",
            )
        ):
            existing_store.delivery_availability = settings.store_delivery_availability
        pay_low = (existing_store.payment_options or "").lower()
        if not pay_low.strip() or any(
            m in pay_low
            for m in (
                "cheque / gst billing",
                "after requirement review",
                "payment options and final order total are confirmed",
            )
        ):
            existing_store.payment_options = settings.store_payment_options
        info_low = (existing_store.business_info or "").lower()
        if not info_low.strip() or any(
            m in info_low
            for m in (
                "electrical goods supplier",
                "diffic digital",
                "deific digital",
                "quality packaged food products",
            )
        ):
            existing_store.business_info = settings.store_business_info

    # 2. Admin user
    res = await db.execute(
        select(AdminUser).where(AdminUser.username == settings.admin_username)
    )
    if res.scalar_one_or_none() is None:
        db.add(
            AdminUser(
                username=settings.admin_username,
                password_hash=hash_password(settings.admin_password),
                role="admin",
                is_active=True,
            )
        )

    # 3. Remove previous non-SDZ demo entries cleanly
    legacy_res = await db.execute(
        select(Product).where(Product.is_demo_data.is_(True))
    )
    legacy_to_remove_ids: list[int] = []
    for prod in legacy_res.scalars().all():
        if prod.sku.startswith(LEGACY_DEMO_PREFIXES):
            legacy_to_remove_ids.append(prod.id)

    if legacy_to_remove_ids:
        ref_res = await db.execute(
            select(CustomerEnquiry.product_id).where(
                CustomerEnquiry.product_id.in_(legacy_to_remove_ids)
            )
        )
        referenced_ids = {pid for pid in ref_res.scalars().all() if pid is not None}
        unreferenced_ids = [pid for pid in legacy_to_remove_ids if pid not in referenced_ids]
        if unreferenced_ids:
            await db.execute(delete(Product).where(Product.id.in_(unreferenced_ids)))
        if referenced_ids:
            ref_prods = await db.execute(select(Product).where(Product.id.in_(referenced_ids)))
            for p in ref_prods.scalars().all():
                p.is_active = False

    # 4. Seed editable SDZ Foods Products Bakery demo catalog
    existing_skus_res = await db.execute(select(Product.sku))
    existing_skus = set(existing_skus_res.scalars().all())

    for item in DEMO_BAKERY_PRODUCTS:
        if item["sku"] in existing_skus:
            continue
        price = Decimal(str(item["price_inr"]))
        discount = Decimal(str(item.get("discount_percent", 0)))
        final_p = _final_price(float(price), float(discount))
        stock_qty = int(item.get("stock_quantity", 0))
        db.add(
            Product(
                sku=item["sku"],
                name=item["name"],
                brand=item["brand"],
                model=item["model"],
                category=item["category"],
                price_inr=price,
                discount_percent=discount,
                discount_label=item.get("discount_label", ""),
                final_price_inr=final_p,
                stock_quantity=stock_qty,
                in_stock=stock_qty > 0,
                specifications=item.get("specifications", {}),
                description=item.get("description", ""),
                warranty=item.get("warranty", "Best Before per pack"),
                highlights=item.get("highlights", []),
                is_demo_data=True,
                is_active=True,
            )
        )
        created_products += 1

    await db.commit()
    total_res = await db.execute(select(func.count(Product.id)).where(Product.is_active.is_(True)))
    total_products = int(total_res.scalar_one() or 0)
    logger.info(
        "Seed verification complete: %d newly added, %d total active SDZ Foods Products Bakery items",
        created_products,
        total_products,
    )
    return {"created_products": created_products, "total_products": total_products}
