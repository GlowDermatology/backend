"""Factories of the customers module's own table."""

from __future__ import annotations

from factory.declarations import SubFactory
from factory.django import DjangoModelFactory

from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.customers.models import WishlistItem


class WishlistItemFactory(DjangoModelFactory[WishlistItem]):
    class Meta:
        model = WishlistItem

    customer = SubFactory(CustomerFactory)  # type: ignore[no-untyped-call]
    product = SubFactory(ProductFactory)  # type: ignore[no-untyped-call]
