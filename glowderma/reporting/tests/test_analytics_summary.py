"""``GET analytics/summary/``: funnels in distinct sessions, visitors, folded top searches, top products."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from rest_framework.test import APIClient

from glowderma.analytics.models import AnalyticsEvent
from glowderma.analytics.tests.factories import AnalyticsEventFactory
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.core import seeding
from glowderma.core.timeutils import TASHKENT

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 10, 24, 12, 0, tzinfo=TASHKENT)
URL = "/api/v1/admin/analytics/summary/"


def get(client: APIClient, **params: Any) -> Any:
    with seeding.pinned_clock(NOW):
        return client.get(URL, params)


def add(name: str, session: uuid.UUID, *, at: datetime = NOW, **fields: Any) -> AnalyticsEvent:
    return AnalyticsEventFactory.create(name=name, session_id=session, occurred_at=at, **fields)


def test_the_shape_with_no_events(staff_client: APIClient) -> None:
    response = get(staff_client)
    assert response.status_code == 200, response.json()
    assert response.json() == {
        "range": "today",
        "from": "2026-10-24",
        "to": "2026-10-24",
        "funnel": {"product_view": 0, "add_to_cart": 0, "checkout_start": 0, "purchase": 0},
        "booking_funnel": {"booking_start": 0, "booking_confirmed": 0},
        "sessions": 0,
        "top_searches": [],
        "top_products": [],
    }


def test_funnel_steps_count_distinct_sessions(staff_client: APIClient) -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for session in (a, a, a, b, c):  # three views in one session count once
        add("product_view", session)
    add("add_to_cart", a)
    add("add_to_cart", a)
    add("add_to_cart", b)
    add("checkout_start", a)
    add("purchase", a)
    add("booking_start", b)
    add("booking_start", b)
    add("booking_confirmed", c)
    add("page_view", uuid.uuid4())  # a visitor with only a page view still counts as a session
    body = get(staff_client).json()
    assert body["funnel"] == {"product_view": 3, "add_to_cart": 2, "checkout_start": 1, "purchase": 1}
    assert body["booking_funnel"] == {"booking_start": 1, "booking_confirmed": 1}
    assert body["sessions"] == 4


def test_top_searches_fold_case_and_spaces_and_cap_at_ten(staff_client: APIClient) -> None:
    session = uuid.uuid4()
    for query in ("Serum", "serum ", "  SERUM", "Krem  SPF", "krem spf"):
        add("search", session, props={"query": query})
    add("search", session, props={"query": ""})  # blank: ignored
    add("search", session, props={"results": 3})  # no query: ignored
    add("page_view", session, props={"query": "ignored"})  # not a search event
    for index in range(12):
        add("search", session, props={"query": f"term {index:02d}"})
    searches = get(staff_client).json()["top_searches"]
    assert searches[:2] == [{"query": "serum", "count": 3}, {"query": "krem spf", "count": 2}]
    assert len(searches) == 10
    assert [row["query"] for row in searches[2:5]] == ["term 00", "term 01", "term 02"]  # ties by term


def test_top_products_are_named_and_capped_at_five(staff_client: APIClient) -> None:
    products = ProductFactory.create_batch(7)
    session = uuid.uuid4()
    for rank, product in enumerate(products):
        for _ in range(rank + 1):
            add("product_view", session, product_id=product.pk)
    add("product_view", session, product_id=999_999_999)  # a product that no longer exists is left out
    add("add_to_cart", session, product_id=products[0].pk)  # not a view
    top = get(staff_client).json()["top_products"]
    assert [row["product_id"] for row in top] == [p.pk for p in reversed(products[2:])]
    assert top[0] == {"product_id": products[6].pk, "name": products[6].name_uz, "views": 7}


def test_the_range_decides_which_events_count(staff_client: APIClient) -> None:
    session = uuid.uuid4()
    add("product_view", session, at=NOW)
    add("product_view", uuid.uuid4(), at=NOW - timedelta(days=3))
    add("product_view", uuid.uuid4(), at=NOW - timedelta(days=20))
    add("product_view", uuid.uuid4(), at=NOW - timedelta(days=40))
    assert get(staff_client).json()["funnel"]["product_view"] == 1
    week = get(staff_client, range="week").json()
    assert (week["range"], week["from"], week["to"], week["funnel"]["product_view"]) == (
        "week",
        "2026-10-18",
        "2026-10-24",
        2,
    )
    assert get(staff_client, range="month").json()["funnel"]["product_view"] == 3
    custom = get(staff_client, range="custom", **{"from": "2026-10-01", "to": "2026-10-10"}).json()
    assert (custom["from"], custom["to"], custom["funnel"]["product_view"]) == ("2026-10-01", "2026-10-10", 1)


def test_range_parsing_is_the_dashboards(staff_client: APIClient) -> None:
    assert get(staff_client, range="year").status_code == 400
    assert get(staff_client, range="custom").status_code == 400  # from and to are required
    assert get(staff_client, range="custom", **{"from": "2026-10-10", "to": "2026-10-01"}).status_code == 400
    assert get(staff_client, range="custom", **{"from": "2026-10-20", "to": "2026-12-01"}).status_code == 400
    ignored = get(staff_client, range="week", **{"from": "garbage"})
    assert ignored.status_code == 200  # from/to are ignored unless range=custom


def test_permission(anon_client: APIClient, staff_client: APIClient) -> None:
    assert anon_client.get(URL).status_code == 401
    assert get(staff_client).status_code == 200


def test_a_bounded_number_of_queries(staff_client: APIClient, django_assert_max_num_queries: Any) -> None:
    products = ProductFactory.create_batch(5)
    for index in range(30):
        session = uuid.uuid4()
        add("product_view", session, product_id=products[index % 5].pk)
        add("search", session, props={"query": f"q{index % 7}"})
        add("purchase", session)
    # auth + session checks aside, the summary itself is five reads (steps, sessions, searches, products,
    # names); the bound leaves room for the authentication queries only.
    with django_assert_max_num_queries(14):
        assert get(staff_client).status_code == 200
