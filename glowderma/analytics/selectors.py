"""Reads of `analytics` for the admin summary (`reporting`): distinct sessions per funnel step, the visitor
count, the most searched terms and the most viewed products. Every query is bounded by the window's
``occurred_at`` range (index ``analytics_event_name_time`` / ``analytics_event_time``)."""

from __future__ import annotations

from datetime import datetime
from typing import Final

from django.db.models import Count

from glowderma.analytics.models import AnalyticsEvent
from glowderma.core import enums

TOP_SEARCHES: Final = 10
TOP_PRODUCTS: Final = 5
SEARCH_SCAN_LIMIT: Final = 50_000  # newest search events folded in Python (the term lives in a JSON key)


def step_sessions(start: datetime, end: datetime, names: list[str]) -> dict[str, int]:
    """Distinct sessions per event name in ``[start, end)`` (names with no event answer 0): one query."""
    counts = dict.fromkeys(names, 0)
    rows = (
        AnalyticsEvent.objects.filter(name__in=names, occurred_at__gte=start, occurred_at__lt=end)
        .values("name")
        .annotate(sessions=Count("session_id", distinct=True))
    )
    for row in rows:
        counts[row["name"]] = int(row["sessions"])
    return counts


def session_count(start: datetime, end: datetime) -> int:
    return int(
        AnalyticsEvent.objects.filter(occurred_at__gte=start, occurred_at__lt=end)
        .values("session_id")
        .distinct()
        .count()
    )


def fold_query(text: str) -> str:
    """A search term as it is counted: trimmed, lower-cased, inner whitespace collapsed."""
    return " ".join(text.lower().split())


def top_searches(start: datetime, end: datetime) -> list[dict[str, int | str]]:
    """The ten most searched terms (``search`` events' ``props.query``, folded), most first, ties by term;
    one query. Counts events, not sessions."""
    rows = (
        AnalyticsEvent.objects.filter(
            name=enums.AnalyticsEventName.SEARCH, occurred_at__gte=start, occurred_at__lt=end
        )
        .filter(props__query__isnull=False)
        .order_by("-occurred_at")
        .values_list("props__query", flat=True)[:SEARCH_SCAN_LIMIT]
    )
    counts: dict[str, int] = {}
    for value in rows:
        if isinstance(value, str) and (term := fold_query(value)):
            counts[term] = counts.get(term, 0) + 1
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:TOP_SEARCHES]
    return [{"query": term, "count": count} for term, count in ranked]


def top_viewed_products(start: datetime, end: datetime) -> list[dict[str, int]]:
    """The five most viewed products (``product_view`` events with a ``product_id``): ``{product_id, views}``,
    most first, ties by id; one query."""
    rows = (
        AnalyticsEvent.objects.filter(
            name=enums.AnalyticsEventName.PRODUCT_VIEW,
            product_id__isnull=False,
            occurred_at__gte=start,
            occurred_at__lt=end,
        )
        .values("product_id")
        .annotate(views=Count("id"))
        .order_by("-views", "product_id")[:TOP_PRODUCTS]
    )
    return [{"product_id": row["product_id"] or 0, "views": int(row["views"])} for row in rows]
