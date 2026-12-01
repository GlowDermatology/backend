"""``GET activity/``: the panel's cheap poll (nav counts, the newest order and booking, what is new since)."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from django.conf import settings
from django.db import connection
from rest_framework.test import APIClient

from glowderma.accounts import tokens
from glowderma.accounts.tests.factories import AuthSessionFactory, CustomerFactory, StaffUserFactory
from glowderma.appointments.tests.factories import AppointmentFactory
from glowderma.commerce.tests.factories import OrderFactory
from glowderma.core import enums, seeding
from glowderma.core.timeutils import TASHKENT
from glowderma.reporting import selectors

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 10, 24, 12, 0, tzinfo=TASHKENT)
URL = "/api/v1/admin/activity/"


def _get(client: APIClient, **params: Any) -> Any:
    with seeding.pinned_clock(NOW):
        return client.get(URL, params)


def test_empty_database(staff_client: APIClient) -> None:
    response = _get(staff_client)
    assert response.status_code == 200, response.json()
    assert response["Cache-Control"] == "no-store"
    assert response.json() == {
        "orders_processing": 0,
        "appointments_pending": 0,
        "delivery_issues_open": 0,
        "latest_order": None,
        "latest_appointment": None,
        "new_orders": 0,
        "new_appointments": 0,
        "generated_at": "2026-10-24T12:00:00+05:00",
    }


def test_counts_latest_rows_and_new_since(staff_client: APIClient) -> None:
    customer = CustomerFactory.create(name="Malika")
    OrderFactory.create(customer=customer, created_at=NOW - timedelta(hours=5))
    boundary = OrderFactory.create(customer=customer, paid=True, created_at=NOW - timedelta(hours=2))
    newest = OrderFactory.create(customer=customer, paid=True, created_at=NOW - timedelta(minutes=10))
    AppointmentFactory.create(created_at=NOW - timedelta(hours=3))
    visit = AppointmentFactory.create(
        customer=customer, start=NOW + timedelta(days=1), created_at=NOW - timedelta(minutes=5)
    )
    since = boundary.created_at.isoformat()
    body = _get(staff_client, since=since).json()
    assert body["orders_processing"] == 2
    assert body["appointments_pending"] == 2
    assert body["latest_order"]["id"] == newest.pk
    assert body["latest_order"]["customer_name"] == "Malika"
    assert body["latest_order"]["total"] == newest.total
    assert body["latest_appointment"]["id"] == visit.pk
    assert body["latest_appointment"]["specialist_name"] == visit.professional.name
    assert body["latest_appointment"]["customer_name"] == "Malika"
    assert (body["new_orders"], body["new_appointments"]) == (1, 1)  # strictly after: the boundary is not new
    without = _get(staff_client).json()
    assert (without["new_orders"], without["new_appointments"]) == (0, 0)
    assert without["latest_order"]["id"] == newest.pk


def test_since_is_clamped_to_24_hours_and_a_future_since_counts_nothing(staff_client: APIClient) -> None:
    OrderFactory.create(created_at=NOW - timedelta(hours=30))
    recent = OrderFactory.create(created_at=NOW - timedelta(hours=23))
    old = _get(staff_client, since=(NOW - timedelta(days=30)).isoformat()).json()
    assert old["new_orders"] == 1
    assert old["latest_order"]["id"] == recent.pk
    future = _get(staff_client, since=(NOW + timedelta(days=1)).isoformat()).json()
    assert future["new_orders"] == 0


def test_since_must_carry_an_offset(staff_client: APIClient) -> None:
    for value in ("2026-10-24T10:00:00", "yesterday"):
        response = _get(staff_client, since=value)
        assert response.status_code == 400
        assert [(e["field"], e["code"]) for e in response.json()["errors"]] == [("since", "invalid")]


def test_query_count_is_five_or_fewer(django_assert_max_num_queries: Any) -> None:
    OrderFactory.create(created_at=NOW - timedelta(hours=1))
    AppointmentFactory.create(created_at=NOW - timedelta(hours=1))
    with django_assert_max_num_queries(5):
        body = selectors.activity(NOW - timedelta(hours=2), NOW)
    assert (body["new_orders"], body["new_appointments"]) == (1, 1)
    with django_assert_max_num_queries(5):
        selectors.activity(None, NOW)


def test_both_created_at_lookups_are_index_backed() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexname FROM pg_indexes "
            "WHERE tablename IN ('commerce_order', 'appointments_appointment')"
        )
        names = {row[0] for row in cursor.fetchall()}
    assert {"order_created_idx", "appointment_created_idx"} <= names


def test_a_specialist_account_is_refused() -> None:
    specialist = StaffUserFactory.create(role=enums.StaffRole.SPECIALIST)
    access, _ = tokens.issue_access(AuthSessionFactory.create(staff=specialist))
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {access}", HTTP_X_GD_INTERNAL_SECRET=settings.INTERNAL_API_SECRET
    )
    assert client.get(URL).status_code == 403
    assert client.get("/api/v1/admin/nav-counts/").status_code == 403  # the same rule as nav-counts
