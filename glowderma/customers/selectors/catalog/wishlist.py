"""The signed-in customer's wishlist (customer contract §2.16): the saved products a customer can still see.

Rows of products that went hidden, inactive or were priced below the online minimum stay in
``customers_wishlistitem`` (they come back with the product) but are skipped by every read here. The cards
are the catalog's own ``ProductCard`` builder, so a wishlist row looks exactly like a list row."""

from __future__ import annotations

from typing import Any, Final

from django.db.models import QuerySet

from glowderma.catalog import selectors as catalog_selectors
from glowderma.customers.models import WishlistItem
from glowderma.customers.selectors.catalog import products

WISHLIST_IDS_LIMIT: Final = 500


def visible_items(customer_id: int) -> QuerySet[WishlistItem]:
    """The customer's rows whose product a customer may see, newest first (ties by id); the product, its
    category and brand come with the row. Index ``customers_wishlist_recent``."""
    return (
        WishlistItem.objects.filter(
            customer_id=customer_id,
            product_id__in=catalog_selectors.customer_visible_products().values("pk"),
        )
        .select_related("product__category", "product__brand")
        .order_by("-created_at", "-id")
    )


def wishlist_cards(items: list[WishlistItem], lang: str, customer_id: int) -> list[dict[str, Any]]:
    """``ProductCard`` rows of one page of :func:`visible_items`, in its order: one stock read, one image
    query and one cart query for the page."""
    return products.product_cards([item.product for item in items], lang, customer_id)


def wishlist_ids(customer_id: int) -> list[int]:
    """The saved visible product ids, newest first, at most ``WISHLIST_IDS_LIMIT``."""
    return list(visible_items(customer_id).values_list("product_id", flat=True)[:WISHLIST_IDS_LIMIT])


def wishlist_count(customer_id: int) -> int:
    """All saved rows, hidden products included (what the cap counts)."""
    return WishlistItem.objects.filter(customer_id=customer_id).count()


def has_item(customer_id: int, product_id: int) -> bool:
    return WishlistItem.objects.filter(customer_id=customer_id, product_id=product_id).exists()
