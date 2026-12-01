"""The demo seeders of the wishlist and the analytics events: idempotent, and the summary reads them."""

from __future__ import annotations

from datetime import timedelta

import pytest

from glowderma.accounts.seeds import MALIKA_ID
from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.analytics.models import AnalyticsEvent
from glowderma.analytics.seeds import seed_analytics
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.core import timeutils
from glowderma.core.seeding import SeedContext
from glowderma.customers.models import WishlistItem
from glowderma.customers.seeds import seed_wishlist
from glowderma.reporting import selectors

pytestmark = pytest.mark.django_db


def context() -> SeedContext:
    return SeedContext(anchor=timeutils.now(), keep_open=False)


def test_analytics_seed_is_idempotent_and_fills_the_summary() -> None:
    ProductFactory.create_batch(3)
    ctx = context()
    seed_analytics(ctx)
    count = AnalyticsEvent.objects.count()
    assert count > 24
    seed_analytics(ctx)
    assert AnalyticsEvent.objects.count() == count
    today = timeutils.local_date(ctx.anchor)
    window = selectors.dashboard_window("month", today)
    summary = selectors.analytics_summary(window)
    assert summary["sessions"] > 0 and summary["funnel"]["product_view"] > 0
    assert summary["top_searches"] and summary["top_products"]
    assert AnalyticsEvent.objects.filter(occurred_at__gt=ctx.anchor + timedelta(minutes=10)).count() == 0


def test_wishlist_seed_is_idempotent_and_tolerates_a_missing_customer() -> None:
    ProductFactory.create_batch(5)
    seed_wishlist(context())  # no demo customer yet: nothing happens
    assert not WishlistItem.objects.exists()
    CustomerFactory.create(pk=MALIKA_ID)
    seed_wishlist(context())
    seed_wishlist(context())
    assert WishlistItem.objects.filter(customer_id=MALIKA_ID).count() == 4
