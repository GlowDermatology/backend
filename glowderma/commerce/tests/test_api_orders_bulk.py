"""Admin API ``POST orders/bulk-status/``: validation, per-order results, replay, audit."""

import uuid
from typing import Any

import pytest
from rest_framework.test import APIClient

from glowderma.commerce.models import Order
from glowderma.commerce.tests.support import pay, place
from glowderma.core.models import AuditEntry, IdempotencyRecord

pytestmark = pytest.mark.django_db
BULK = "/api/v1/admin/orders/bulk-status/"


def _bulk(client: APIClient, body: Any, key: str | None = None, **extra: Any) -> Any:
    return client.post(BULK, body, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()), **extra)


def _errors(response: Any) -> dict[str, tuple[str, str]]:
    return {item["field"]: (item["code"], item["message"]) for item in response.json()["errors"]}


def _pickup_orders(count: int) -> list[Order]:
    return [pay(place(fulfilment="pickup")) for _ in range(count)]


# --- validation ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"ids": [], "status": "delivered"}, "ids", "min_items"),
        ({"ids": list(range(1, 52)), "status": "delivered"}, "ids", "max_items"),
        ({"ids": [1, 0], "status": "delivered"}, "ids.1", "min_value"),
        ({"ids": ["x"], "status": "delivered"}, "ids.0", "invalid"),
        ({"ids": "1", "status": "delivered"}, "ids", "not_a_list"),
        ({"status": "delivered"}, "ids", "required"),
        ({"ids": [1], "status": "teleported"}, "status", "invalid_choice"),
        ({"ids": [1]}, "status", "required"),
    ],
)
def test_validation(staff_client: APIClient, body: dict[str, Any], field: str, code: str) -> None:
    response = _bulk(staff_client, body)
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert _errors(response)[field][0] == code
    assert not IdempotencyRecord.objects.exists()  # a refusal stores nothing


def test_fifty_ids_are_accepted(staff_client: APIClient) -> None:
    response = _bulk(staff_client, {"ids": list(range(900_000, 900_050)), "status": "delivered"})
    assert response.status_code == 200
    assert response.json()["failed"] == 50


def test_idempotency_key_is_required(staff_client: APIClient) -> None:
    response = staff_client.post(BULK, {"ids": [1], "status": "delivered"}, format="json")
    assert response.status_code == 400 and response.json()["code"] == "idempotency_key_required"


# --- results ------------------------------------------------------------------------------------------------


def test_happy_path_applies_every_order(staff_client: APIClient) -> None:
    orders = _pickup_orders(2)
    response = _bulk(staff_client, {"ids": [order.pk for order in orders], "status": "delivered"})
    assert response.status_code == 200
    assert response.json() == {
        "results": [{"id": order.pk, "ok": True} for order in orders],
        "succeeded": 2,
        "failed": 0,
    }
    assert {Order.objects.get(pk=order.pk).status for order in orders} == {"delivered"}
    assert AuditEntry.objects.filter(action="order.status_changed").count() == 2  # the single service's own


def test_partial_failure_not_found_and_duplicates(staff_client: APIClient) -> None:
    good, other = _pickup_orders(2)
    unpaid = place(fulfilment="pickup")  # awaiting_payment: no manual transition offered
    ids = [good.pk, unpaid.pk, 999_999, good.pk, other.pk]
    response = _bulk(staff_client, {"ids": ids, "status": "delivered"})
    assert response.status_code == 200
    body = response.json()
    assert body["results"] == [
        {"id": good.pk, "ok": True},
        {
            "id": unpaid.pk,
            "ok": False,
            "code": "invalid_transition",
            "message": "Bu holatga o‘tib bo‘lmaydi.",
        },
        {"id": 999_999, "ok": False, "code": "not_found", "message": "Topilmadi."},
        {"id": other.pk, "ok": True},
    ]
    assert (body["succeeded"], body["failed"]) == (2, 2)
    assert Order.objects.get(pk=good.pk).status == "delivered"
    assert Order.objects.get(pk=other.pk).status == "delivered"
    assert Order.objects.get(pk=unpaid.pk).status == "awaiting_payment"  # the refused one is untouched
    assert AuditEntry.objects.filter(action="order.status_changed").count() == 2


def test_refusal_message_follows_accept_language(staff_client: APIClient) -> None:
    response = _bulk(staff_client, {"ids": [999_999], "status": "delivered"}, HTTP_ACCEPT_LANGUAGE="ru")
    assert response.json()["results"][0] == {
        "id": 999_999,
        "ok": False,
        "code": "not_found",
        "message": "Не найдено.",
    }


def test_replay_returns_the_same_body_and_applies_nothing_twice(staff_client: APIClient) -> None:
    orders = _pickup_orders(2)
    body = {"ids": [order.pk for order in orders], "status": "delivered"}
    key = str(uuid.uuid4())
    first = _bulk(staff_client, body, key)
    replay = _bulk(staff_client, body, key)
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json() and replay["Idempotent-Replayed"] == "true"
    assert AuditEntry.objects.filter(action="order.status_changed").count() == 2
    reused = _bulk(staff_client, {**body, "status": "processing"}, key)
    assert reused.status_code == 422 and reused.json()["code"] == "idempotency_key_reused"
