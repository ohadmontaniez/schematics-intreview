from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlmodel import col

from common import Category
from models import Product, Supplier

# Verified Unsplash coffee stock photography (600x400 landscape crops)
BEAN_PHOTOS = [
    "https://images.unsplash.com/photo-1447933601403-0c6688de566e?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1559056199-641a0ac8b55e?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1514432324607-a09d9b4aefdd?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1587734195503-904fca47e0e9?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1578922538685-0155e12557c0?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1414808549009-35951c724e9f?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1561766859-f29422062842?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1769437082791-8c9af44d7c28?auto=format&fit=crop&w=600&h=400&q=80",
]

GEAR_PHOTOS = [
    "https://images.unsplash.com/photo-1774801935427-a1fdfc594d78?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1774801935616-fd14e03e802b?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1752757309375-6e7ab48a7a71?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1495474472287-4d71bcdd2085?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1517701550927-30cf4ba1dba5?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1510591509098-f4fdc6d0ff04?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1517668808822-9ebb02f2a0e6?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1544787219-7f47ccb76574?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1442512595331-e89e73853f31?auto=format&fit=crop&w=600&h=400&q=80",
]

GIFT_PHOTOS = [
    "https://images.unsplash.com/photo-1534778101976-62847782c213?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1509042239860-f550ce710b93?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1511920170033-f8396924c348?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1498804103079-a6351b050096?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1461023058943-07fcbe16d735?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1501339847302-ac426a4a7cbb?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1507133750040-4a8f57021571?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1512568400610-62da28bc8a13?auto=format&fit=crop&w=600&h=400&q=80",
    "https://images.unsplash.com/photo-1497935586351-b67a49e012bf?auto=format&fit=crop&w=600&h=400&q=80",
]

# (origin, elevation, tasting_notes, supplier)
BEAN_ORIGINS = [
    ("Ethiopia Yirgacheffe", "1,950m", "jasmine blossom, Meyer lemon, and white peach", "Red Sea Importers"),
    ("Colombia Huila", "1,750m", "salted caramel, milk chocolate, and juicy red plum", "Andean Harvest Co."),
    ("Guatemala Antigua", "1,600m", "toasted hazelnut, cacao nibs, and brown butter", "Highland Green Coffee"),
    ("Kenya Nyeri", "1,850m", "ripe blackcurrant, ruby grapefruit, and sparkling acidity", "Rift Valley Lots"),
    ("Brazil Cerrado", "1,150m", "roasted almond, dark fudge, and syrupy crema", "Sul de Minas Direct"),
    ("Costa Rica Tarrazu", "1,700m", "wildflower honey, dried apricot, and crisp tangerine", "Central Valley Estates"),
    ("Sumatra Mandheling", "1,500m", "bittersweet chocolate, sweet cedar, and warm cardamom", "Archipelago Trade"),
    ("Peru Cajamarca", "1,800m", "panela sugar, poached pear, and velvety hazelnut", "Andean Harvest Co."),
    ("Rwanda Nyamasheke", "1,900m", "hibiscus petal, blood orange, and spiced black tea", "Rift Valley Lots"),
    ("El Salvador Pacamara", "1,650m", "marzipan, golden nectarine, and creamy milk chocolate", "Highland Green Coffee"),
]

# (style_name, brew_tip, price_cents, cost_cents)
BEAN_STYLES = [
    ("Washed Light Roast", "Shines in pour-over, Chemex, and AeroPress.", 1950, 920),
    ("Natural Process Whole Bean", "Fruit-forward sweetness ideal for filter or flash-chilled iced coffee.", 2150, 1040),
    ("Honey Process Micro-Lot", "Balanced syrupy body crafted for V60 and Kalita Wave.", 2290, 1120),
    ("House Espresso 12oz", "Dialed for rich tiger-striped shots and silky oat or dairy lattes.", 1790, 810),
    ("Mountain Water Decaf 12oz", "Chemical-free decaffeination with full late-evening flavor.", 1890, 890),
]

BEAN_NOTES_PUBLISHED = [
    "Roasted Tuesdays & Fridays; 87.5 pt cupping lot.",
    "Top-selling filter SKU — keep 40+ bags stocked.",
    "Fresh crop landed last month; vibrant aromatics.",
    "Pairs well with cafe batch brew feature.",
]

GEAR_ITEMS = [
    ("Ceramic Pour-Over Dripper", "Spiral-ribbed stoneware interior promotes even extraction and bright clarity.", "Kyoto Craft Supply", 3400, 1650),
    ("Gooseneck Pouring Kettle", "Balanced handle and precision spout deliver effortless bloom control.", "BrewWorks Hardware", 6800, 3400),
    ("Precision Digital Brew Scale", "0.1g resolution with auto-start pour timer and splash-resistant deck.", "BrewWorks Hardware", 4900, 2200),
    ("Hand Burr Coffee Grinder", "CNC-machined steel conical burrs with 36 stepped grind clicks.", "SteelMill Co.", 8900, 4400),
    ("Borosilicate Glass Server", "Thermal-shock-resistant 600ml carafe with minimalist ounce markings.", "Kyoto Craft Supply", 2800, 1250),
    ("Double-Wall Espresso Glass", "Hand-blown insulated glass keeps crema hot and fingertips cool.", "Glassline Studio", 2200, 950),
    ("Calibrated Espresso Tamper", "58.5mm flat stainless base with click-calibrated 30lb spring.", "SteelMill Co.", 4500, 2100),
    ("Airtight Coffee Canister", "One-way CO2 degassing valve locks in peak aroma for weeks.", "PantryForm Goods", 3200, 1450),
    ("Barista Milk Frothing Pitcher", "12oz narrow-spout pitcher shaped for crisp rosetta and tulip pours.", "BrewWorks Hardware", 2400, 1050),
    ("Unbleached Cone Filters (100ct)", "Oxygen-whitened Japanese crepe paper for sweet, sediment-free cups.", "Kyoto Craft Supply", 950, 380),
]
GEAR_EDITIONS = [
    ("Matte Obsidian", "deep charcoal glaze"),
    ("Terracotta Clay", "warm terracotta finish"),
    ("Sage Ceramic", "muted botanical sage finish"),
    ("Copper & Walnut", "brushed copper accents with oiled walnut trim"),
    ("Brushed Steel", "satin stainless finish"),
]

GIFT_SETS = [
    ("Morning Ritual Tasting Box", "Three 4oz seasonal single-origin bags roasted to order with tasting cards.", "Corner Roast Packhouse", 3800, 1750),
    ("Pour-Over Starter Kit", "Ceramic dripper, 100 paper filters, and a fresh 12oz single-origin bag.", "Corner Roast Packhouse", 5900, 2850),
    ("Espresso Lover's Trio", "Two signature espresso blends paired with a glazed stoneware demitasse.", "Corner Roast Packhouse", 4800, 2250),
    ("Roaster's Reserve Flight", "Four rare micro-lot samples curated monthly by our head roaster.", "Corner Roast Packhouse", 4600, 2150),
    ("Commuter Travel Coffee Bundle", "Vacuum-insulated tumbler with six single-serve steep coffee packs.", "PantryForm Goods", 4200, 1950),
    ("Summer Cold Brew Home Pack", "Coarse-ground chocolatey cold brew blend and reusable fine-mesh steep bag.", "Corner Roast Packhouse", 3400, 1500),
    ("Cozy Weekend Mug Set", "Two speckled ceramic mugs paired with our flagship House Blend.", "Glassline Studio", 5200, 2400),
    ("Decaf Fireside Sampler", "Two naturally decaffeinated roasts crafted for dessert and late nights.", "Corner Roast Packhouse", 3600, 1650),
    ("World Origins Discovery Set", "East Africa and Latin America side-by-side tasting kit with flavor wheel.", "Corner Roast Packhouse", 4400, 2050),
    ("Barista Gift Card & Tote", "Physical store gift card tucked inside a heavyweight canvas brew tote.", "Corner Roast Packhouse", 5000, 1200),
]
GIFT_EDITIONS = [
    ("Copper Keepsake Tin", "embossed copper storage tin"),
    ("Terracotta Gift Box", "terracotta keepsake box with wax seal"),
    ("Botanical Kraft Wrap", "hand-stamped botanical kraft paper and twine"),
    ("Linen Ribbon Edition", "cream linen-wrapped box with satin ribbon"),
    ("Roaster's Wooden Crate", "reusable pine tasting crate with wood wool"),
]


def _get_or_create_suppliers(db: Session, names: set[str]) -> dict[str, Supplier]:
    existing = {
        s.name: s for s in db.scalars(select(Supplier).where(col(Supplier.name).in_(names))).all()
    }
    for name in sorted(names):
        if name not in existing:
            supplier = Supplier(name=name)
            db.add(supplier)
            existing[name] = supplier
    db.flush()
    return existing


def _build_seed_products(suppliers: dict[str, Supplier]) -> list[Product]:
    products: list[Product] = []

    # 50 beans (44 published, 6 unpublished)
    idx = 0
    for origin_i, (origin, elevation, notes, supplier_name) in enumerate(BEAN_ORIGINS):
        for style_i, (style, brew_tip, price, cost) in enumerate(BEAN_STYLES):
            idx += 1
            name = f"{origin} — {style}"
            published = idx <= 44
            photo = BEAN_PHOTOS[(origin_i * 3 + style_i) % len(BEAN_PHOTOS)]
            products.append(
                Product(
                    name=name,
                    description=(
                        f"Grown at {elevation} in {origin}, this small-batch {style.lower()} "
                        f"opens with {notes}. {brew_tip}"
                    ),
                    category=Category.BEANS,
                    price_cents=price + (idx % 3) * 100,
                    photo_url=photo,
                    is_published=published,
                    cost_cents=cost + (idx % 3) * 40,
                    supplier=suppliers[supplier_name],
                    private_note=(
                        BEAN_NOTES_PUBLISHED[idx % len(BEAN_NOTES_PUBLISHED)]
                        if published
                        else "Pending Q-grader sign-off before storefront launch."
                    ),
                )
            )

    # 50 gear (43 published, 7 unpublished)
    idx = 0
    for item_i, (item_name, desc, supplier_name, price, cost) in enumerate(GEAR_ITEMS):
        for ed_i, (edition, finish_desc) in enumerate(GEAR_EDITIONS):
            idx += 1
            name = f"{item_name} ({edition})"
            published = idx <= 43
            photo = GEAR_PHOTOS[(item_i * 2 + ed_i) % len(GEAR_PHOTOS)]
            products.append(
                Product(
                    name=name,
                    description=f"{desc} Crafted with a {finish_desc} for daily countertop rituals.",
                    category=Category.GEAR,
                    price_cents=price + (idx % 4) * 150,
                    photo_url=photo,
                    is_published=published,
                    cost_cents=cost + (idx % 4) * 60,
                    supplier=suppliers[supplier_name],
                    private_note=(
                        "Reorder threshold: 15 units; 3-week supplier lead time."
                        if published
                        else "Awaiting next container shipment before publishing."
                    ),
                )
            )

    # 50 gifts (43 published, 7 unpublished)
    idx = 0
    for gift_i, (gift_name, desc, supplier_name, price, cost) in enumerate(GIFT_SETS):
        for ed_i, (edition, pack_desc) in enumerate(GIFT_EDITIONS):
            idx += 1
            name = f"{gift_name} — {edition}"
            published = idx <= 43
            photo = GIFT_PHOTOS[(gift_i * 2 + ed_i) % len(GIFT_PHOTOS)]
            products.append(
                Product(
                    name=name,
                    description=(
                        f"{desc} Presented in our {pack_desc} with a handwritten gift note "
                        f"and Corner Roast brew guide."
                    ),
                    category=Category.GIFTS,
                    price_cents=price + (idx % 3) * 200,
                    photo_url=photo,
                    is_published=published,
                    cost_cents=cost + (idx % 3) * 80,
                    supplier=suppliers[supplier_name],
                    private_note=(
                        "High-margin gift SKU — bundle ready in 24h."
                        if published
                        else "Hold in draft for upcoming seasonal campaign."
                    ),
                )
            )

    return products


def seed_products_if_empty(db: Session) -> int:
    existing = db.scalar(select(func.count(col(Product.id)))) or 0
    if existing > 0:
        return 0
    supplier_names = (
        {s for _, _, _, s in BEAN_ORIGINS}
        | {s for _, _, s, _, _ in GEAR_ITEMS}
        | {s for _, _, s, _, _ in GIFT_SETS}
    )
    suppliers = _get_or_create_suppliers(db, supplier_names)
    items = _build_seed_products(suppliers)
    db.add_all(items)
    db.commit()
    return len(items)
