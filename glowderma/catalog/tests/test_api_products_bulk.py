"""Admin API ``POST products/bulk/``: validation, every action, per-product results, replay, audit."""

import uuid
from typing import Any

import pytest
from rest_framework.test import APIClient

from glowderma.catalog.models import Product
from glowderma.catalog.tests.factories import CategoryFactory, ProductFactory, ProductImageFactory
from glowderma.core.models import AuditEntry, IdempotencyRecord

pytestmark = pytest.mark.django_db
BULK = "/api/v1/admin/products/bulk/"


def _bulk(client: APIClient, body: Any, key: str | None = None, **extra: Any) -> Any:
    return client.post(BULK, body, format="json", HTTP_IDEMPOTENCY_KEY=key or str(uuid.uuid4()), **extra)


def _field_code(response: Any, field: str) -> str:
    return str(next(item["code"] for item in response.json()["errors"] if item["field"] == field))


def _product(**kwargs: Any) -> Product:
    product = ProductFactory.create(**kwargs)
    ProductImageFactory.create(product=product)
    return product


def _state(product: Product) -> Product:
    return Product.objects.get(pk=product.pk)


# --- validation ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "field", "code"),
    [
        ({"ids": [], "action": "hide"}, "ids", "min_items"),
        ({"ids": list(range(1, 52)), "action": "hide"}, "ids", "max_items"),
        ({"ids": [1, -3], "action": "hide"}, "ids.1", "min_value"),
        ({"action": "hide"}, "ids", "required"),
        ({"ids": [1], "action": "delete"}, "action", "invalid_choice"),
        ({"ids": [1]}, "action", "required"),
        ({"ids": [1], "action": "set_category"}, "category", "required"),
        ({"ids": [1], "action": "set_category", "category": None}, "category", "required"),
        ({"ids": [1], "action": "set_category", "category": "nope"}, "category", "does_not_exist"),
        ({"ids": [1], "action": "hide", "category": "serums"}, "category", "read_only"),
        ({"ids": [1], "action": "publish", "promo": True}, "promo", "read_only"),
        ({"ids": [1], "action": "set_promo", "promo": "maybe"}, "promo", "invalid"),
    ],
)
def test_validation(staff_client: APIClient, body: dict[str, Any], field: str, code: str) -> None:
    CategoryFactory.create(slug="serums")
    response = _bulk(staff_client, body)
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert _field_code(response, field) == code
    assert not IdempotencyRecord.objects.exists()


def test_idempotency_key_is_required(staff_client: APIClient) -> None:
    response = staff_client.post(BULK, {"ids": [1], "action": "hide"}, format="json")
    assert response.status_code == 400 and response.json()["code"] == "idempotency_key_required"


# --- actions ------------------------------------------------------------------------------------------------


def test_hide_and_publish(staff_client: APIClient) -> None:
    first, second = _product(), _product()
    ids = [first.pk, second.pk]
    hidden = _bulk(staff_client, {"ids": ids, "action": "hide"})
    assert hidden.status_code == 200
    assert hidden.json() == {
        "results": [{"id": first.pk, "ok": True}, {"id": second.pk, "ok": True}],
        "succeeded": 2,
        "failed": 0,
    }
    assert {_state(first).status, _state(second).status} == {"hidden"}
    assert _bulk(staff_client, {"ids": ids, "action": "publish"}).json()["succeeded"] == 2
    assert {_state(first).status, _state(second).status} == {"active"}
    assert AuditEntry.objects.filter(action="product.updated").count() == 4  # the single service's own


def test_set_category(staff_client: APIClient) -> None:
    target = CategoryFactory.create(slug="serums")
    products = [_product(), _product()]
    body = {"ids": [product.pk for product in products], "action": "set_category", "category": "serums"}
    assert _bulk(staff_client, body).json()["succeeded"] == 2
    assert {_state(product).category_id for product in products} == {target.pk}


def test_set_and_clear_promo(staff_client: APIClient) -> None:
    product, other = _product(promo=False), _product(promo=False)
    ids = [product.pk, other.pk]
    assert _bulk(staff_client, {"ids": ids, "action": "set_promo"}).json()["succeeded"] == 2
    assert _state(product).promo and _state(other).promo
    assert _bulk(staff_client, {"ids": ids, "action": "clear_promo"}).json()["succeeded"] == 2
    assert not _state(product).promo and not _state(other).promo
    one = {"ids": [product.pk], "action": "set_promo"}
    assert _bulk(staff_client, {**one, "promo": True}).json()["failed"] == 0
    assert _state(product).promo
    assert _bulk(staff_client, {**one, "promo": False}).json()["failed"] == 0
    assert not _state(product).promo


# --- results ------------------------------------------------------------------------------------------------


def test_partial_failure_not_found_and_duplicates(staff_client: APIClient) -> None:
    ready = _product(status="hidden")
    no_image = ProductFactory.create(status="hidden")  # an active product needs an image
    other = _product(status="hidden")
    body = {"ids": [ready.pk, no_image.pk, 999_999, ready.pk, other.pk], "action": "publish"}
    response = _bulk(staff_client, body)
    assert response.status_code == 200
    result = response.json()
    assert result["results"] == [
        {"id": ready.pk, "ok": True},
        {
            "id": no_image.pk,
            "ok": False,
            "code": "validation_error",
            "message": "Faol mahsulotda kamida bitta rasm bo‘lsin.",
        },
        {"id": 999_999, "ok": False, "code": "not_found", "message": "Topilmadi."},
        {"id": other.pk, "ok": True},
    ]
    assert (result["succeeded"], result["failed"]) == (2, 2)
    assert _state(ready).status == "active" and _state(other).status == "active"
    assert _state(no_image).status == "hidden"
    assert AuditEntry.objects.filter(action="product.updated").count() == 2


def test_refusal_message_follows_accept_language(staff_client: APIClient) -> None:
    response = _bulk(staff_client, {"ids": [999_999], "action": "hide"}, HTTP_ACCEPT_LANGUAGE="en")
    assert response.json()["results"][0] == {
        "id": 999_999,
        "ok": False,
        "code": "not_found",
        "message": "Not found.",
    }


def test_replay_returns_the_same_body_and_applies_nothing_twice(staff_client: APIClient) -> None:
    product = _product()
    body = {"ids": [product.pk], "action": "hide"}
    key = str(uuid.uuid4())
    first = _bulk(staff_client, body, key)
    replay = _bulk(staff_client, body, key)
    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json() and replay["Idempotent-Replayed"] == "true"
    assert AuditEntry.objects.filter(action="product.updated").count() == 1
    reused = _bulk(staff_client, {**body, "action": "publish"}, key)
    assert reused.status_code == 422 and reused.json()["code"] == "idempotency_key_reused"
