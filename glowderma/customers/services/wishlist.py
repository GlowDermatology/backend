"""The signed-in customer's wishlist writes (customer contract §2.16), under the same signed-in lock as the
profile so two concurrent adds cannot pass the cap together."""

from __future__ import annotations

from django.conf import settings
from django.db import transaction
from rest_framework.exceptions import NotFound

from glowderma.accounts import services as account_services
from glowderma.core.api.exceptions import WishlistFull
from glowderma.customers import selectors
from glowderma.customers.models import WishlistItem


def add_to_wishlist(customer_id: int, product_id: int, *, sid: str | account_services.NoSession) -> bool:
    """``PUT me/wishlist/{product_id}/``: save the product; ``True`` when the row is new, ``False`` when
    it was already saved. 404 for a product a customer cannot see; 409 ``wishlist_full`` once
    ``WISHLIST_MAX_ITEMS`` rows exist (an already saved product never fails on the cap)."""
    limit = int(settings.WISHLIST_MAX_ITEMS)
    with transaction.atomic():
        account_services.lock_signed_in_customer(customer_id, sid)
        if not selectors.visible_product_ids([product_id]):
            raise NotFound
        if selectors.has_item(customer_id, product_id):
            return False
        if selectors.wishlist_count(customer_id) >= limit:
            raise WishlistFull(details={"limit": limit}, params={"limit": limit})
        WishlistItem.objects.create(customer_id=customer_id, product_id=product_id)
        return True


def remove_from_wishlist(customer_id: int, product_id: int) -> None:
    """``DELETE me/wishlist/{product_id}/``: nothing happens when the product is not saved."""
    WishlistItem.objects.filter(customer_id=customer_id, product_id=product_id).delete()
