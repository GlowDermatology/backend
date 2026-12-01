"""``POST events/`` (customer contract §2.17): the first-party analytics collector."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from django.core.cache import cache

from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.analytics.models import AnalyticsEvent
from glowderma.core import enums, timeutils
from glowderma.core.throttling import DEFAULT_THROTTLE_RATES
from glowderma.customers.tests.p1_support import Signed, app_client

pytestmark = pytest.mark.django_db
EVENTS = "/api/v1/events/"


def event(name: str = "page_view", **fields: Any) -> dict[str, Any]:
    return {"name": name, "path": "/products", **fields}


def post(events: list[dict[str, Any]], client: Any = None, session: uuid.UUID | None = None) -> Any:
    body = {"session_id": str(session or uuid.uuid4()), "events": events}
    return (client or app_client()).post(EVENTS, body)


def test_a_valid_batch_is_202_with_the_counts_and_one_insert(django_assert_num_queries: Any) -> None:
    session = uuid.uuid4()
    batch = [event("page_view"), event("product_view", product_id=7, props={"source": "list", "position": 3})]
    with django_assert_num_queries(1):
        response = post(batch, session=session)
    assert (response.status_code, response.data) == (202, {"accepted": 2, "dropped": 0})
    assert response["Cache-Control"] == "no-store"
    rows = list(AnalyticsEvent.objects.order_by("id"))
    assert [row.name for row in rows] == ["page_view", "product_view"]
    assert {row.session_id for row in rows} == {session}
    assert rows[1].product_id == 7 and rows[1].props == {"source": "list", "position": 3}
    assert all(row.customer_id is None and row.received_at is not None for row in rows)


def test_every_allowed_name_is_accepted() -> None:
    names = enums.AnalyticsEventName.values
    assert len(names) == 16
    response = post([event(name) for name in names[:20]])
    assert response.data == {"accepted": 16, "dropped": 0}


def test_more_than_20_events_or_none_is_400() -> None:
    assert post([event()] * 21).status_code == 400
    assert post([event()] * 20).status_code == 202
    assert post([]).status_code == 400
    assert AnalyticsEvent.objects.count() == 20


def test_session_id_must_be_a_uuid() -> None:
    response = app_client().post(EVENTS, {"session_id": "nope", "events": [event()]})
    assert response.status_code == 400
    assert app_client().post(EVENTS, {"events": [event()]}).status_code == 400


def test_an_unknown_name_is_dropped_and_counted_not_rejected() -> None:
    response = post([event("page_view"), event("teleport"), event("x" * 64)])
    assert (response.status_code, response.data) == (202, {"accepted": 1, "dropped": 2})
    assert list(AnalyticsEvent.objects.values_list("name", flat=True)) == ["page_view"]
    assert post([event("n" * 65)]).status_code == 400  # not even a plausible name


def test_the_path_is_validated() -> None:
    assert post([event(path="products")]).status_code == 400
    assert post([event(path="")]).status_code == 400
    assert post([event(path="/" + "a" * 300)]).status_code == 400
    assert post([event(path="/" + "a" * 299)]).status_code == 202


@pytest.mark.parametrize(
    "props",
    [
        {"query": "+998 90 123 45 67"},
        {"query": "(998)901234567"},
        {"query": "1234567"},
        {"note": "write to me@example.com"},
        {"note": "a@b.c"},
    ],
)
def test_a_phone_or_an_email_drops_the_event(props: dict[str, Any]) -> None:
    response = post([event("search", props=props), event("page_view")])
    assert response.data == {"accepted": 1, "dropped": 1}
    assert list(AnalyticsEvent.objects.values_list("name", flat=True)) == ["page_view"]


@pytest.mark.parametrize(
    "props",
    [
        {"nested": {"a": 1}},
        {"items": [1, 2]},
        {"Bad-Key": 1},
        {"k" * 41: 1},
        {"long": "x" * 201},
        {f"k{chr(97 + i)}": i for i in range(21)},  # 21 keys
        [1, 2],
        "text",
    ],
)
def test_props_that_break_the_rules_drop_the_event(props: Any) -> None:
    response = post([event("search", props=props)])
    assert response.data == {"accepted": 0, "dropped": 1}


def test_props_of_the_allowed_types_are_kept() -> None:
    props = {"query": "serum 2024", "results": 12, "ratio": 0.5, "in_stock": True, "brand": None}
    assert post([event("search", props=props)]).data["accepted"] == 1
    assert AnalyticsEvent.objects.get().props == props
    assert post([event("search", props={"price": 1500000})]).data["accepted"] == 1  # numbers are not phones


def test_props_over_2_kb_drop_the_event() -> None:
    big = {f"k{chr(97 + i % 26)}{chr(97 + i // 26)}": "y" * 150 for i in range(20)}  # 20 keys, > 2 KB
    assert len(str(big)) > 2048
    assert post([event("search", props=big)]).data == {"accepted": 0, "dropped": 1}


def test_occurred_at_is_clamped_to_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    now = timeutils.now()
    monkeypatch.setattr(timeutils, "now", lambda: now)
    inside = now - timedelta(hours=3)
    batch = [
        event(occurred_at=inside.isoformat()),
        event(occurred_at=(now - timedelta(hours=25)).isoformat()),
        event(occurred_at=(now + timedelta(minutes=6)).isoformat()),
        event(occurred_at=(now + timedelta(minutes=4)).isoformat()),
        event(),  # absent
    ]
    assert post(batch).data["accepted"] == 5
    stamps = list(AnalyticsEvent.objects.order_by("id").values_list("occurred_at", flat=True))
    assert stamps == [inside, now, now, now + timedelta(minutes=4), now]


def test_an_unparsable_occurred_at_is_400() -> None:
    assert post([event(occurred_at="yesterday-ish")]).status_code == 400


def test_the_customer_is_attached_when_the_request_is_authenticated() -> None:
    signed = Signed(CustomerFactory.create())
    assert post([event()], client=signed.client).status_code == 202
    assert AnalyticsEvent.objects.get().customer_id == signed.customer.pk


def test_an_invalid_bearer_is_refused() -> None:
    client = app_client(HTTP_AUTHORIZATION="Bearer not-a-token")
    assert post([event()], client=client).status_code == 401


def test_no_idempotency_key_and_no_csrf_are_needed() -> None:
    from rest_framework.test import APIClient

    from glowderma.accounts.tests.factories import device_headers

    client = APIClient(enforce_csrf_checks=True)
    client.credentials(**device_headers())
    body = {"session_id": str(uuid.uuid4()), "events": [event()]}
    assert client.post(EVENTS, body, format="json").status_code == 202


def test_the_events_scope_is_registered_and_limits_a_device() -> None:
    assert DEFAULT_THROTTLE_RATES["events"] == "60/min"
    cache.clear()
    from django.test import override_settings

    with override_settings(THROTTLE_RATES={"events": "2/min"}):
        client = app_client(fid="fid-throttle-0001")
        assert [post([event()], client=client).status_code for _ in range(3)] == [202, 202, 429]
        other = app_client(fid="fid-throttle-0002")
        assert post([event()], client=other).status_code == 202
    cache.clear()
