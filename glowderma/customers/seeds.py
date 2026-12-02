"""Demo data of `customers`: a few saved products for the demo customer (Malika), the customer tags and two
staff notes on her card. Idempotent (a saved product, a tag slug and a customer that already has notes are
skipped); a missing customer or catalog is tolerated, so the seeder also runs standalone."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model

from glowderma.accounts.models import Customer
from glowderma.accounts.seeds import MALIKA_ID
from glowderma.catalog import selectors as catalog_selectors
from glowderma.core import enums
from glowderma.core.seeding import SeedContext, register_seeder
from glowderma.customers.models import CustomerNote, CustomerTag, CustomerTagLink, WishlistItem

SAVED = 4
ADMIN_EMAIL = "admin@glowderma.uz"

# slug, color, (uz, ru, en); the display order is the list order
TAGS = (
    ("vip", enums.CustomerTagColor.GOLD, ("VIP", "VIP", "VIP")),
    ("sodiq", enums.CustomerTagColor.GREEN, ("Sodiq mijoz", "Постоянный клиент", "Loyal")),
    ("allergiya", enums.CustomerTagColor.RED, ("Allergiya", "Аллергия", "Allergy")),
    ("blogger", enums.CustomerTagColor.PURPLE, ("Blogger", "Блогер", "Blogger")),
)
MALIKA_TAGS = ("vip", "sodiq")
MALIKA_NOTES = (
    "Retinolga sezgir teri: yangi mahsulotni avval sinab ko‘rish tavsiya qilindi.",
    "Dushanba kunlari soat 18:00 dan keyin qo‘ng‘iroq qilish qulay.",
)


def _seed_tags(customer: Customer | None) -> None:
    for position, (slug, color, (uz, ru, en)) in enumerate(TAGS):
        CustomerTag.objects.get_or_create(
            slug=slug,
            defaults={"name_uz": uz, "name_ru": ru, "name_en": en, "color": color, "position": position},
        )
    if customer is None:
        return
    for tag in CustomerTag.objects.filter(slug__in=MALIKA_TAGS):
        CustomerTagLink.objects.get_or_create(customer=customer, tag=tag)


def _seed_notes(ctx: SeedContext, customer: Customer) -> None:
    if CustomerNote.objects.filter(customer=customer).exists():
        return
    author = get_user_model().objects.filter(email=ADMIN_EMAIL).first()
    for position, body in enumerate(MALIKA_NOTES):
        stamp = ctx.anchor - timedelta(days=position + 1)
        CustomerNote.objects.create(
            customer=customer, author=author, body=body, created_at=stamp, updated_at=stamp
        )


@register_seeder("customers", order=95)
def seed_wishlist(ctx: SeedContext) -> None:
    customer = Customer.objects.filter(pk=MALIKA_ID).first()
    _seed_tags(customer)
    if customer is None:
        return
    _seed_notes(ctx, customer)
    product_ids = list(
        catalog_selectors.customer_visible_products().order_by("pk").values_list("pk", flat=True)[:SAVED]
    )
    saved = set(WishlistItem.objects.filter(customer=customer).values_list("product_id", flat=True))
    for position, product_id in enumerate(product_ids):
        if product_id not in saved:
            WishlistItem.objects.create(
                customer=customer,
                product_id=product_id,
                created_at=ctx.anchor - timedelta(hours=position + 1),
            )
