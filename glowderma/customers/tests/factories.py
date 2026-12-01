"""Factories of the customers module's own tables."""

from __future__ import annotations

from factory.declarations import Sequence, SubFactory
from factory.django import DjangoModelFactory

from glowderma.accounts.tests.factories import CustomerFactory, StaffUserFactory
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.core import enums
from glowderma.customers.models import CustomerNote, CustomerTag, CustomerTagLink, WishlistItem


class WishlistItemFactory(DjangoModelFactory[WishlistItem]):
    class Meta:
        model = WishlistItem

    customer = SubFactory(CustomerFactory)  # type: ignore[no-untyped-call]
    product = SubFactory(ProductFactory)  # type: ignore[no-untyped-call]


class CustomerTagFactory(DjangoModelFactory[CustomerTag]):
    class Meta:
        model = CustomerTag

    slug = Sequence(lambda n: f"tag-{n}")  # type: ignore[no-untyped-call]
    name_uz = Sequence(lambda n: f"Yorliq {n}")  # type: ignore[no-untyped-call]
    color = enums.CustomerTagColor.GRAY
    position = Sequence(lambda n: n)  # type: ignore[no-untyped-call]


class CustomerNoteFactory(DjangoModelFactory[CustomerNote]):
    class Meta:
        model = CustomerNote

    customer = SubFactory(CustomerFactory)  # type: ignore[no-untyped-call]
    author = SubFactory(StaffUserFactory)  # type: ignore[no-untyped-call]
    body = "Qo‘ng‘iroq qilindi."


class CustomerTagLinkFactory(DjangoModelFactory[CustomerTagLink]):
    class Meta:
        model = CustomerTagLink

    customer = SubFactory(CustomerFactory)  # type: ignore[no-untyped-call]
    tag = SubFactory(CustomerTagFactory)  # type: ignore[no-untyped-call]
