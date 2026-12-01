"""Admin brands, skin types and concerns (``brands/``, ``skin-types/``, ``concerns/``): list, create, update,
delete, order, and the attributes of the admin product (payload, update, list filter)."""

from __future__ import annotations

from typing import Any

import pytest
from rest_framework.test import APIClient

from glowderma.catalog.models import Brand, Product, SkinConcern, SkinType
from glowderma.catalog.tests.factories import (
    BrandFactory,
    CategoryFactory,
    ProductFactory,
    SkinConcernFactory,
    SkinTypeFactory,
)
from glowderma.catalog.tests.helpers import errors_of
from glowderma.core.models import AuditEntry

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin/"
# (url segment, factory, model, audit entity)
KINDS = [
    ("brands", BrandFactory, Brand, "brand"),
    ("skin-types", SkinTypeFactory, SkinType, "skin_type"),
    ("concerns", SkinConcernFactory, SkinConcern, "concern"),
]
KIND_IDS = [kind[0] for kind in KINDS]


def slugs(response: Any) -> list[str]:
    return [row["slug"] for row in response.json()["results"]]


@pytest.mark.parametrize(("segment", "factory", "model", "entity"), KINDS, ids=KIND_IDS)
def test_list_orders_by_position_and_counts_products(
    staff_client: APIClient, segment: str, factory: Any, model: Any, entity: str
) -> None:
    second = factory.create(slug="second", position=1, is_active=False)
    first = factory.create(slug="first", name_uz="Birinchi", name_ru="Первый", position=0)
    product = ProductFactory.create()
    if model is Brand:
        product.brand = first
        product.save()
    else:
        getattr(product, "skin_types" if model is SkinType else "concerns").add(first)
    response = staff_client.get(f"{ADMIN}{segment}/")
    assert response.status_code == 200
    body = response.json()
    assert (body["count"], body["page"], body["page_size"], body["page_count"]) == (2, 1, 20, 1)
    assert body["results"][0] == {
        "id": first.pk,
        "slug": "first",
        "name": {"uz": "Birinchi", "ru": "Первый", "en": ""},
        "position": 0,
        "is_active": True,
        "product_count": 1,
        "created_at": body["results"][0]["created_at"],
        "updated_at": body["results"][0]["updated_at"],
    }
    assert body["results"][1]["slug"] == second.slug and body["results"][1]["product_count"] == 0
    assert slugs(staff_client.get(f"{ADMIN}{segment}/", {"is_active": "false"})) == ["second"]
    assert staff_client.get(f"{ADMIN}{segment}/", {"page_size": "200"}).status_code == 200
    assert errors_of(staff_client.get(f"{ADMIN}{segment}/", {"is_active": "x"}))["is_active"][0] == (
        "invalid_choice"
    )


@pytest.mark.parametrize(("segment", "factory", "model", "entity"), KINDS, ids=KIND_IDS)
def test_create_retrieve_update_and_audit(
    staff_client: APIClient, segment: str, factory: Any, model: Any, entity: str
) -> None:
    factory.create(slug="existing", position=4)
    response = staff_client.post(
        f"{ADMIN}{segment}/", {"slug": "glow", "name": {"uz": "Yog‘li"}}, format="json"
    )
    assert response.status_code == 201, response.json()
    created = response.json()
    assert created["slug"] == "glow" and created["position"] == 5 and created["is_active"] is True
    assert created["name"] == {"uz": "Yog‘li", "ru": "", "en": ""}
    entry = AuditEntry.objects.get(action=f"{entity}.created")
    assert entry.entity_type == entity and entry.entity_id == "glow"
    assert (entry.after or {})["name.uz"] == "Yog‘li"

    assert staff_client.get(f"{ADMIN}{segment}/glow/").json()["id"] == created["id"]
    patched = staff_client.patch(
        f"{ADMIN}{segment}/glow/", {"name": {"ru": "Жирная"}, "is_active": False}, format="json"
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == {"uz": "Yog‘li", "ru": "Жирная", "en": ""}
    assert patched.json()["is_active"] is False
    update = AuditEntry.objects.get(action=f"{entity}.updated")
    assert update.before == {"name.ru": "", "is_active": True}
    assert update.after == {"name.ru": "Жирная", "is_active": False}


@pytest.mark.parametrize(("segment", "factory", "model", "entity"), KINDS, ids=KIND_IDS)
def test_write_validation(
    staff_client: APIClient, segment: str, factory: Any, model: Any, entity: str
) -> None:
    factory.create(slug="taken")
    url = f"{ADMIN}{segment}/"
    assert (
        errors_of(staff_client.post(url, {"slug": "taken", "name": {"uz": "Nom"}}, format="json"))["slug"][0]
        == "unique"
    )
    for bad in ("order", "none", "A", "x"):
        assert "slug" in errors_of(
            staff_client.post(url, {"slug": bad, "name": {"uz": "Nom"}}, format="json")
        )
    assert "name.uz" in errors_of(
        staff_client.post(url, {"slug": "new-one", "name": {"uz": "N"}}, format="json")
    )
    assert "name" in errors_of(staff_client.post(url, {"slug": "new-one"}, format="json"))
    assert errors_of(staff_client.patch(f"{url}taken/", {"slug": "other"}, format="json"))["slug"][0] == (
        "read_only"
    )
    assert staff_client.get(f"{url}missing/").status_code == 404
    assert staff_client.get(f"{url}order/").status_code in (404, 405)
    assert staff_client.patch(f"{url}missing/", {"is_active": False}, format="json").status_code == 404
    assert not AuditEntry.objects.filter(action=f"{entity}.created").exists()


@pytest.mark.parametrize(("segment", "factory", "model", "entity"), KINDS, ids=KIND_IDS)
def test_reorder(staff_client: APIClient, segment: str, factory: Any, model: Any, entity: str) -> None:
    for position, slug in enumerate(("a-one", "b-two", "c-three")):
        factory.create(slug=slug, position=position)
    response = staff_client.put(
        f"{ADMIN}{segment}/order/", {"slugs": ["c-three", "a-one", "b-two"]}, format="json"
    )
    assert response.status_code == 200
    assert [row["slug"] for row in response.json()["results"]] == ["c-three", "a-one", "b-two"]
    assert list(model.objects.order_by("position").values_list("slug", "position")) == [
        ("c-three", 0),
        ("a-one", 1),
        ("b-two", 2),
    ]
    entry = AuditEntry.objects.get(action=f"{entity}.reordered")
    assert entry.before == {"slugs": ["a-one", "b-two", "c-three"]}
    assert entry.after == {"slugs": ["c-three", "a-one", "b-two"]}
    for bad in (["a-one"], ["a-one", "a-one", "b-two"], ["a-one", "b-two", "zzz"]):
        failed = staff_client.put(f"{ADMIN}{segment}/order/", {"slugs": bad}, format="json")
        assert errors_of(failed)["slugs"][0] == "mismatch"


def test_brand_in_use_cannot_be_deleted(staff_client: APIClient) -> None:
    used = BrandFactory.create(slug="used", position=0)
    BrandFactory.create(slug="spare", position=1)
    product = ProductFactory.create(brand=used)
    response = staff_client.delete(f"{ADMIN}brands/used/")
    assert response.status_code == 409
    assert response.json()["code"] == "brand_in_use"
    assert Brand.objects.filter(slug="used").exists()
    assert not AuditEntry.objects.filter(action="brand.deleted").exists()
    # once no product has it, it goes and the positions close up
    product.brand = None
    product.save()
    assert staff_client.delete(f"{ADMIN}brands/used/").status_code == 204
    assert list(Brand.objects.values_list("slug", "position")) == [("spare", 0)]
    entry = AuditEntry.objects.get(action="brand.deleted")
    assert (entry.before or {})["slug"] == "used"


@pytest.mark.parametrize(
    ("segment", "factory", "field", "entity"),
    [
        ("skin-types", SkinTypeFactory, "skin_types", "skin_type"),
        ("concerns", SkinConcernFactory, "concerns", "concern"),
    ],
)
def test_skin_type_and_concern_are_detached_on_delete(
    staff_client: APIClient, segment: str, factory: Any, field: str, entity: str
) -> None:
    doomed = factory.create(slug="doomed", position=0)
    kept = factory.create(slug="kept", position=1)
    first, second = ProductFactory.create(), ProductFactory.create()
    for product in (first, second):
        getattr(product, field).add(doomed, kept)
    assert staff_client.delete(f"{ADMIN}{segment}/doomed/").status_code == 204
    assert [row.slug for row in getattr(first, field).all()] == ["kept"]
    assert [row.slug for row in getattr(second, field).all()] == ["kept"]
    assert Product.objects.count() == 2
    entry = AuditEntry.objects.get(action=f"{entity}.deleted")
    assert (entry.before or {})["detached_products"] == 2
    assert staff_client.delete(f"{ADMIN}{segment}/doomed/").status_code == 404


# --- the admin product ------------------------------------------------------------------------------------


def test_product_payload_carries_the_attribute_ids(staff_client: APIClient) -> None:
    brand = BrandFactory.create()
    later, earlier = SkinTypeFactory.create(position=2), SkinTypeFactory.create(position=1)
    concern = SkinConcernFactory.create()
    product = ProductFactory.create(brand=brand)
    product.skin_types.add(later, earlier)
    product.concerns.add(concern)
    body = staff_client.get(f"{ADMIN}products/{product.pk}/").json()
    assert body["brand_id"] == brand.pk
    assert body["skin_type_ids"] == [earlier.pk, later.pk]
    assert body["concern_ids"] == [concern.pk]
    bare = ProductFactory.create()
    other = staff_client.get(f"{ADMIN}products/{bare.pk}/").json()
    assert (other["brand_id"], other["skin_type_ids"], other["concern_ids"]) == (None, [], [])
    listed = staff_client.get(f"{ADMIN}products/").json()["results"]
    assert {row["id"]: row["brand_id"] for row in listed} == {product.pk: brand.pk, bare.pk: None}


def test_product_update_sets_replaces_and_clears_attributes(staff_client: APIClient) -> None:
    brand, other_brand = BrandFactory.create(), BrandFactory.create()
    dry, oily = SkinTypeFactory.create(), SkinTypeFactory.create()
    acne = SkinConcernFactory.create()
    product = ProductFactory.create(category=CategoryFactory.create(), status="hidden")
    url = f"{ADMIN}products/{product.pk}/"
    response = staff_client.patch(
        url,
        {"brand_id": brand.pk, "skin_type_ids": [dry.pk, oily.pk, dry.pk], "concern_ids": [acne.pk]},
        format="json",
    )
    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["brand_id"], body["skin_type_ids"], body["concern_ids"]) == (
        brand.pk,
        [dry.pk, oily.pk],
        [acne.pk],
    )
    entry = AuditEntry.objects.filter(action="product.updated").latest("id")
    assert (entry.after or {})["brand"] == brand.slug
    assert (entry.after or {})["skin_types"] == sorted([dry.slug, oily.slug])
    # an absent key leaves the attribute alone; a list replaces; [] and null clear
    staff_client.patch(url, {"promo": True}, format="json")
    product.refresh_from_db()
    assert product.brand_id == brand.pk and product.skin_types.count() == 2
    swapped = staff_client.patch(url, {"brand_id": other_brand.pk, "skin_type_ids": [oily.pk]}, format="json")
    assert (swapped.json()["brand_id"], swapped.json()["skin_type_ids"]) == (other_brand.pk, [oily.pk])
    cleared = staff_client.patch(
        url, {"brand_id": None, "skin_type_ids": [], "concern_ids": []}, format="json"
    )
    assert (cleared.json()["brand_id"], cleared.json()["skin_type_ids"], cleared.json()["concern_ids"]) == (
        None,
        [],
        [],
    )


def test_product_update_validates_attribute_ids(staff_client: APIClient) -> None:
    product = ProductFactory.create(status="hidden")
    brand = BrandFactory.create()
    url = f"{ADMIN}products/{product.pk}/"
    assert errors_of(staff_client.patch(url, {"brand_id": 999_999}, format="json"))["brand_id"][0] == (
        "does_not_exist"
    )
    assert (
        errors_of(staff_client.patch(url, {"skin_type_ids": [999_999]}, format="json"))["skin_type_ids"][0]
        == "does_not_exist"
    )
    assert errors_of(staff_client.patch(url, {"concern_ids": [0]}, format="json"))
    too_many = list(range(1, 22))
    assert errors_of(staff_client.patch(url, {"concern_ids": too_many}, format="json"))["concern_ids"][0] == (
        "max_items"
    )
    # a failed request changed nothing; a later valid one still works
    product.refresh_from_db()
    assert product.brand_id is None
    assert staff_client.patch(url, {"brand_id": brand.pk}, format="json").status_code == 200


def test_product_list_brand_filter(staff_client: APIClient) -> None:
    brand = BrandFactory.create(slug="lab")
    other = BrandFactory.create(slug="other")
    branded = ProductFactory.create(brand=brand)
    ProductFactory.create(brand=other)
    bare = ProductFactory.create()
    url = f"{ADMIN}products/"
    assert [row["id"] for row in staff_client.get(url, {"brand": "lab"}).json()["results"]] == [branded.pk]
    assert [row["id"] for row in staff_client.get(url, {"brand": "none"}).json()["results"]] == [bare.pk]
    assert errors_of(staff_client.get(url, {"brand": "nope"}))["brand"][0] == "invalid_choice"
