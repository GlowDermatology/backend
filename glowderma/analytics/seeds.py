"""Demo analytics: a handful of synthetic visitor sessions over the week before the demo "now", so the admin
summary (`GET analytics/summary/`) is not empty. Idempotent: the sessions have fixed ids (``uuid5``) and a run
that finds any of them adds nothing. ``seed_demo`` itself refuses to run under the production settings."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from glowderma.analytics.models import AnalyticsEvent
from glowderma.catalog.models import Product
from glowderma.core import enums
from glowderma.core.seeding import SeedContext, register_seeder

SESSIONS = 24
SEARCHES = ("serum", "krem spf", "tonik", "niacinamide", "serum", "krem spf", "serum")
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "glowderma/demo/analytics")
Name = enums.AnalyticsEventName


def session_id(index: int) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"session-{index}")


def event(
    name: str, session: uuid.UUID, at: datetime, *, product_id: int | None = None, query: str | None = None
) -> AnalyticsEvent:
    return AnalyticsEvent(
        name=name,
        session_id=session,
        path="/",
        product_id=product_id,
        props={"query": query} if query else {},
        occurred_at=at,
        received_at=at,
    )


@register_seeder("analytics", order=100)
def seed_analytics(ctx: SeedContext) -> None:
    sessions = [session_id(index) for index in range(SESSIONS)]
    if AnalyticsEvent.objects.filter(session_id__in=sessions).exists():
        return
    product_ids = list(
        Product.objects.filter(status=enums.ProductStatus.ACTIVE)
        .order_by("pk")
        .values_list("pk", flat=True)[:6]
    )
    rows: list[AnalyticsEvent] = []
    for index, session in enumerate(sessions):
        start = ctx.anchor - timedelta(days=index % 7, minutes=index * 7)
        steps: list[tuple[str, int, dict[str, Any]]] = [(Name.PAGE_VIEW, 0, {})]
        if index % 3 == 0:
            steps.append((Name.SEARCH, 1, {"query": SEARCHES[index % len(SEARCHES)]}))
        if product_ids:
            product_id = product_ids[index % len(product_ids)]
            steps.append((Name.PRODUCT_VIEW, 2, {"product_id": product_id}))
            if index % 2 == 0:
                steps.append((Name.ADD_TO_CART, 3, {"product_id": product_id}))
            if index % 4 == 0:
                steps.append((Name.CHECKOUT_START, 4, {}))
            if index % 8 == 0:
                steps.append((Name.PURCHASE, 5, {}))
        if index % 5 == 0:
            steps.append((Name.BOOKING_START, 6, {}))
        if index % 10 == 0:
            steps.append((Name.BOOKING_CONFIRMED, 7, {}))
        rows.extend(
            event(name, session, start + timedelta(minutes=minutes), **fields)
            for name, minutes, fields in steps
        )
    AnalyticsEvent.objects.bulk_create(rows)
