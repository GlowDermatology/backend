"""``GET dashboard/`` additions: the previous window's figures, the appointment block, the appointment
buckets, the top products and the order status breakdown."""

from datetime import datetime, timedelta
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.appointments.tests.factories import AppointmentFactory
from glowderma.catalog.tests.factories import ProductFactory
from glowderma.commerce.tests.factories import OrderFactory, OrderItemFactory
from glowderma.core import enums, seeding
from glowderma.core.timeutils import TASHKENT
from glowderma.payments.tests.factories import PaymentFactory, RefundFactory
from glowderma.reporting import selectors

pytestmark = pytest.mark.django_db
NOW = datetime(2026, 10, 24, 12, 0, tzinfo=TASHKENT)
URL = "/api/v1/admin/dashboard/"
TODAY = NOW.replace(hour=0)
YESTERDAY = TODAY - timedelta(days=1)


def _get(client: APIClient, **params: Any) -> Any:
    with seeding.pinned_clock(NOW):
        return client.get(URL, params)


def _visit(start: datetime, status: str, price: int = 150_000, **extra: Any) -> Any:
    fields: dict[str, Any] = {}
    if status in (enums.AppointmentStatus.CONFIRMED, enums.AppointmentStatus.ATTENDED):
        fields["confirmed_at"] = start - timedelta(days=1)
    if status == enums.AppointmentStatus.ATTENDED:
        fields["attended_at"] = start
    if status == enums.AppointmentStatus.CANCELLED:
        fields.update(cancelled_at=start - timedelta(hours=3), cancelled_by="customer")
    if status == enums.AppointmentStatus.REJECTED:
        fields["rejected_at"] = start - timedelta(hours=3)
    return AppointmentFactory.create(start=start, status=status, price=price, **fields, **extra)


def test_previous_window_figures(staff_client: APIClient) -> None:
    for confirmed in (NOW.replace(hour=9), YESTERDAY.replace(hour=10)):
        order = OrderFactory.create(paid=True, created_at=confirmed - timedelta(minutes=3))
        PaymentFactory.create(order=order, amount=100_000, confirmed_at=confirmed)
    refunded = OrderFactory.create(paid=True, created_at=YESTERDAY.replace(hour=15))
    payment = PaymentFactory.create(order=refunded, amount=80_000, confirmed_at=YESTERDAY.replace(hour=15))
    RefundFactory.create(payment=payment, amount=30_000, succeeded=True)
    CustomerFactory.create(registered_at=NOW.replace(hour=8))
    CustomerFactory.create(registered_at=YESTERDAY.replace(hour=8))
    CustomerFactory.create(registered_at=YESTERDAY.replace(hour=20))
    CustomerFactory.create(registered_at=YESTERDAY - timedelta(days=3))
    body = _get(staff_client).json()
    assert body["stats"]["orders"] == 1
    assert body["previous"] == {"orders": 2, "revenue": 150_000, "new_customers": 2}
    assert body["previous"]["orders"] == body["previous_period_orders"]


def test_appointment_blocks_and_buckets(staff_client: APIClient) -> None:
    _visit(TODAY.replace(hour=14), enums.AppointmentStatus.REQUESTED)
    _visit(TODAY.replace(hour=15), enums.AppointmentStatus.CONFIRMED)  # still to come
    _visit(TODAY.replace(hour=9), enums.AppointmentStatus.CONFIRMED)  # over, never attended: a no-show
    _visit(TODAY.replace(hour=10), enums.AppointmentStatus.ATTENDED, price=200_000)
    _visit(TODAY.replace(hour=10, minute=30), enums.AppointmentStatus.ATTENDED, price=50_000)
    _visit(TODAY.replace(hour=11), enums.AppointmentStatus.CANCELLED)
    _visit(TODAY.replace(hour=8), enums.AppointmentStatus.REJECTED)
    _visit(YESTERDAY.replace(hour=10), enums.AppointmentStatus.ATTENDED, price=70_000)
    _visit(YESTERDAY.replace(hour=11), enums.AppointmentStatus.CANCELLED)
    _visit(TODAY - timedelta(days=5), enums.AppointmentStatus.ATTENDED)  # two windows back: in neither
    body = _get(staff_client).json()
    assert body["appointments"] == {
        "booked": 5,  # requested, 2 confirmed, 2 attended
        "completed": 2,
        "cancelled": 2,  # cancelled and rejected
        "no_show": 1,
        "revenue": 250_000,
    }
    assert body["previous_appointments"] == {
        "booked": 1,
        "completed": 1,
        "cancelled": 1,
        "no_show": 0,
        "revenue": 70_000,
    }
    buckets = body["appointment_buckets"]
    assert [row["start"] for row in buckets] == [row["start"] for row in body["buckets"]]
    assert {row["start"][11:13]: row["count"] for row in buckets if row["count"]} == {
        "09": 1,
        "10": 2,
        "14": 1,
        "15": 1,
    }


def test_week_range_windows_the_appointments(staff_client: APIClient) -> None:
    _visit(TODAY - timedelta(days=3, hours=-10), enums.AppointmentStatus.ATTENDED, price=10_000)
    _visit(TODAY - timedelta(days=9, hours=-10), enums.AppointmentStatus.ATTENDED, price=20_000)
    body = _get(staff_client, range="week").json()
    assert (body["appointments"]["completed"], body["appointments"]["revenue"]) == (1, 10_000)
    assert (body["previous_appointments"]["completed"], body["previous_appointments"]["revenue"]) == (
        1,
        20_000,
    )
    assert len(body["appointment_buckets"]) == 7


def _line(order: Any, product: Any, quantity: int, total: int) -> None:
    OrderItemFactory.create(
        order=order, product=product, quantity=quantity, unit_price=total // quantity, line_total=total
    )


def test_top_products_and_status_breakdown(staff_client: APIClient) -> None:
    products = [ProductFactory.create(name_uz=f"Krem {n}") for n in range(6)]
    paid = OrderFactory.create(paid=True, created_at=NOW - timedelta(hours=3), items=[])
    for position, product in enumerate(products):
        _line(paid, product, quantity=position + 1, total=(position + 1) * 10_000)
    delivered = OrderFactory.create(delivered=True, created_at=NOW - timedelta(hours=5), items=[])
    _line(delivered, products[0], quantity=2, total=100_000)
    cancelled = OrderFactory.create(cancelled=True, created_at=NOW - timedelta(hours=2), items=[])
    _line(cancelled, products[1], quantity=9, total=900_000)
    OrderFactory.create(created_at=NOW - timedelta(hours=1))  # awaiting payment
    OrderFactory.create(paid=True, created_at=YESTERDAY.replace(hour=9))  # outside the window
    body = _get(staff_client).json()
    top = body["top_products"]
    assert [row["id"] for row in top] == [
        products[0].pk,
        products[5].pk,
        products[4].pk,
        products[3].pk,
        products[2].pk,
    ]
    assert top[0] == {"id": products[0].pk, "name": "Krem 0", "quantity": 3, "revenue": 110_000}
    assert len(top) == 5
    assert body["orders_by_status"] == {
        **dict.fromkeys(enums.OrderStatus.values, 0),
        "processing": 1,
        "delivered": 1,
        "cancelled": 1,
        "awaiting_payment": 1,
    }


def test_an_empty_window_has_zeroes_not_missing_keys(staff_client: APIClient) -> None:
    body = _get(staff_client).json()
    assert body["previous"] == {"orders": 0, "revenue": 0, "new_customers": 0}
    assert body["appointments"] == dict.fromkeys(
        ("booked", "completed", "cancelled", "no_show", "revenue"), 0
    )
    assert body["previous_appointments"] == body["appointments"]
    assert body["top_products"] == []
    assert sum(row["count"] for row in body["appointment_buckets"]) == 0
    assert body["orders_by_status"] == dict.fromkeys(enums.OrderStatus.values, 0)


def test_the_additions_cost_a_fixed_number_of_queries() -> None:
    """Six aggregate queries on top of the earlier dashboard, whatever the data: no per-row queries."""
    window = selectors.dashboard_window("week", NOW.date())
    with CaptureQueriesContext(connection) as empty:
        selectors.dashboard(window, NOW)
    products = [ProductFactory.create() for _ in range(6)]
    for number in range(8):
        order = OrderFactory.create(paid=True, created_at=NOW - timedelta(hours=number + 1), items=[])
        _line(order, products[number % 6], quantity=1, total=10_000)
        PaymentFactory.create(order=order, amount=10_000, confirmed_at=NOW - timedelta(hours=number + 1))
        _visit(NOW - timedelta(hours=number + 1), enums.AppointmentStatus.ATTENDED)
        CustomerFactory.create(registered_at=NOW - timedelta(hours=number))
    with CaptureQueriesContext(connection) as full:
        selectors.dashboard(window, NOW)
    assert len(full) == len(empty)
    assert len(full) <= 20
