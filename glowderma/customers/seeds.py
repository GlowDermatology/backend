"""Demo wishlist: a few saved products for the demo customer (Malika). Idempotent (a saved product is
skipped); a missing customer or catalog is tolerated, so the seeder also runs standalone."""

from __future__ import annotations

from datetime import timedelta

from glowderma.accounts.models import Customer
from glowderma.accounts.seeds import MALIKA_ID
from glowderma.catalog import selectors as catalog_selectors
from glowderma.core.seeding import SeedContext, register_seeder
from glowderma.customers.models import WishlistItem

SAVED = 4


@register_seeder("customers", order=95)
def seed_wishlist(ctx: SeedContext) -> None:
    customer = Customer.objects.filter(pk=MALIKA_ID).first()
    if customer is None:
        return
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
