"""``GET search/``: the panel's global search (orders, customers, products, specialists)."""

from typing import Any

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from glowderma.accounts import tokens
from glowderma.accounts.tests.factories import AuthSessionFactory, CustomerFactory, StaffUserFactory
from glowderma.catalog.tests.factories import ProductFactory, ProductImageFactory
from glowderma.commerce.tests.factories import OrderFactory
from glowderma.core import enums
from glowderma.core.throttling import DEFAULT_THROTTLE_RATES
from glowderma.professionals.tests.factories import ProfessionalFactory
from glowderma.reporting import global_search

pytestmark = pytest.mark.django_db
URL = "/api/v1/admin/search/"
EMPTY: dict[str, list[Any]] = {"orders": [], "customers": [], "products": [], "specialists": []}


def search(client: APIClient, q: str | None) -> Any:
    return client.get(URL, {} if q is None else {"q": q})


@pytest.mark.parametrize("q", [None, "", " ", "a", " a ", "#", "7"])
def test_a_short_term_answers_four_empty_sections_without_queries(
    staff_client: APIClient, q: str | None, django_assert_num_queries: Any
) -> None:
    CustomerFactory.create(name="Aziza")
    with django_assert_num_queries(0):
        assert global_search.search(q or "") == EMPTY
    response = search(staff_client, q)
    assert response.status_code == 200
    assert response.json() == EMPTY


def test_a_term_over_64_characters_is_refused(staff_client: APIClient) -> None:
    response = search(staff_client, "a" * 65)
    assert response.status_code == 400
    assert [(e["field"], e["code"]) for e in response.json()["errors"]] == [("q", "max_length")]


@pytest.mark.parametrize("q", ["#{id}", "{id}", "№{id}"])
def test_an_order_id_finds_exactly_that_order(staff_client: APIClient, q: str) -> None:
    customer = CustomerFactory.create(name="Malika")
    order = OrderFactory.create(customer=customer)
    OrderFactory.create()
    response = search(staff_client, q.format(id=order.pk))
    assert response.status_code == 200, response.json()
    assert [row["id"] for row in response.json()["orders"]] == [order.pk]
    row = response.json()["orders"][0]
    assert (row["status"], row["total"], row["customer_name"]) == (order.status, order.total, "Malika")
    assert row["created_at"]


def test_a_long_digit_run_without_hash_is_not_an_order_id(staff_client: APIClient) -> None:
    order = OrderFactory.create()
    body = search(staff_client, f"{order.pk:08d}").json()
    assert body["orders"] == []  # 8 digits: a phone shape, never an order id


@pytest.mark.parametrize(
    "q",
    ["+998901234567", "998 90 123-45-67", "901234567", "+998 (90) 123 45 67", "1234567", "90123456"],
)
def test_phone_numbers_find_the_customer_masked(staff_client: APIClient, q: str) -> None:
    customer = CustomerFactory.create(phone="+998901234567", name="Aziza")
    CustomerFactory.create(phone="+998939998877", name="Boshqa")
    OrderFactory.create(customer=customer)
    OrderFactory.create(customer=customer)
    body = search(staff_client, q).json()
    assert [row["id"] for row in body["customers"]] == [customer.pk], q
    row = body["customers"][0]
    assert row["phone_masked"] == "+998 90 *** ** 67"
    assert "1234567" not in str(body["customers"])
    assert (row["name"], row["orders_count"]) == ("Aziza", 2)
    assert len(body["orders"]) == 2  # the customer's orders come with the phone match


def test_fewer_than_seven_digits_never_scan_phones(staff_client: APIClient) -> None:
    CustomerFactory.create(phone="+998901234567")
    assert search(staff_client, "123456").json()["customers"] == []


def test_names_are_folded_like_every_name_search(staff_client: APIClient) -> None:
    customer = CustomerFactory.create(name="G‘ulom Ko‘chkorov")
    CustomerFactory.create(name="Boshqa Odam")
    specialist = ProfessionalFactory.create(name="Dr. Ёлкин")
    ProfessionalFactory.create(name="Dr. Karimov")
    body = search(staff_client, "g'ulom ko`chkorov").json()
    assert [row["id"] for row in body["customers"]] == [customer.pk]
    assert [row["id"] for row in search(staff_client, "елкин").json()["specialists"]] == [specialist.pk]
    row = search(staff_client, "елкин").json()["specialists"][0]
    assert (row["name"], row["slug"]) == ("Dr. Ёлкин", specialist.slug)


def test_a_customer_name_also_finds_their_orders(staff_client: APIClient) -> None:
    customer = CustomerFactory.create(name="Nigora Qodirova")
    mine = OrderFactory.create(customer=customer)
    OrderFactory.create(customer=CustomerFactory.create(name="Boshqa"))
    assert [row["id"] for row in search(staff_client, "nigora").json()["orders"]] == [mine.pk]


def test_an_email_fragment_finds_the_customer(staff_client: APIClient) -> None:
    from glowderma.core import timeutils

    customer = CustomerFactory.create(name="", email="malika@example.uz", email_verified_at=timeutils.now())
    body = search(staff_client, "malika@exam").json()
    assert [row["id"] for row in body["customers"]] == [customer.pk]


def test_products_by_name_and_sku_with_a_thumbnail(staff_client: APIClient) -> None:
    product = ProductFactory.create(
        name_uz="Yumshoq tozalovchi ko‘pik",
        billz_id="4607111222",
        price=99_000,
        status=enums.ProductStatus.HIDDEN,
    )
    ProductImageFactory.create(product=product)
    ProductFactory.create(name_uz="Boshqa krem")
    by_name = search(staff_client, "ko'pik").json()["products"]
    assert [row["id"] for row in by_name] == [product.pk]
    row = by_name[0]
    assert (row["name"], row["sku"], row["price"], row["status"]) == (
        "Yumshoq tozalovchi ko‘pik",
        "4607111222",
        99_000,
        "hidden",
    )
    assert row["main_image_thumbnail_url"]
    assert [r["id"] for r in search(staff_client, "4607111").json()["products"]] == [product.pk]
    bare = ProductFactory.create(name_uz="Rasmsiz sarum")
    assert search(staff_client, "rasmsiz").json()["products"][0] == {
        "id": bare.pk,
        "name": "Rasmsiz sarum",
        "sku": bare.billz_id,
        "price": bare.price,
        "main_image_thumbnail_url": None,
        "status": bare.status,
    }


def test_every_section_is_limited_to_five(staff_client: APIClient) -> None:
    for number in range(7):
        customer = CustomerFactory.create(name=f"Sevara {number}")
        OrderFactory.create(customer=customer)
        ProductFactory.create(name_uz=f"Sevara krem {number}")
        ProfessionalFactory.create(name=f"Sevara shifokor {number}")
    body = search(staff_client, "sevara").json()
    assert {key: len(rows) for key, rows in body.items()} == {
        "orders": 5,
        "customers": 5,
        "products": 5,
        "specialists": 5,
    }


def test_query_count_is_bounded(django_assert_max_num_queries: Any) -> None:
    for number in range(6):
        customer = CustomerFactory.create(name=f"Sevara {number}")
        OrderFactory.create(customer=customer)
        product = ProductFactory.create(name_uz=f"Sevara krem {number}")
        ProductImageFactory.create(product=product)
        ProfessionalFactory.create(name=f"Sevara shifokor {number}")
    with django_assert_max_num_queries(7):
        body = global_search.search("sevara")
    assert all(body[key] for key in body)
    with django_assert_max_num_queries(7):
        global_search.search("+998 90 123 45 67")
    with django_assert_max_num_queries(7):
        global_search.search("#10001")


def test_the_search_has_its_own_throttle_scope() -> None:
    assert DEFAULT_THROTTLE_RATES["admin_search"] == "120/min"


def test_a_specialist_account_is_refused() -> None:
    specialist = StaffUserFactory.create(role=enums.StaffRole.SPECIALIST)
    access, _ = tokens.issue_access(AuthSessionFactory.create(staff=specialist))
    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {access}", HTTP_X_GD_INTERNAL_SECRET=settings.INTERNAL_API_SECRET
    )
    assert client.get(URL, {"q": "malika"}).status_code == 403
